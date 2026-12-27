"""Step 8 integration checks using an isolated PostgreSQL schema."""
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import threading
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.ball_models import Ball
from app.commentary_models import BallCommentary
from app.commentary_worker import process_ball, run_batch
from app.database import Base
from app.match_intelligence import commentary_options
from app.models import Match


@pytest.fixture
def intelligence_db():
    # Register all application models before creating the isolated schema.
    from app import main  # noqa: F401
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to a disposable PostgreSQL database")
    root = create_engine(url)
    schema = "test_intelligence_" + uuid4().hex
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


def seed_ball(db, seq=1, match_id="test"):
    ball = Ball(match_id=match_id, seq=seq, innings=1, over_number=0,
                ball_number=seq, runs_off_bat=4, extras=0, extra_type=None,
                total_runs=4, is_legal=True, is_wicket=False, wicket_type=None,
                innings_runs=4 * seq, innings_wickets=0, legal_balls=seq)
    db.add(ball)
    db.flush()
    return ball


def test_one_commentary_per_ball(intelligence_db):
    with intelligence_db.begin() as db:
        db.add(Match(id="test", team_a="A", team_b="B"))
        db.flush()
        ball_id = seed_ball(db).id
        db.add(BallCommentary(ball_id=ball_id, text="A boundary.", source="fallback", attempts=1))
    with pytest.raises(IntegrityError):
        with intelligence_db.begin() as db:
            db.add(BallCommentary(ball_id=ball_id, text="Four runs.", source="ai", attempts=1))
    with intelligence_db() as db:
        assert len(db.scalars(select(BallCommentary)).all()) == 1


def test_worker_fallback_recovery_and_upgrade(intelligence_db, monkeypatch):
    from app import commentary_worker
    with intelligence_db.begin() as db:
        db.add(Match(id="test", team_a="A", team_b="B"))
        db.flush()
        ball_id = seed_ball(db).id

    def unavailable(ball):
        raise RuntimeError("provider unavailable")

    monkeypatch.setattr(commentary_worker, "generate_commentary", unavailable)
    assert run_batch(intelligence_db) == 1
    with intelligence_db.begin() as db:
        row = db.get(BallCommentary, ball_id)
        assert row.source == "fallback" and row.attempts == 1
        row.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    monkeypatch.setattr(commentary_worker, "generate_commentary", lambda ball: commentary_options(ball)[1])
    assert run_batch(intelligence_db) == 1
    assert run_batch(intelligence_db) == 0
    with intelligence_db() as db:
        row = db.get(BallCommentary, ball_id)
        assert (row.source, row.attempts, row.next_attempt_at) == ("ai", 2, None)
        assert row.ball_id == ball_id


def test_worker_lock_and_live_storage_are_independent(intelligence_db, monkeypatch):
    from fastapi.testclient import TestClient
    from app import realtime
    from app.main import app
    with intelligence_db.begin() as db:
        db.add(Match(id="test", team_a="A", team_b="B"))
        db.flush()
        ball_id = seed_ball(db).id
    entered, release = threading.Event(), threading.Event()

    def slow_provider(ball):
        entered.set()
        assert release.wait(10)
        return commentary_options(ball)[0]

    monkeypatch.setattr(realtime, "SessionLocal", intelligence_db)
    with ThreadPoolExecutor(max_workers=2) as pool:
        work = pool.submit(process_ball, intelligence_db, ball_id, slow_provider)
        try:
            assert entered.wait(10)
            assert not process_ball(intelligence_db, ball_id, slow_provider)
            with TestClient(app) as client:
                with client.websocket_connect("/ws?matchId=test&since=0") as ws:
                    ws.send_json({"type": "auth"})
                    assert ws.receive_json() == {"type": "ready"}
                    assert ws.receive_json()["seq"] == 1
                    with intelligence_db.begin() as db:
                        seed_ball(db, seq=2)
                    assert ws.receive_json()["seq"] == 2
        finally:
            release.set()
        assert work.result(timeout=10)
    with intelligence_db() as db:
        assert len(db.scalars(select(BallCommentary)).all()) == 1


