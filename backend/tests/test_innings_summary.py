from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app import ai_budget
from app.ball_models import Ball
from app.database import Base, get_db
from app.innings_summary import choose_highlights, completed_innings, process_summary, verified_facts
from app.innings_summary_models import InningsSummary
from app.models import Match


def make_deliveries(over_runs, wicket_positions=()):
    result = []
    runs = wickets = 0
    for i, scored in enumerate(run for over in over_runs for run in over):
        wicket = i in wicket_positions
        runs += scored
        wickets += int(wicket)
        result.append(SimpleNamespace(seq=i + 1, over_number=i // 6, ball_number=i % 6 + 1,
            runs_off_bat=scored, extras=0, extra_type=None, total_runs=scored, is_legal=True,
            is_wicket=wicket, wicket_type="caught" if wicket else None,
            innings_runs=runs, innings_wickets=wickets, legal_balls=i + 1))
    return result


def deliveries():
    return make_deliveries([
        [0, 0, 0, 1, 1, 0], [4, 4, 3, 4, 2, 1],
        [0, 0, 1, 0, 1, 0], [1, 1, 1, 1, 1, 1],
    ], (1, 2, 13, 14))


def long_meaningful_innings():
    overs = [[1] * 6 for _ in range(20)]
    overs[1] = [4, 4, 4, 4, 1, 1]
    return make_deliveries(overs, (18, 19, 36, 37))


def test_verified_facts_and_three_grounded_choices():
    stats, candidates = verified_facts(deliveries())
    assert (stats["runs"], stats["wickets"], stats["overs"], stats["run_rate"]) == (28, 4, "4.0", 7)
    assert stats["bat_runs"] == 28 and stats["bowling_runs"] == 28
    assert stats["fours"] == 3
    def choose(instruction, facts, field, choices, **kwargs):
        assert kwargs["purpose"] == "summary"
        return choices[-1]
    highlights, status, retry = choose_highlights(stats, candidates, choose)
    assert status == "ready" and retry is None and len(highlights) == 3
    assert all(h in candidates for h in highlights)
    assert [h["over"] for h in highlights] == sorted(h["over"] for h in highlights)


def test_incomplete_history_and_short_innings_never_invent():
    stats, candidates = verified_facts(deliveries()[1:])
    assert stats == {} and candidates == []
    assert choose_highlights(stats, candidates)[1] == "insufficient"
    stats, candidates = verified_facts(deliveries()[:1])
    result, status, _ = choose_highlights(stats, candidates)
    assert status == "insufficient" and len(result) < 3


def test_provider_failure_has_verified_fallback_and_retry(caplog):
    caplog.set_level("INFO")
    stats, candidates = verified_facts(deliveries())
    when = datetime.now(timezone.utc) + timedelta(minutes=5)
    def unavailable(*args, **kwargs):
        raise ai_budget.BudgetDeferred(when)
    result, status, retry = choose_highlights(stats, candidates, unavailable)
    assert status == "fallback" and retry == when and len(result) == 3
    assert "Innings summary AI generation attempt" in caplog.text
    assert "Innings summary fallback exception=BudgetDeferred category=budget_deferred" in caplog.text
    def failure(*args, **kwargs):
        raise HTTPException(503, "unavailable")
    assert choose_highlights(stats, candidates, failure)[1] == "fallback"
    assert "category=ai_service" in caplog.text
    assert "unavailable" not in caplog.text


@pytest.fixture
def sessions():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to a disposable PostgreSQL database")
    root = create_engine(url)
    schema = "test_summary_" + uuid4().hex
    with root.begin() as conn:
        conn.execute(CreateSchema(schema))
    engine = root.execution_options(schema_translate_map={None: schema})
    try:
        Base.metadata.create_all(engine)
        install_history_version_trigger(engine, schema)
        yield sessionmaker(bind=engine, expire_on_commit=False)
    finally:
        with root.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        root.dispose()


def install_history_version_trigger(engine, schema):
    quoted = f'"{schema}"'
    with engine.begin() as conn:
        conn.exec_driver_sql(f"""
            CREATE FUNCTION {quoted}.bump_innings_history_version() RETURNS trigger
            LANGUAGE plpgsql AS $history_version$
            BEGIN
                IF TG_OP = 'DELETE' THEN
                    INSERT INTO {quoted}.innings_history_versions(match_id, innings, version)
                    VALUES (OLD.match_id, OLD.innings, 1)
                    ON CONFLICT (match_id, innings) DO UPDATE
                        SET version = {quoted}.innings_history_versions.version + 1;
                    RETURN OLD;
                ELSIF TG_OP = 'UPDATE' THEN
                    INSERT INTO {quoted}.innings_history_versions(match_id, innings, version)
                    VALUES (OLD.match_id, OLD.innings, 1)
                    ON CONFLICT (match_id, innings) DO UPDATE
                        SET version = {quoted}.innings_history_versions.version + 1;
                    IF (OLD.match_id, OLD.innings) IS DISTINCT FROM (NEW.match_id, NEW.innings) THEN
                        INSERT INTO {quoted}.innings_history_versions(match_id, innings, version)
                        VALUES (NEW.match_id, NEW.innings, 1)
                        ON CONFLICT (match_id, innings) DO UPDATE
                            SET version = {quoted}.innings_history_versions.version + 1;
                    END IF;
                    RETURN NEW;
                ELSE
                    INSERT INTO {quoted}.innings_history_versions(match_id, innings, version)
                    VALUES (NEW.match_id, NEW.innings, 1)
                    ON CONFLICT (match_id, innings) DO UPDATE
                        SET version = {quoted}.innings_history_versions.version + 1;
                    RETURN NEW;
                END IF;
            END;
            $history_version$;
        """)
        conn.exec_driver_sql(f"""
            CREATE TRIGGER trg_balls_innings_history_version
            AFTER INSERT OR UPDATE OR DELETE ON {quoted}.balls
            FOR EACH ROW EXECUTE FUNCTION {quoted}.bump_innings_history_version()
        """)


