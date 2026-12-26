"""PostgreSQL integration tests for shared Gemini budgets."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app import ai_budget
from app.ai_budget_models import GeminiReservation
from app.database import Base


@pytest.fixture
def budget_sessions():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to a disposable PostgreSQL database")
    root = create_engine(url)
    schema = "test_budget_" + uuid4().hex
    with root.begin() as conn:
        conn.execute(CreateSchema(schema))
    engine = root.execution_options(schema_translate_map={None: schema})
    try:
        Base.metadata.create_all(engine)
        yield sessionmaker(bind=engine, expire_on_commit=False)
    finally:
        with root.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        root.dispose()


def limits(**changes):
    return SimpleNamespace(**dict({
        "gemini_daily_request_budget": 5,
        "gemini_commentary_daily_budget": 2,
        "gemini_ask_reserved_requests": 0,
        "gemini_requests_per_minute": 12,
        "gemini_backoff_base_seconds": 30,
        "gemini_backoff_max_seconds": 3600,
    }, **changes))


def test_commentary_budget_reserves_capacity_for_interactive(budget_sessions):
    config = limits()
    assert ai_budget.reserve_request("commentary", config, budget_sessions) is None
    assert ai_budget.reserve_request("commentary", config, budget_sessions) is None
    assert ai_budget.reserve_request("commentary", config, budget_sessions) is not None
    for _ in range(3):
        assert ai_budget.reserve_request("interactive", config, budget_sessions) is None
    assert ai_budget.reserve_request("interactive", config, budget_sessions) is not None


def test_concurrent_instances_cannot_exceed_minute_or_daily_limit(budget_sessions):
    config = limits(gemini_daily_request_budget=7, gemini_requests_per_minute=4)
    def reserve(_):
        return ai_budget.reserve_request("interactive", config, budget_sessions)
    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(reserve, range(24)))
    assert results.count(None) == 4
    with budget_sessions() as db:
        assert db.scalar(select(func.count()).select_from(GeminiReservation)) == 4


def test_throttle_honors_retry_after_and_blocks_all_kinds(budget_sessions):
    config = limits()
    before = datetime.now(timezone.utc)
    until = ai_budget.record_throttle(config, "120", budget_sessions)
    assert 115 <= (until - before).total_seconds() <= 125
    assert ai_budget.reserve_request("commentary", config, budget_sessions) == until
    assert ai_budget.reserve_request("interactive", config, budget_sessions) == until


def test_invalid_retry_after_uses_bounded_backoff(budget_sessions):
    config = limits(gemini_backoff_base_seconds=30, gemini_backoff_max_seconds=60)
    before = datetime.now(timezone.utc)
    first = ai_budget.record_throttle(config, "invalid", budget_sessions)
    second = ai_budget.record_throttle(config, None, budget_sessions)
    assert 29 <= (first - before).total_seconds() <= 37
    assert 59 <= (second - before).total_seconds() <= 61


def test_retry_after_http_date_and_invalid_values():
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert ai_budget._retry_delay("Thu, 01 Jan 2026 00:02:00 GMT", now) == 120
    for value in (None, "bad", "-1", "999999999999999999999999"):
        assert ai_budget._retry_delay(value, now) is None


def test_unsampled_ball_persists_fallback_without_provider(budget_sessions, monkeypatch):
    from app import commentary_worker
    from app.ball_models import Ball
    from app.commentary_models import BallCommentary
    from app.models import Match

    monkeypatch.setattr(commentary_worker, "get_settings",
                        lambda: SimpleNamespace(gemini_commentary_every_n_balls=2))
    with budget_sessions.begin() as db:
        db.add(Match(id="budget", team_a="A", team_b="B"))
        db.flush()
        ball = Ball(match_id="budget", seq=2, innings=1, over_number=0, ball_number=2,
                    runs_off_bat=1, extras=0, total_runs=1, is_legal=True, is_wicket=False,
                    innings_runs=2, innings_wickets=0, legal_balls=2)
        db.add(ball)
        db.flush()
        ball_id = ball.id

    def unexpected_provider(ball):
        pytest.fail("Unsampled delivery called the provider")

    assert commentary_worker.process_ball(budget_sessions, ball_id, unexpected_provider)
    with budget_sessions() as db:
        row = db.get(BallCommentary, ball_id)
        assert row.source == "fallback"
        assert row.next_attempt_at is None
        assert row.text


def test_provider_429_sets_shared_cooldown_and_prevents_repeat(budget_sessions, monkeypatch):
    import httpx
    from pydantic import SecretStr
    from app import ai_service

    config = limits()
    config.gemini_api_key = SecretStr("test-only")
    config.gemini_model = "test-model"
    monkeypatch.setattr(ai_service, "get_settings", lambda: config)
    reserve, throttle = ai_budget.reserve_request, ai_budget.record_throttle
    monkeypatch.setattr(ai_budget, "reserve_request",
                        lambda kind, settings: reserve(kind, settings, budget_sessions))
    monkeypatch.setattr(ai_budget, "record_throttle",
                        lambda settings, header: throttle(settings, header, budget_sessions))
    calls = []
    def post(url, **kwargs):
        calls.append(1)
        return httpx.Response(429, headers={"Retry-After": "120"}, request=httpx.Request("POST", url))
    monkeypatch.setattr(ai_service.httpx, "post", post)
    with pytest.raises(ai_budget.BudgetDeferred):
        ai_service.question_topic("What is the score?")
    with pytest.raises(ai_budget.BudgetDeferred):
        ai_service.question_topic("What is the score?")
    assert len(calls) == 1


def test_ask_capacity_is_reserved_even_when_other_features_are_busy(budget_sessions):
    config = limits(gemini_ask_reserved_requests=2, gemini_commentary_daily_budget=5)
    for _ in range(3):
        assert ai_budget.reserve_request("interactive", config, budget_sessions) is None
    assert ai_budget.reserve_request("interactive", config, budget_sessions) is not None
    assert ai_budget.reserve_request("commentary", config, budget_sessions) is not None
    assert ai_budget.reserve_request("ask", config, budget_sessions) is None
    assert ai_budget.reserve_request("ask", config, budget_sessions) is None
    assert ai_budget.reserve_request("ask", config, budget_sessions) is not None