def test_commentary_api_uses_ball_sequence(intelligence_db):
    from fastapi.testclient import TestClient
    from app.database import get_db
    from app.main import app

    with intelligence_db.begin() as db:
        db.add(Match(id="test", team_a="A", team_b="B"))
        db.flush()
        first = seed_ball(db, 1).id
        second = seed_ball(db, 2).id
        db.add_all([BallCommentary(ball_id=first, text="First", source="ai", attempts=1),
                    BallCommentary(ball_id=second, text="Second", source="fallback", attempts=1)])

    def override():
        with intelligence_db() as db:
            yield db

    app.dependency_overrides[get_db] = override
    try:
        with TestClient(app) as client:
            response = client.get("/api/matches/test/commentary?since=1&through=2")
            assert response.json() == {"commentary": [
                {"seq": 2, "innings": 1, "text": "Second", "source": "fallback"}]}
            assert client.get("/api/matches/missing/commentary?through=1").status_code == 404
            assert client.get("/api/matches/test/commentary?through=501").status_code == 422
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_ask_uses_verified_facts_and_handles_failures(intelligence_db, monkeypatch):
    from fastapi import HTTPException
    from fastapi.testclient import TestClient
    from app import ai_service
    from app.database import get_db
    from app.main import app

    with intelligence_db.begin() as db:
        db.add(Match(id="test", team_a="A", team_b="B"))
        db.flush()
        seed_ball(db, 1)
        seed_ball(db, 2)

    def override():
        with intelligence_db() as db:
            yield db

    app.dependency_overrides[get_db] = override
    try:
        with TestClient(app) as client:
            monkeypatch.setattr(ai_service, "question_topic", lambda q: "score")
            monkeypatch.setattr(ai_service, "select_wording", lambda *args, **kwargs: "Invented score 999")
            response = client.post("/api/matches/test/ask", json={"question": "Summarize the latest innings score for me"})
            assert response.json() == {"answer": "Innings 1 is 8/0 after 0.2 overs."}
            monkeypatch.setattr(ai_service, "question_topic", lambda q: "unsupported")
            response = client.post("/api/matches/test/ask", json={"question": "Who is the top scorer?"})
            assert "not available" in response.json()["answer"]
            assert client.post("/api/matches/test/ask", json={"question": "  "}).status_code == 422
            assert client.post("/api/matches/missing/ask", json={"question": "Score?"}).status_code == 404

            def unavailable(q):
                raise HTTPException(503, "AI service is unavailable")

            monkeypatch.setattr(ai_service, "question_topic", unavailable)
            response = client.post("/api/matches/test/ask", json={"question": "Can you tell me the current score?"})
            assert response.json() == {"answer": "Innings 1 is 8/0 after 0.2 overs."}
            response = client.post("/api/matches/test/ask", json={"question": "Describe the entire match"})
            assert response.json() == {"answer": "That statistic is not available from the stored delivery data."}
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_new_deliveries_get_distinct_grounded_commentary(intelligence_db, monkeypatch):
    from app import commentary_worker
    with intelligence_db.begin() as db:
        db.add(Match(id="test", team_a="A", team_b="B"))
        db.flush()
        first = seed_ball(db, 1).id
    monkeypatch.setattr(commentary_worker, "generate_commentary", lambda ball: "A made-up six.")
    assert run_batch(intelligence_db) == 1
    with intelligence_db.begin() as db:
        assert db.get(BallCommentary, first).source == "fallback"
        second = seed_ball(db, 2).id
    monkeypatch.setattr(commentary_worker, "generate_commentary", lambda ball: commentary_options(ball)[1])
    assert run_batch(intelligence_db) == 1
    with intelligence_db() as db:
        assert db.get(BallCommentary, second).source == "ai"
        assert db.get(BallCommentary, first).source == "fallback"
        assert db.get(Ball, second).seq == 2