def seed(sessions, status="completed"):
    with sessions.begin() as db:
        db.add(Match(id="summary", team_a="A", team_b="B", status=status, is_demo=False))
        db.flush()
        balls = deliveries()
        if status == "completed":
            # A short completed history is provable only when its last row
            # records the tenth wicket. The other fixtures use no end marker.
            out = {1, 2, 13, 14, 18, 19, 20, 21, 22, 23}
            rebuilt, wickets = [], 0
            for index, ball in enumerate(balls):
                wicket = index in out
                wickets += int(wicket)
                rebuilt.append(SimpleNamespace(**{**vars(ball), "is_wicket": wicket,
                    "wicket_type": "caught" if wicket else None,
                    "innings_wickets": wickets}))
            balls = rebuilt
        for ball in balls:
            db.add(Ball(match_id="summary", innings=1, **vars(ball)))


def test_only_completed_innings_and_idempotent_concurrent_processing(sessions):
    seed(sessions, "live")
    with sessions() as db:
        assert db.execute(completed_innings("summary", 1)).all() == []
    assert not process_summary(sessions, "summary", 1)
    with sessions.begin() as db:
        db.get(Match, "summary").status = "completed"
    assert process_summary(sessions, "summary", 1,
                           lambda *a, **k: pytest.fail("status alone cannot prove a short final history"))
    assert not process_summary(sessions, "summary", 1)
    with sessions() as db:
        row = db.get(InningsSummary, ("summary", 1))
        assert row.status == "insufficient" and row.statistics == {} and row.attempts == 1


def test_fallback_retries_and_api_reads_without_generation(sessions):
    from app.main import app
    seed(sessions)
    def unavailable(*args, **kwargs):
        raise HTTPException(503)
    assert process_summary(sessions, "summary", 1, unavailable)
    assert not process_summary(sessions, "summary", 1, unavailable)
    def override():
        with sessions() as db:
            yield db
    app.dependency_overrides[get_db] = override
    try:
        with TestClient(app) as client:
            response = client.get("/api/matches/summary/innings/1/summary")
            assert response.status_code == 200
            assert response.json()["status"] == "fallback"
            assert len(response.json()["highlights"]) == 3
            assert client.get("/api/matches/summary/innings/2/summary").status_code == 404
            assert client.get("/api/matches/missing/innings-summaries").status_code == 404
            assert len(client.get("/api/matches/summary/innings-summaries").json()["summaries"]) == 1
    finally:
        app.dependency_overrides.pop(get_db, None)
    with sessions.begin() as db:
        db.get(InningsSummary, ("summary", 1)).next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    assert process_summary(sessions, "summary", 1, lambda *args, **kw: args[3][0])
    with sessions() as db:
        assert db.get(InningsSummary, ("summary", 1)).status == "ready"


def test_summary_budget_is_capped_without_using_commentary_allocation(sessions):
    settings = SimpleNamespace(gemini_daily_request_budget=20, gemini_ask_reserved_requests=5,
        gemini_commentary_daily_budget=2, gemini_summary_daily_budget=1,
        gemini_requests_per_minute=12)
    assert ai_budget.reserve_request("summary", settings, sessions) is None
    assert ai_budget.reserve_request("summary", settings, sessions) is not None
    assert ai_budget.reserve_request("commentary", settings, sessions) is None
    assert ai_budget.reserve_request("commentary", settings, sessions) is None
    assert ai_budget.reserve_request("commentary", settings, sessions) is not None

def expire_claim(sessions):
    from sqlalchemy import func, text, update
    from app.innings_summary_models import InningsSummaryClaim
    with sessions.begin() as db:
        db.execute(update(InningsSummaryClaim).values(
            expires_at=func.clock_timestamp() - text("interval '1 second'")))


def test_crash_after_claim_before_provider_recovers(sessions):
    from app.innings_summary import _claim_summary
    from app.innings_summary_models import InningsSummaryClaim
    seed(sessions)
    owner, stats, candidates, source_version = _claim_summary(sessions, "summary", 1)
    assert stats and candidates
    assert not process_summary(sessions, "summary", 1, lambda *a, **k: pytest.fail("duplicate call"))
    with sessions() as db:
        assert db.get(InningsSummaryClaim, ("summary", 1)).owner == owner
        assert db.get(InningsSummary, ("summary", 1)) is None
    expire_claim(sessions)
    assert process_summary(sessions, "summary", 1, lambda *a, **k: a[3][0])


