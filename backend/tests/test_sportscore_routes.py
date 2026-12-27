from concurrent.futures import ThreadPoolExecutor
from threading import Lock
import time

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app import sportscore_routes as provider


@pytest.fixture(autouse=True)
def clear_cache():
    provider.clear_sportscore_cache()
    yield
    provider.clear_sportscore_cache()


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(provider.router)
    return TestClient(app)


def test_live_proxy_passes_provider_payload_and_freshness_headers(client, monkeypatch):
    calls = []
    payload = {"matches": [{"home": "Real Provider XI", "status": "in_progress"}]}

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        return httpx.Response(200, json=payload, request=httpx.Request("GET", url))

    monkeypatch.setattr(provider.httpx, "get", fake_get)
    response = client.get("/api/cricket/live")

    assert response.status_code == 200
    assert response.json() == payload
    assert response.headers["x-sportscore-stale"] == "false"
    assert response.headers["x-sportscore-fetched-at"]
    assert calls[0][0] == "https://sportscore.com/api/v1/cricket/live/"


def test_fixtures_are_cached_and_forward_only_supported_query(client, monkeypatch):
    calls = []

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        return httpx.Response(200, json={"matches": []}, request=httpx.Request("GET", url))

    monkeypatch.setattr(provider.httpx, "get", fake_get)
    first = client.get("/api/cricket/fixtures?date=2026-12-27")
    second = client.get("/api/cricket/fixtures?date=2026-12-27")

    assert first.status_code == second.status_code == 200
    assert len(calls) == 1
    assert calls[0][0] == "https://sportscore.com/api/v1/fixtures/"
    assert calls[0][1]["params"] == {"sport": "cricket", "date": "2026-12-27"}


def test_match_details_validate_slug_and_use_selected_provider_slug(client, monkeypatch):
    calls = []

    def fake_get(url, **kwargs):
        calls.append(kwargs["params"])
        return httpx.Response(200, json={"match": {"slug": "selected-match"}},
                              request=httpx.Request("GET", url))

    monkeypatch.setattr(provider.httpx, "get", fake_get)
    assert client.get("/api/cricket/match?slug=selected-match").json() == {
        "match": {"slug": "selected-match"}
    }
    assert client.get("/api/cricket/match?slug=../../secret").status_code == 422
    assert calls == [{"sport": "cricket", "slug": "selected-match"}]


def test_provider_error_serves_bounded_stale_copy(client, monkeypatch):
    calls = 0

    def fake_get(url, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(200, json={"matches": [{"slug": "cached"}]},
                                  request=httpx.Request("GET", url))
        raise httpx.ConnectError("transport details must not be returned")

    monkeypatch.setattr(provider.httpx, "get", fake_get)
    assert client.get("/api/cricket/live").status_code == 200
    provider._cache["live"].expires_at = 0
    stale = client.get("/api/cricket/live")

    assert stale.status_code == 200
    assert stale.json() == {"matches": [{"slug": "cached"}]}
    assert stale.headers["x-sportscore-stale"] == "true"
    assert "transport details" not in stale.text


def test_provider_failure_without_cache_returns_sanitized_503(client, monkeypatch):
    def fake_get(url, **kwargs):
        raise httpx.ConnectError("private transport diagnostic")

    monkeypatch.setattr(provider.httpx, "get", fake_get)
    response = client.get("/api/cricket/live")

    assert response.status_code == 503
    assert response.json() == {"detail": "Cricket provider data is temporarily unavailable."}
    assert "private transport diagnostic" not in response.text


def test_concurrent_live_cache_miss_uses_single_provider_request(monkeypatch):
    calls = 0
    calls_lock = Lock()
    payload = {"matches": [1]}

    def fake_get(url, **kwargs):
        nonlocal calls
        with calls_lock:
            calls += 1
        time.sleep(0.05)
        return httpx.Response(200, json=payload, request=httpx.Request("GET", url))

    monkeypatch.setattr(provider.httpx, "get", fake_get)

    def fetch():
        return provider.live_matches().body

    with ThreadPoolExecutor(max_workers=6) as pool:
        responses = list(pool.map(lambda _: fetch(), range(6)))

    assert calls == 1
    assert len(set(responses)) == 1


def test_concurrent_provider_failure_is_coalesced(monkeypatch):
    calls = 0
    calls_lock = Lock()

    def fake_get(url, **kwargs):
        nonlocal calls
        with calls_lock:
            calls += 1
        time.sleep(0.05)
        raise httpx.ConnectError("private transport detail")

    monkeypatch.setattr(provider.httpx, "get", fake_get)

    def fetch():
        try:
            return provider.live_matches().status_code
        except HTTPException as exc:
            return exc.status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        statuses = list(pool.map(lambda _: fetch(), range(6)))

    assert statuses == [503] * 6
    assert calls == 1