def test_every_persisted_delivery_is_queued_for_ai_commentary(intelligence_db, monkeypatch):
    from app import commentary_worker
    attempts = []
    with intelligence_db.begin() as db:
        db.add(Match(id="all-ai", team_a="A", team_b="B"))
        db.flush()
        ids = [seed_ball(db, seq, match_id="all-ai").id for seq in range(1, 5)]

    def generate(ball):
        attempts.append(ball.seq)
        return commentary_options(ball)[0]

    monkeypatch.setattr(commentary_worker, "generate_commentary", generate)
    assert run_batch(intelligence_db) == 4
    with intelligence_db() as db:
        assert attempts == [1, 2, 3, 4]
        assert [db.get(BallCommentary, ball_id).source for ball_id in ids] == ["ai"] * 4


def test_existing_login_and_chat_contracts(intelligence_db, monkeypatch):
    import secrets
    from fastapi.testclient import TestClient
    from app import ai_service
    from app.database import get_db
    from app.main import app

    with intelligence_db.begin() as db:
        db.add(Match(id="test", team_a="A", team_b="B"))

    def override():
        with intelligence_db() as db:
            yield db

    app.dependency_overrides[get_db] = override
    monkeypatch.setattr(ai_service, "moderate", lambda text: True)
    try:
        with TestClient(app) as client:
            credentials = {"email": "fixture@example.com", "password": secrets.token_urlsafe(24)}
            signup = client.post("/api/auth/signup", json={**credentials, "name": "Fixture"})
            assert signup.status_code == 201 and signup.json()["user"]["role"] == "fan"
            login = client.post("/api/auth/login", json=credentials)
            assert login.status_code == 200
            headers = {"Authorization": "Bearer " + login.json()["token"]}
            assert client.post("/api/matches/test/chat", json={"text": "Great shot!"}).status_code in (401, 403)
            sent = client.post("/api/matches/test/chat", json={"text": "Great shot!"}, headers=headers)
            assert sent.status_code == 201
            assert client.get("/api/matches/test/chat").json()[0]["text"] == "Great shot!"
            monkeypatch.setattr(ai_service, "moderate", lambda text: False)
            assert client.post("/api/matches/test/chat", json={"text": "Blocked"}, headers=headers).status_code == 422
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_ask_local_facts_without_provider(intelligence_db, monkeypatch):
    from fastapi.testclient import TestClient
    from app import ai_service
    from app.database import get_db
    from app.main import app

    with intelligence_db.begin() as db:
        db.add_all([Match(id="test", team_a="A", team_b="B"),
                    Match(id="other", team_a="C", team_b="D")])
        db.flush()
        seed_ball(db, 1)
        latest = seed_ball(db, 3)
        latest.innings_wickets = 2
        seed_ball(db, 4, "other")

    def unexpected_provider(*args, **kwargs):
        pytest.fail("A known factual question should not call Gemini")

    monkeypatch.setattr(ai_service, "question_topic", unexpected_provider)
    monkeypatch.setattr(ai_service, "select_wording", unexpected_provider)

    def override():
        with intelligence_db() as db:
            yield db

    app.dependency_overrides[get_db] = override
    try:
        with TestClient(app) as client:
            cases = {
                "What is the current score?": "Innings 1 is 12/2 after 0.3 overs.",
                "Can you tell me the current score?": "Innings 1 is 12/2 after 0.3 overs.",
                "How many wickets have fallen?": "Innings 1 has lost 2 wickets.",
                "What is the current over?": "Innings 1 is 3 legal deliveries into over 1.",
                "What is the current run rate?": "The current run rate is 24.00.",
                "Who is batting currently?": "That statistic is not available from the stored delivery data.",
                "Which team is batting?": "That statistic is not available from the stored delivery data.",
            }
            for question, answer in cases.items():
                response = client.post("/api/matches/test/ask", json={"question": question})
                assert response.status_code == 200
                assert response.json() == {"answer": answer}
            assert client.post("/api/matches/missing/ask", json={"question": "Score?"}).status_code == 404
            assert client.post("/api/matches/test/ask", json={"question": " "}).status_code == 422
    finally:
        app.dependency_overrides.pop(get_db, None)