def test_crash_after_provider_before_save_and_stale_owner_fenced(sessions, monkeypatch):
    from app import innings_summary as summary
    from app.innings_summary_models import InningsSummaryClaim
    seed(sessions)
    calls = []
    def choose(*args, **kwargs):
        # The worker must not retain a checked-out connection during the call.
        assert sessions.kw["bind"].pool.checkedout() == 0
        calls.append(1)
        return args[3][0]
    class WorkerCrash(BaseException):
        pass
    def crash(*args, **kwargs):
        raise WorkerCrash()
    with monkeypatch.context() as patch:
        patch.setattr(summary, "_save_summary", crash)
        with pytest.raises(WorkerCrash):
            process_summary(sessions, "summary", 1, choose)
    with sessions() as db:
        old_owner = db.get(InningsSummaryClaim, ("summary", 1)).owner
    expire_claim(sessions)
    new_owner, stats, candidates, source_version = summary._claim_summary(sessions, "summary", 1)
    assert new_owner != old_owner
    assert not summary._save_summary(sessions, "summary", 1, old_owner, [], "ready", None,
                                     stats, source_version)
    highlights, status, retry = summary.choose_highlights(stats, candidates, choose)
    assert summary._save_summary(sessions, "summary", 1, new_owner, highlights, status,
                                 retry, stats, source_version)
    assert len(calls) == 2  # External calls cannot be exactly-once across a crash.
    with sessions() as db:
        assert db.get(InningsSummary, ("summary", 1)).status == "ready"
        assert db.get(InningsSummaryClaim, ("summary", 1)) is None


def test_connection_loss_after_generation_leaves_recoverable_claim(sessions, monkeypatch):
    from app import innings_summary as summary
    from sqlalchemy.exc import OperationalError
    seed(sessions)
    def disconnected(*args, **kwargs):
        raise OperationalError("connection lost", None, Exception("disconnected"))
    def choose(*args, **kwargs):
        assert sessions.kw["bind"].pool.checkedout() == 0
        sessions.kw["bind"].dispose()
        return args[3][0]
    with monkeypatch.context() as patch:
        patch.setattr(summary, "_save_summary", disconnected)
        with pytest.raises(OperationalError):
            process_summary(sessions, "summary", 1, choose)
    assert not process_summary(sessions, "summary", 1, choose)
    expire_claim(sessions)
    assert process_summary(sessions, "summary", 1, choose)


@pytest.mark.parametrize("failure", ["timeout", "http"])
def test_provider_failure_persists_fallback_without_open_transaction(sessions, monkeypatch, failure):
    import asyncio
    import httpx
    from pydantic import SecretStr
    from app import ai_service
    seed(sessions)
    settings = SimpleNamespace(gemini_api_key=SecretStr("test-placeholder"), gemini_model="test-model")
    monkeypatch.setattr(ai_service, "get_settings", lambda: settings)
    monkeypatch.setattr(ai_budget, "reserve_request", lambda *a, **k: None)
    async def provider(*args, **kwargs):
        assert sessions.kw["bind"].pool.checkedout() == 0
        if failure == "timeout":
            raise asyncio.TimeoutError()
        return httpx.Response(503, request=httpx.Request("POST", "https://example.invalid"))
    monkeypatch.setattr(ai_service, "_bounded_post", provider)
    assert process_summary(sessions, "summary", 1)
    with sessions() as db:
        row = db.get(InningsSummary, ("summary", 1))
        assert row.status == "fallback" and len(row.highlights) == 3
        assert row.next_attempt_at is not None


def test_summary_reservations_are_shared_across_concurrent_workers(sessions):
    settings = SimpleNamespace(gemini_daily_request_budget=20, gemini_ask_reserved_requests=5,
        gemini_commentary_daily_budget=10, gemini_summary_daily_budget=2,
        gemini_requests_per_minute=12)
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: ai_budget.reserve_request("summary", settings, sessions), range(6)))
    assert sum(result is None for result in results) == 2
    assert ai_budget.reserve_request("ask", settings, sessions) is None

def summary_ai_settings():
    from pydantic import SecretStr
    return SimpleNamespace(gemini_api_key=SecretStr("test-placeholder"), gemini_model="test-model",
        gemini_daily_request_budget=20, gemini_ask_reserved_requests=5,
        gemini_commentary_daily_budget=10, gemini_summary_daily_budget=5,
        gemini_requests_per_minute=12)


def gemini_selection_response():
    import httpx
    return httpx.Response(200, request=httpx.Request("POST", "https://example.invalid"),
        json={"candidates": [{"finishReason": "STOP",
            "content": {"parts": [{"text": '{"selection":"1,2,3"}'}]}}]})


@pytest.mark.parametrize("takeover", [False, True])
def test_expired_while_reserving_never_calls_provider(sessions, monkeypatch, takeover):
    from app import ai_service
    from app.innings_summary import _claim_summary
    from app.ai_budget_models import GeminiReservation
    from sqlalchemy import func
    seed(sessions)
    monkeypatch.setattr(ai_service, "get_settings", summary_ai_settings)
    reserved, resume = Event(), Event()
    real_reserve = ai_budget.reserve_request
    def delayed_reserve(kind, settings):
        reserved.set()
        assert resume.wait(10)
        return real_reserve(kind, settings, sessions)
    monkeypatch.setattr(ai_budget, "reserve_request", delayed_reserve)
    async def unexpected(*args, **kwargs):
        pytest.fail("Expired owner must not call Gemini")
    monkeypatch.setattr(ai_service, "_bounded_post", unexpected)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(process_summary, sessions, "summary", 1)
        try:
            assert reserved.wait(10)
            expire_claim(sessions)
            if takeover:
                assert _claim_summary(sessions, "summary", 1) is not None
        finally:
            resume.set()
        assert pending.result(timeout=10) is False
    with sessions() as db:
        assert db.get(InningsSummary, ("summary", 1)) is None
        # The reservation is not refunded even though no request was sent.
        assert db.scalar(select(func.count()).select_from(GeminiReservation)) == 1


