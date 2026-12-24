"""Public API and message-format checks using a disposable PostgreSQL schema."""
import os
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app import ai_service, realtime
from app.database import Base, get_db
from app.main import app
from app.models import Match
from app.simulation import Delivery, append_delivery


@pytest.fixture
def public_client(monkeypatch):
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to a disposable PostgreSQL database")
    root = create_engine(url)
    schema = "test_public_" + uuid4().hex
    with root.begin() as conn:
        conn.execute(CreateSchema(schema))
    engine = root.execution_options(schema_translate_map={None: schema})
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    try:
        Base.metadata.create_all(engine)
        with sessions.begin() as db:
            db.add(Match(id="demo", team_a="A", team_b="B", status="scheduled",
                         is_demo=True, simulation_enabled=True))
            for runs in (1, 4, 2):
                append_delivery(db, "demo", Delivery(runs_off_bat=runs))

        def override_db():
            with sessions() as db:
                yield db

        app.dependency_overrides[get_db] = override_db
        monkeypatch.setattr(realtime, "SessionLocal", sessions)
        with TestClient(app) as client:
            yield client
    finally:
        app.dependency_overrides.pop(get_db, None)
        with root.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        root.dispose()


def test_public_score_contracts(public_client):
    client = public_client
    assert client.get("/api/health").json() == {"status": "ok"}
    assert client.get("/api/matches").json()[0]["id"] == "demo"
    response = client.get("/api/matches/demo/balls?since=1")
    assert response.status_code == 200
    assert set(response.json()) == {"balls"}
    assert [b["seq"] for b in response.json()["balls"]] == [2, 3]
    assert client.get("/api/matches/demo/balls?since=3").json() == {"balls": []}
    assert client.get("/api/matches/demo/leaderboard").json() == []
    assert client.get("/api/matches/demo/prediction-options").json()["buckets"] == ["0-5", "6-10", "11+"]
    with client.websocket_connect("/ws?matchId=demo&since=1") as ws:
        ws.send_json({"type": "auth"})
        assert ws.receive_json() == {"type": "ready"}
        assert [(e["type"], e["seq"]) for e in (ws.receive_json(), ws.receive_json())] == [
            ("ball", 2), ("ball", 3)]


def test_ask_uses_stored_facts(public_client, monkeypatch):
    monkeypatch.setattr(ai_service, "question_topic", lambda question: "score")
    response = public_client.post("/api/matches/demo/ask", json={"question": "What is the score?"})
    assert response.json() == {"answer": "Innings 1 is 7/0 after 0.3 overs."}
    monkeypatch.setattr(ai_service, "question_topic", lambda question: "unsupported")
    response = public_client.post("/api/matches/demo/ask", json={"question": "Who is the top scorer?"})
    assert response.json() == {"answer": "That statistic is not available from the stored delivery data."}