def test_ask_delivery_edge_cases(intelligence_db, monkeypatch):
    from fastapi.testclient import TestClient
    from app import ai_service
    from app.database import get_db
    from app.main import app

    def unexpected_provider(*args, **kwargs):
        pytest.fail("A known factual question should not call Gemini")

    monkeypatch.setattr(ai_service, "question_topic", unexpected_provider)
    monkeypatch.setattr(ai_service, "select_wording", unexpected_provider)

    with intelligence_db.begin() as db:
        db.add_all([Match(id="edge", team_a="A", team_b="B"),
                    Match(id="empty", team_a="C", team_b="D")])

    def add_delivery(seq, innings, legal_balls, innings_runs, *, bat=0, extras=0,
                     extra_type=None, over=0, ball=1):
        with intelligence_db.begin() as db:
            db.add(Ball(match_id="edge", seq=seq, innings=innings, over_number=over,
                        ball_number=ball, runs_off_bat=bat, extras=extras, extra_type=extra_type,
                        total_runs=bat + extras, is_legal=extra_type not in ("wide", "no_ball"),
                        is_wicket=False, wicket_type=None, innings_runs=innings_runs,
                        innings_wickets=0, legal_balls=legal_balls))

    def override():
        with intelligence_db() as db:
            yield db

    app.dependency_overrides[get_db] = override
    try:
        with TestClient(app) as client:
            def ask(question, match="edge"):
                response = client.post(f"/api/matches/{match}/ask", json={"question": question})
                assert response.status_code == 200
                return response.json()["answer"]

            assert ask("What is the current score?", "empty") == "No deliveries have been recorded for this match yet."
            add_delivery(1, 1, 0, 1, extras=1, extra_type="wide")
            assert ask("What is the current score?") == "Innings 1 is 1/0 after 0.0 overs."
            assert ask("What is the current over?") == "Innings 1 has completed 0 overs."
            assert ask("What is the current run rate?") == "Run rate is unavailable until a legal delivery is recorded."
            assert ask("What happened on the last ball?") == "The last delivery recorded 1 run, including 1 wide."

            add_delivery(2, 1, 0, 6, bat=4, extras=1, extra_type="no_ball")
            assert ask("What is the current score?") == "Innings 1 is 6/0 after 0.0 overs."
            assert ask("What is the current run rate?") == "Run rate is unavailable until a legal delivery is recorded."
            assert ask("What happened on the last ball?") == "The last delivery recorded 5 runs, including 1 no-ball."

            add_delivery(3, 1, 1, 7, bat=1)
            assert ask("What is the current over?") == "Innings 1 is 1 legal delivery into over 1."
            assert ask("What is the current run rate?") == "The current run rate is 42.00."
            for legal in range(2, 7):
                add_delivery(legal + 2, 1, legal, 7, ball=legal)
            assert ask("What is the current over?") == "Innings 1 has completed 1 over."
            assert ask("What is the current score?") == "Innings 1 is 7/0 after 1.0 overs."

            add_delivery(9, 2, 1, 4, bat=4)
            assert ask("What is the current score?") == "Innings 2 is 4/0 after 0.1 overs."
            assert ask("What is the current over?") == "Innings 2 is 1 legal delivery into over 1."
            assert ask("What is the current run rate?") == "The current run rate is 24.00."
    finally:
        app.dependency_overrides.pop(get_db, None)