def test_valid_owner_renews_before_provider_and_saves(sessions, monkeypatch):
    from app import ai_service
    from app.innings_summary_models import InningsSummaryClaim
    from sqlalchemy import func, text, update
    seed(sessions)
    monkeypatch.setattr(ai_service, "get_settings", summary_ai_settings)
    real_reserve = ai_budget.reserve_request
    def reserve_then_shorten(kind, settings):
        result = real_reserve(kind, settings, sessions)
        with sessions.begin() as db:
            db.execute(update(InningsSummaryClaim).values(
                expires_at=func.clock_timestamp() + text("interval '10 seconds'")))
        return result
    monkeypatch.setattr(ai_budget, "reserve_request", reserve_then_shorten)
    calls = []
    async def provider(*args, **kwargs):
        assert sessions.kw["bind"].pool.checkedout() == 0
        with sessions() as db:
            claim = db.get(InningsSummaryClaim, ("summary", 1))
            now = db.scalar(select(func.clock_timestamp()))
            assert (claim.expires_at - now).total_seconds() > 100
        calls.append(1)
        return gemini_selection_response()
    monkeypatch.setattr(ai_service, "_bounded_post", provider)
    assert process_summary(sessions, "summary", 1)
    assert calls == [1]
    with sessions() as db:
        assert db.get(InningsSummary, ("summary", 1)).status == "ready"
        assert db.get(InningsSummaryClaim, ("summary", 1)) is None


def test_claim_expiring_during_provider_rejects_stale_result(sessions, monkeypatch):
    from app import ai_service
    from app.innings_summary import _claim_summary, _save_summary
    seed(sessions)
    monkeypatch.setattr(ai_service, "get_settings", summary_ai_settings)
    monkeypatch.setattr(ai_budget, "reserve_request", lambda *a, **k: None)
    async def provider(*args, **kwargs):
        expire_claim(sessions)
        owner, stats, candidates, source_version = _claim_summary(sessions, "summary", 1)
        assert _save_summary(sessions, "summary", 1, owner, candidates[:3], "ready", None,
                             stats, source_version)
        return gemini_selection_response()
    monkeypatch.setattr(ai_service, "_bounded_post", provider)
    assert process_summary(sessions, "summary", 1) is False
    with sessions() as db:
        row = db.get(InningsSummary, ("summary", 1))
        assert row.status == "ready" and row.attempts == 1


def test_concurrent_renewal_and_reclaim_respect_owner(sessions):
    from app.innings_summary import _claim_summary, _renew_claim
    from threading import Barrier
    seed(sessions)
    owner, _, _, source_version = _claim_summary(sessions, "summary", 1)
    assert not _renew_claim(sessions, "summary", 1, "different-owner", source_version)
    barrier = Barrier(6)
    def compete(i):
        barrier.wait(timeout=10)
        if i == 0:
            return _renew_claim(sessions, "summary", 1, owner, source_version)
        return _claim_summary(sessions, "summary", 1)
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(compete, range(6)))
    assert results[0] is True and all(result is None for result in results[1:])
    expire_claim(sessions)
    assert not _renew_claim(sessions, "summary", 1, owner, source_version)
    with ThreadPoolExecutor(max_workers=6) as pool:
        claims = list(pool.map(lambda _: _claim_summary(sessions, "summary", 1), range(6)))
    assert sum(claim is not None for claim in claims) == 1
    assert not _renew_claim(sessions, "summary", 1, owner, source_version)

def test_three_meaningful_disjoint_candidates_only():
    stats, candidates = verified_facts(deliveries(), innings_completed=True)
    assert len(candidates) == 3
    assert {c["over"] for c in candidates} == {1, 2, 3}
    assert sum("wickets" in c["text"] for c in candidates) == 2
    assert any("18 runs" in c["text"] for c in candidates)
    result, status, _ = choose_highlights(stats, candidates, lambda *a, **k: a[3][0])
    assert status == "ready" and len(result) == 3
    assert all(c in candidates for c in result)


def test_ordinary_overs_do_not_qualify_or_call_ai():
    stats, candidates = verified_facts(make_deliveries([[1] * 6] * 4), innings_completed=True)
    assert candidates == []
    result, status, _ = choose_highlights(stats, candidates, lambda *a, **k: pytest.fail("no AI call"))
    assert status == "insufficient" and result == []


def test_fewer_than_three_meaningful_events_are_not_padded():
    balls = make_deliveries([[0] * 6, [1] * 6, [0] * 6], (1, 2))
    stats, candidates = verified_facts(balls, innings_completed=True)
    result, status, _ = choose_highlights(stats, candidates, lambda *a, **k: pytest.fail("no AI call"))
    assert status == "insufficient" and len(result) == 1
    assert "2 wickets" in result[0]["text"]


