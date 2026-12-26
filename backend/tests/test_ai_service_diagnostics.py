"""Provider diagnostics must preserve the public error and omit request data."""
import asyncio
import logging
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException
from pydantic import SecretStr

from app import ai_service


@pytest.fixture(autouse=True)
def provider_budget(monkeypatch):
    from datetime import datetime, timedelta, timezone
    monkeypatch.setattr(ai_service.ai_budget, "reserve_request", lambda *args: None)
    monkeypatch.setattr(ai_service.ai_budget, "record_throttle",
                        lambda *args: datetime.now(timezone.utc) + timedelta(seconds=60))


@pytest.mark.parametrize(
    ("case", "category", "detail"),
    [
        ("missing", "configuration", None),
        ("model", "configuration", None),
        ("http", "upstream_http", "status=429"),
        ("timeout", "timeout", "exception=ReadTimeout"),
        ("deadline", "timeout", "exception=TimeoutError"),
        ("transport", "transport", "exception=ConnectError"),
        ("json", "response_validation", None),
        ("candidate", "response_validation", None),
        ("label", "response_validation", None),
    ],
)
def test_sanitized_provider_failures(monkeypatch, caplog, case, category, detail):
    canary = "sensitive-test-canary"
    settings = SimpleNamespace(
        gemini_api_key=None if case == "missing" else SecretStr(canary),
        gemini_model="invalid model" if case == "model" else "test-model",
    )
    monkeypatch.setattr(ai_service, "get_settings", lambda: settings)

    def post(url, **kwargs):
        request = httpx.Request("POST", url, headers=kwargs["headers"], content=canary)
        if case == "http":
            return httpx.Response(429, text=canary, request=request)
        if case == "timeout":
            raise httpx.ReadTimeout(canary, request=request)
        if case == "deadline":
            raise asyncio.TimeoutError(canary)
        if case == "transport":
            raise httpx.ConnectError(canary, request=request)
        if case == "json":
            return httpx.Response(200, text=canary, request=request)
        if case == "candidate":
            return httpx.Response(200, json={"candidates": []}, request=request)
        return httpx.Response(200, json={"candidates": [{
            "finishReason": "STOP", "content": {"parts": [{"text": '{"wording":"' + canary + '"}'}]}
        }]}, request=request)

    monkeypatch.setattr(ai_service.httpx, "post", post)
    with caplog.at_level(logging.WARNING, logger="app.ai_service"):
        with pytest.raises(HTTPException) as exc:
            ai_service.classify("test", canary, "wording", ["allowed"])

    assert exc.value.status_code == 503
    assert exc.value.detail == ("AI service is not configured" if case == "missing" else "AI service is unavailable")
    assert f"category={category}" in caplog.text
    if detail:
        assert detail in caplog.text
    assert canary not in caplog.text


@pytest.mark.parametrize("failure_at", [None, "topic", "wording"])
def test_ask_match_provider_flow(monkeypatch, caplog, failure_at):
    import json

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.community_routes import router
    from app.database import get_db

    canary = "private-test-content"
    settings = SimpleNamespace(gemini_api_key=SecretStr(canary), gemini_model="test-model")
    monkeypatch.setattr(ai_service, "get_settings", lambda: settings)
    calls = []

    def post(url, **kwargs):
        schema = kwargs["json"]["generationConfig"]["responseSchema"]["properties"]
        field = next(iter(schema))
        calls.append(field)
        request = httpx.Request("POST", url)
        if field == failure_at:
            return httpx.Response(429, text=canary, request=request)
        value = schema[field]["enum"][0]
        return httpx.Response(200, json={"candidates": [{
            "finishReason": "STOP",
            "content": {"parts": [{"text": json.dumps({field: value})}]},
        }]}, request=request)

    monkeypatch.setattr(ai_service.httpx, "post", post)

    class FakeSession:
        def __init__(self):
            self.results = iter(["demo", SimpleNamespace(
                innings=1, innings_runs=8, innings_wickets=0, overs="0.2",
            )])

        def scalar(self, statement):
            return next(self.results)

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_db] = lambda: FakeSession()
    with caplog.at_level(logging.WARNING, logger="app.ai_service"), TestClient(app) as client:
        question = "Summarize the latest innings score for me"
        response = client.post("/api/matches/demo/ask", json={"question": question})

    assert canary not in response.text
    assert canary not in caplog.text
    if failure_at == "topic":
        assert response.status_code == 200
        assert response.json() == {"answer": "That statistic is not available from the stored delivery data."}
        assert calls == ["topic"]
    else:
        assert response.status_code == 200
        assert response.json() == {"answer": "Innings 1 is 8/0 after 0.2 overs."}
        assert calls == ["topic", "wording"]
    if failure_at:
        assert "category=upstream_http status=429" in caplog.text
    else:
        assert "Gemini failure" not in caplog.text