def test_wicket_cluster_and_high_scoring_over_are_verified():
    balls = make_deliveries([[0] * 6, [1] * 6, [4, 4, 3, 3, 2, 2], [0] * 6], (5, 6))
    _, candidates = verified_facts(balls)
    assert any("Overs 1–2 brought 2 wickets for 6 runs." == c["text"] for c in candidates)
    assert any(c["text"] == "Over 3 produced 18 runs." for c in candidates)


def test_scoring_rate_change_and_confirmed_closing_are_distinct():
    balls = make_deliveries([[0] * 6, [1] * 6, [1, 1, 1, 2, 2, 2], [1, 1, 1, 2, 2, 2]])
    _, candidates = verified_facts(balls)
    assert any(c["text"] == "Scoring went up from 6 runs in overs 1–2 to 18 in overs 3–4."
               for c in candidates)
    closing = make_deliveries([[1] * 6, [2] * 6], (11,))
    assert not any("ended with" in c["text"] for c in verified_facts(closing)[1])
    assert any(c["text"] == "The innings ended with a wicket in over 2."
               for c in verified_facts(closing, innings_completed=True)[1])


@pytest.mark.parametrize("damage", ["missing", "snapshot", "position", "runs"])
def test_inconsistent_history_cannot_generate_highlights(damage):
    balls = deliveries()
    if damage == "missing":
        del balls[4]
    elif damage == "snapshot":
        balls[4].innings_runs += 1
    elif damage == "position":
        balls[4].ball_number = 2
    else:
        balls[4].total_runs += 1
    assert verified_facts(balls, innings_completed=True) == ({}, [])


def test_overlapping_events_are_not_counted_twice():
    balls = make_deliveries([[0] * 6, [4, 4, 4, 4, 1, 1], [0] * 6], (6, 7))
    _, candidates = verified_facts(balls, innings_completed=True)
    # The high-scoring over and its wicket cluster describe the same deliveries.
    assert len([c for c in candidates if c["over"] == 2]) == 1
    assert len(candidates) < 3


def test_ai_cannot_add_unverified_facts():
    stats, candidates = verified_facts(deliveries(), innings_completed=True)
    result, status, _ = choose_highlights(stats, candidates,
        lambda *a, **k: "An invented player scored a century.")
    assert status == "fallback" and len(result) == 3
    assert all(c in candidates for c in result)
    assert all("invented" not in c["text"] for c in result)

def seed_many_innings(sessions, count=110):
    with sessions.begin() as db:
        db.add(Match(id="a-history", team_a="A", team_b="B", status="completed", is_demo=False))
        db.flush()
        db.add_all(Ball(match_id="a-history", seq=i, innings=i, over_number=0, ball_number=1,
            runs_off_bat=1, extras=0, total_runs=1, is_legal=True, is_wicket=False,
            innings_runs=1, innings_wickets=0, legal_balls=1) for i in range(1, count + 1))


def test_scans_are_bounded_and_history_pages_do_not_hide_innings(sessions):
    from app.innings_summary import scan_innings
    from app.main import app
    seed_many_innings(sessions)
    with sessions() as db:
        first = db.execute(scan_innings(after=None, limit=64)).mappings().all()
        second = db.execute(scan_innings(after=(first[-1]["match_id"], first[-1]["innings"]),
                                         limit=64)).mappings().all()
        assert len(first) == 64 and len(second) == 46
        assert [r["innings"] for r in first + second] == list(range(1, 111))
        assert all(r["complete"] for r in first + second)
    def override():
        with sessions() as db:
            yield db
    app.dependency_overrides[get_db] = override
    try:
        with TestClient(app) as client:
            pages = []
            before = None
            while True:
                params = {} if before is None else {"before": before}
                response = client.get("/api/matches/a-history/innings-summaries", params=params)
                assert response.status_code == 200
                page = response.json()["summaries"]
                assert len(page) <= 50
                pages.extend(row["innings"] for row in page)
                if len(page) < 50:
                    break
                before = page[-1]["innings"]
            assert pages == list(range(110, 0, -1))
            assert client.get("/api/matches/a-history/innings-summaries?limit=101").status_code == 422
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_worker_advances_past_persistent_failures(sessions, monkeypatch):
    from app import innings_summary_worker as worker
    seed_many_innings(sessions, 80)
    attempted = []
    def process(_, match_id, innings):
        attempted.append(innings)
        if innings <= 8:
            raise RuntimeError("persistent test failure")
        return True
    monkeypatch.setattr(worker, "process_summary", process)
    cursor = None
    for _ in range(12):
        _, cursor, _ = worker.run_batch(sessions, cursor=cursor)
        if cursor is None:
            break
    assert attempted == list(range(1, 81))

def test_scan_progress_polls_tail_and_reconciles_older_keys():
    from app.innings_summary_worker import ScanProgress, RECONCILE_SECONDS
    progress = ScanProgress()
    progress.advance(("a", 8), ("a", 8), 0)
    assert progress.cursor == ("a", 8) and progress.sweeping
    progress.advance(None, ("z", 3), 10)
    assert progress.cursor == ("z", 3) and not progress.sweeping
    progress.advance(None, ("z", 3), 10 + RECONCILE_SECONDS - 1)
    assert progress.cursor == ("z", 3)
    progress.advance(None, ("z", 3), 10 + RECONCILE_SECONDS)
    assert progress.cursor is None and progress.sweeping


def make_history_retry_due(sessions):
    from sqlalchemy import func, update
    with sessions.begin() as db:
        db.execute(update(InningsSummary).where(InningsSummary.match_id == "summary")
                   .values(next_attempt_at=func.clock_timestamp() - timedelta(seconds=1)))


def seed_long_summary(sessions):
    with sessions.begin() as db:
        db.add(Match(id="summary", team_a="A", team_b="B", status="live", is_demo=False))
        db.flush()
        db.add_all(Ball(match_id="summary", innings=1, **vars(ball))
                    for ball in long_meaningful_innings())
        next_innings = make_deliveries([[1] * 6])
        db.add_all(Ball(match_id="summary", innings=2, **{
            **vars(ball), "seq": ball.seq + 120,
        }) for ball in next_innings)


def change_early_delivery_consistently(sessions):
    """Change one scoring event and retain internally consistent later snapshots."""
    from sqlalchemy import update
    with sessions.begin() as db:
        db.execute(update(Ball).where(Ball.match_id == "summary", Ball.innings == 1,
                                      Ball.seq == 5).values(
            runs_off_bat=2, total_runs=2, innings_runs=6))
        db.execute(update(Ball).where(Ball.match_id == "summary", Ball.innings == 1,
                                      Ball.seq > 5).values(innings_runs=Ball.innings_runs + 1))


@pytest.mark.parametrize("damage", ["missing", "snapshot"])
def test_incomplete_history_is_reconsidered_after_repair(sessions, monkeypatch, damage):
    from sqlalchemy import delete, update
    from app import innings_summary_worker as worker
    seed(sessions)
    with sessions.begin() as db:
        condition = (Ball.match_id == "summary", Ball.seq == 5)
        if damage == "missing":
            db.execute(delete(Ball).where(*condition))
        else:
            db.execute(update(Ball).where(*condition).values(innings_runs=999))
    calls = []
    def choose(*args, **kwargs):
        calls.append(1)
        return args[3][0]
    assert process_summary(sessions, "summary", 1, choose)
    assert calls == []
    with sessions() as db:
        row = db.get(InningsSummary, ("summary", 1))
        assert row.status == "insufficient" and row.statistics == {}
        assert row.next_attempt_at is None
    with sessions.begin() as db:
        if damage == "missing":
            db.add(Ball(match_id="summary", innings=1, **vars(deliveries()[4])))
        else:
            db.execute(update(Ball).where(*condition).values(innings_runs=deliveries()[4].innings_runs))
    make_history_retry_due(sessions)
    monkeypatch.setattr(worker, "process_summary",
                        lambda factory, match, innings: process_summary(factory, match, innings, choose))
    # The periodic sweep revisits keys behind the high-water mark.
    progress = worker.ScanProgress(cursor=("z", 1), sweeping=False, reconcile_at=60)
    progress.advance(None, ("z", 1), 60)
    assert progress.cursor is None
    count, _, _ = worker.run_batch(sessions, cursor=progress.cursor)
    assert count == 1 and calls == [1]
    with sessions() as db:
        row = db.get(InningsSummary, ("summary", 1))
        assert row.status == "ready" and row.attempts == 2
        assert row.statistics["runs"] == 28 and len(row.highlights) == 3


def test_trailing_delivery_restoration_invalidates_saved_summary(sessions, monkeypatch):
    from sqlalchemy import delete, select
    from app import innings_summary_worker as worker
    from app.innings_summary_models import InningsHistoryVersion
    seed_long_summary(sessions)
    original = long_meaningful_innings()
    assert process_summary(sessions, "summary", 1, lambda *a, **k: a[3][0])
    with sessions() as db:
        prior_version = db.get(InningsSummary, ("summary", 1)).source_version
    with sessions.begin() as db:
        db.execute(delete(Ball).where(Ball.match_id == "summary", Ball.innings == 1,
                                      Ball.seq > 115))
    assert process_summary(sessions, "summary", 1,
                           lambda *a, **k: pytest.fail("known sequence gap must not call AI"))
    with sessions() as db:
        saved = db.get(InningsSummary, ("summary", 1))
        old_version = saved.source_version
        assert old_version > prior_version
        assert saved.status == "insufficient" and saved.statistics == {}

    with sessions.begin() as db:
        db.add_all(Ball(match_id="summary", innings=1, **vars(ball)) for ball in original[115:])
    with sessions() as db:
        current_version = db.scalar(select(InningsHistoryVersion.version).where(
            InningsHistoryVersion.match_id == "summary", InningsHistoryVersion.innings == 1))
        assert current_version > old_version

    # A changed watermark hides the old summary from the unchanged API shape.
    from app.innings_summary_routes import serialize
    assert serialize("summary", 1, saved, current_version) == {
        "match_id": "summary", "innings": 1, "status": "pending",
        "statistics": None, "highlights": [],
    }
    monkeypatch.setattr(worker, "process_summary",
        lambda factory, match, innings: process_summary(factory, match, innings,
                                                        lambda *a, **k: a[3][0]))
    assert worker.run_batch(sessions)[0] == 1
    with sessions() as db:
        refreshed = db.get(InningsSummary, ("summary", 1))
        assert refreshed.statistics["legal_balls"] == 120
        assert refreshed.source_version == current_version
        assert refreshed.attempts == 3


def test_changed_source_after_valid_summary_regenerates(sessions, monkeypatch):
    from app import innings_summary_worker as worker
    seed_long_summary(sessions)
    assert process_summary(sessions, "summary", 1, lambda *a, **k: a[3][0])
    with sessions() as db:
        original = db.get(InningsSummary, ("summary", 1)).source_version
    change_early_delivery_consistently(sessions)
    calls = []
    monkeypatch.setattr(worker, "process_summary",
        lambda factory, match, innings: (calls.append((match, innings)) or
            process_summary(factory, match, innings, lambda *a, **k: a[3][0])))
    assert worker.run_batch(sessions)[0] == 1
    with sessions() as db:
        updated = db.get(InningsSummary, ("summary", 1))
        assert updated.source_version > original
    assert updated.statistics["runs"] == 133
    assert updated.attempts == 2 and len(updated.highlights) == 3
    assert calls == [("summary", 1)]


def test_source_change_during_provider_cannot_save_stale_summary(sessions):
    from sqlalchemy import update
    seed_long_summary(sessions)
    assert process_summary(sessions, "summary", 1, lambda *a, **k: a[3][0])
    with sessions() as db:
        saved_before = db.get(InningsSummary, ("summary", 1))
        prior_version = saved_before.source_version
        prior_highlights = list(saved_before.highlights)
    change_early_delivery_consistently(sessions)

    def change_again_while_provider_runs(*args, **kwargs):
        with sessions.begin() as db:
            db.execute(update(Ball).where(Ball.match_id == "summary", Ball.innings == 1,
                                          Ball.seq == 5).values(innings_runs=999))
        return args[3][0]

    assert not process_summary(sessions, "summary", 1, change_again_while_provider_runs)
    with sessions() as db:
        saved_after = db.get(InningsSummary, ("summary", 1))
        assert saved_after.source_version == prior_version
        assert saved_after.highlights == prior_highlights
        assert db.get(Ball, 5).innings_runs == 999


def test_all_out_short_innings_is_complete(sessions):
    from app.innings_summary import completed_innings
    balls = make_deliveries([[1] * 6, [1] * 4], tuple(range(10)))
    with sessions.begin() as db:
        db.add(Match(id="summary", team_a="A", team_b="B", status="live", is_demo=False))
        db.flush()
        db.add_all(Ball(match_id="summary", innings=1, **vars(ball)) for ball in balls)
    with sessions() as db:
        assert db.execute(completed_innings("summary", 1)).first()
    stats, _ = verified_facts(balls)
    assert stats["legal_balls"] == 10 and stats["wickets"] == 10
    assert process_summary(sessions, "summary", 1,
                           lambda *a, **k: pytest.fail("two overlapping wicket candidates are insufficient"))
    with sessions() as db:
        row = db.get(InningsSummary, ("summary", 1))
        assert row.status == "insufficient" and row.statistics["wickets"] == 10


def test_confirmed_short_completed_innings_is_not_forced_to_120_balls(sessions):
    from app.innings_summary import completed_innings
    balls = make_deliveries([[0, 0, 0, 1, 1, 0], [4, 4, 3, 4, 2, 1],
                             [0, 0, 1, 0, 1, 0]], (1, 2))
    with sessions.begin() as db:
        db.add(Match(id="summary", team_a="A", team_b="B", status="live", is_demo=False))
        db.flush()
        db.add_all(Ball(match_id="summary", innings=1, **vars(ball)) for ball in balls)
        next = make_deliveries([[1]])[0]
        db.add(Ball(match_id="summary", innings=2, **{
            **vars(next), "seq": len(balls) + 1,
        }))
    with sessions() as db:
        assert db.execute(completed_innings("summary", 1)).first()
    assert process_summary(sessions, "summary", 1,
                           lambda *a, **k: pytest.fail("verified facts yield too few distinct highlights"))
    with sessions() as db:
        row = db.get(InningsSummary, ("summary", 1))
        assert row.status == "insufficient" and row.statistics["legal_balls"] == 18


def test_short_successful_chase_is_proven_by_stored_terminal_score(sessions):
    from app.innings_summary_models import InningsHistoryVersion
    first = make_deliveries([
        [4, 4, 4, 4, 1, 1], [4, 4, 4, 4, 1, 1],
        [4, 4, 4, 3, 1, 1], [4, 4, 4, 3, 1, 1],
    ])
    chase = make_deliveries([
        [4, 4, 4, 4, 1, 1], [4, 4, 4, 4, 1, 1],
        [4, 4, 4, 4, 1, 1], [4, 4, 4, 3, 0, 2],
    ], (1, 2, 13, 14))
    with sessions.begin() as db:
        db.add(Match(id="summary", team_a="A", team_b="B", status="completed", is_demo=False))
        db.flush()
        db.add_all(Ball(match_id="summary", innings=1, **vars(ball)) for ball in first)
        db.add_all(Ball(match_id="summary", innings=2, **{
            **vars(ball), "seq": len(first) + ball.seq,
        }) for ball in chase)

    assert process_summary(sessions, "summary", 2, lambda *a, **k: a[3][0])
    assert not process_summary(sessions, "summary", 2)
    with sessions() as db:
        row = db.get(InningsSummary, ("summary", 2))
        assert row.status == "ready" and row.statistics["runs"] == 71
        assert row.statistics["legal_balls"] == 24 and len(row.highlights) == 3
        from app.innings_summary_routes import serialize
        version = db.scalar(select(InningsHistoryVersion.version).where(
            InningsHistoryVersion.match_id == "summary", InningsHistoryVersion.innings == 2))
        assert serialize("summary", 2, row, version)["status"] == "ready"


def test_short_final_innings_with_missing_trailing_suffix_fails_closed(sessions):
    original = make_deliveries([[1] * 6 for _ in range(20)])
    with sessions.begin() as db:
        db.add(Match(id="summary", team_a="A", team_b="B", status="completed", is_demo=False))
        db.flush()
        db.add_all(Ball(match_id="summary", innings=1, **vars(ball)) for ball in original[:-5])

    assert process_summary(sessions, "summary", 1,
                           lambda *a, **k: pytest.fail("unproven short final history must not call AI"))
    with sessions() as db:
        row = db.get(InningsSummary, ("summary", 1))
        assert row.status == "insufficient" and row.statistics == {} and row.highlights == []


def test_concurrent_reconciliation_regenerates_once(sessions, monkeypatch):
    from threading import Event
    from app import innings_summary_worker as worker
    seed_long_summary(sessions)
    assert process_summary(sessions, "summary", 1, lambda *a, **k: a[3][0])
    change_early_delivery_consistently(sessions)
    entered, release = Event(), Event()
    calls = []
    def choose(*args, **kwargs):
        calls.append(1)
        entered.set()
        assert release.wait(10)
        return args[3][0]
    monkeypatch.setattr(worker, "process_summary",
        lambda factory, match, innings: process_summary(factory, match, innings, choose))
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(worker.run_batch, sessions)
        assert entered.wait(10)
        second = pool.submit(worker.run_batch, sessions)
        try:
            assert second.result(timeout=10)[0] == 0
        finally:
            release.set()
        assert first.result(timeout=10)[0] == 1
    assert calls == [1]


def test_unchanged_source_watermark_does_not_regenerate(sessions, monkeypatch):
    from app import innings_summary_worker as worker
    seed_long_summary(sessions)
    assert process_summary(sessions, "summary", 1, lambda *a, **k: a[3][0])
    monkeypatch.setattr(worker, "process_summary",
                        lambda *a: pytest.fail("unchanged source must not regenerate"))
    for _ in range(3):
        assert worker.run_batch(sessions)[0] == 0


def test_valid_insufficient_and_ready_summaries_are_not_regenerated(sessions, monkeypatch):
    from app import innings_summary_worker as worker
    with sessions.begin() as db:
        db.add(Match(id="summary", team_a="A", team_b="B", status="completed", is_demo=False))
        db.flush()
        db.add_all(Ball(match_id="summary", innings=1, **vars(b))
                   for b in make_deliveries([[1] * 6 for _ in range(20)]))
    assert process_summary(sessions, "summary", 1, lambda *a, **k: pytest.fail("no AI call"))
    with sessions() as db:
        row = db.get(InningsSummary, ("summary", 1))
        assert row.status == "insufficient" and row.statistics and row.next_attempt_at is None
    monkeypatch.setattr(worker, "process_summary", lambda *a: pytest.fail("already settled"))
    for _ in range(3):
        assert worker.run_batch(sessions)[0] == 0
    assert not process_summary(sessions, "summary", 1)
    with sessions() as db:
        assert db.get(InningsSummary, ("summary", 1)).attempts == 1

    # A ready result is also preserved even if the underlying history changes.
    from sqlalchemy import update
    with sessions.begin() as db:
        db.execute(update(InningsSummary).values(status="ready"))
    assert worker.run_batch(sessions)[0] == 0
    assert not process_summary(sessions, "summary", 1)


def test_concurrent_reconsideration_and_expired_claim(sessions):
    from app.innings_summary import _claim_summary, _save_summary
    from app.innings_summary_models import InningsSummaryClaim
    from sqlalchemy import update
    seed(sessions)
    with sessions.begin() as db:
        db.execute(update(Ball).where(Ball.seq == 5).values(innings_runs=999))
    assert process_summary(sessions, "summary", 1, lambda *a, **k: pytest.fail("no AI call"))
    with sessions.begin() as db:
        db.execute(update(Ball).where(Ball.seq == 5).values(innings_runs=deliveries()[4].innings_runs))
    make_history_retry_due(sessions)
    with ThreadPoolExecutor(max_workers=4) as pool:
        claims = list(pool.map(lambda _: _claim_summary(sessions, "summary", 1), range(4)))
    winners = [claim for claim in claims if claim is not None]
    assert len(winners) == 1
    old_owner, stats, candidates, source_version = winners[0]
    expire_claim(sessions)
    assert process_summary(sessions, "summary", 1, lambda *a, **k: a[3][0])
    assert not _save_summary(sessions, "summary", 1, old_owner, candidates[:3],
                             "ready", None, stats, source_version)
    with sessions() as db:
        row = db.get(InningsSummary, ("summary", 1))
        assert row.status == "ready" and row.attempts == 2
        assert db.get(InningsSummaryClaim, ("summary", 1)) is None
