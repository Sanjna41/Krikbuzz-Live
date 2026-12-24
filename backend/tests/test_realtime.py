"""WebSocket integration tests using a disposable PostgreSQL schema."""
import os
import threading
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app import realtime
from app.database import Base
from app.main import app
from app.auth import create_access_token
from app.models import Match, User
from app.simulation import Delivery, append_delivery

@pytest.fixture
def store(monkeypatch):
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to a disposable PostgreSQL database")
    root = create_engine(url)
    schema = "test_live_" + uuid4().hex
    with root.begin() as conn:
        conn.execute(CreateSchema(schema))
    engine = root.execution_options(schema_translate_map={None: schema})
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    try:
        Base.metadata.create_all(engine)
        with sessions.begin() as db:
            db.add(Match(id="demo", team_a="A", team_b="B", status="scheduled",
                        is_demo=True, simulation_enabled=True))
            db.add_all([User(name="Test Fan", email="fan@example.com", password_hash="fixture", role="fan"),
                        User(name="Test Admin", email="admin@example.com", password_hash="fixture", role="admin")])
        monkeypatch.setattr(realtime, "SessionLocal", sessions)
        yield sessions
    finally:
        with root.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        root.dispose()

def ready(ws, token=None):
    ws.send_json({"type": "auth", "token": token} if token is not None else {"type": "auth"})
    assert ws.receive_json() == {"type": "ready"}


def token_for(store, role):
    with store() as db:
        user = db.query(User).filter_by(role=role).one()
        return create_access_token(user.id)


def add_balls(sessions, count):
    with sessions.begin() as db:
        for _ in range(count):
            append_delivery(db, "demo", Delivery(runs_off_bat=1))


def test_replay_buffers_new_balls_and_recovers_from_queue_overflow(store, monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    observed = threading.Event()

    class GatedStore(realtime.BallStore):
        def fetch(self, match_id, after, through=None):
            if through is not None and not entered.is_set():
                entered.set()
                if not release.wait(timeout=10):
                    raise RuntimeError("Replay gate timed out")
            events = super().fetch(match_id, after, through)
            if through is None and any(event["seq"] >= 6 for event in events):
                observed.set()
            return events

    monkeypatch.setattr(realtime.manager, "store", GatedStore())
    monkeypatch.setattr(realtime, "QUEUE_SIZE", 2)
    add_balls(store, 3)
    try:
        with TestClient(app) as client:
            with client.websocket_connect("/ws?matchId=demo&since=0") as ws:
                ready(ws)
                assert entered.wait(timeout=10)
                add_balls(store, 3)
                assert observed.wait(timeout=10)
                release.set()
                events = [ws.receive_json() for _ in range(6)]
                assert [event["seq"] for event in events] == list(range(1, 7))
                assert all(event["type"] == "ball" and event["match_id"] == "demo" for event in events)
                assert {"innings", "over_number", "ball_number", "runs_off_bat", "extras",
                        "extra_type", "total_runs", "is_legal", "is_wicket", "wicket_type",
                        "innings_runs", "innings_wickets", "legal_balls", "timestamp",
                        "overs", "run_rate"} <= events[0].keys()
                add_balls(store, 1)
                assert ws.receive_json()["seq"] == 7
            with client.websocket_connect("/ws?matchId=demo&since=2") as ws:
                ready(ws)
                assert [ws.receive_json()["seq"] for _ in range(5)] == [3, 4, 5, 6, 7]
    finally:
        release.set()


def test_invalid_match_and_future_sequence(store):
    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect) as exc:
            with client.websocket_connect(
                "/ws?matchId=missing&since=0"
            ) as ws:
                ws.receive_json()
        assert exc.value.code == 1008

        with pytest.raises(WebSocketDisconnect) as exc:
            with client.websocket_connect(
                "/ws?matchId=demo&since=1"
            ) as ws:
                ready(ws)
                ws.receive_json()
        assert exc.value.code == 1008

        with pytest.raises(WebSocketDisconnect) as exc:
            with client.websocket_connect(
                "/ws?matchId=demo&since=-1"
            ) as ws:
                ws.receive_json()
        assert exc.value.code == 1008


def test_public_client_receives_replay_without_authentication(store):
    add_balls(store, 2)
    with TestClient(app) as client:
        with client.websocket_connect("/ws?matchId=demo&since=0") as ws:
            ready(ws)
            assert [ws.receive_json()["seq"] for _ in range(2)] == [1, 2]


def test_fan_and_admin_authenticate_and_reconnect(store):
    add_balls(store, 3)
    with TestClient(app) as client:
        for role in ("fan", "admin"):
            with client.websocket_connect("/ws?matchId=demo&since=1") as ws:
                ready(ws, token_for(store, role))
                assert [ws.receive_json()["seq"] for _ in range(2)] == [2, 3]


def test_invalid_credentials_are_rejected_before_replay(store):
    from datetime import datetime, timedelta, timezone
    import jwt
    from app.config import get_settings

    settings = get_settings()
    expired = jwt.encode({"sub": "1", "exp": datetime.now(timezone.utc) - timedelta(minutes=1)},
                         settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    unknown = create_access_token(2147483647)
    add_balls(store, 1)
    messages = ["not-json", {"type": "wrong"}, [], {"type": "auth", "token": None},
                {"type": "auth", "token": ""}, {"type": "auth", "token": "invalid"},
                {"type": "auth", "token": expired}, {"type": "auth", "token": unknown},
                {"type": "auth", "user_id": 1}]
    with TestClient(app) as client:
        for message in messages:
            with pytest.raises(WebSocketDisconnect) as exc:
                with client.websocket_connect("/ws?matchId=demo&since=0") as ws:
                    if isinstance(message, str):
                        ws.send_text(message)
                    else:
                        ws.send_json(message)
                    ws.receive_json()
            assert exc.value.code == 1008


def test_handshake_timeout_rejects_without_streaming(store, monkeypatch):
    monkeypatch.setattr(realtime, "AUTH_TIMEOUT_SECONDS", 0.1)
    add_balls(store, 1)
    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect) as exc:
            with client.websocket_connect("/ws?matchId=demo&since=0") as ws:
                ws.receive_json()
        assert exc.value.code == 1008


def test_disconnect_does_not_interrupt_other_subscribers(store):
    with TestClient(app) as client:
        with client.websocket_connect("/ws?matchId=demo&since=0") as survivor:
            ready(survivor)
            with client.websocket_connect("/ws?matchId=demo&since=0") as other:
                ready(other)
                add_balls(store, 1)
                assert survivor.receive_json()["seq"] == 1
                assert other.receive_json()["seq"] == 1
            add_balls(store, 1)
            assert survivor.receive_json()["seq"] == 2
    assert "demo" not in realtime.manager.hubs


def test_fifty_clients_receive_ordered_live_updates(store):
    import asyncio
    from contextlib import AsyncExitStack
    import json
    import socket
    import time
    import uvicorn
    from websockets import connect

    add_balls(store, 1)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    port = listener.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="off"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert server.started

        async def exercise():
            async with AsyncExitStack() as stack:
                sockets = [await stack.enter_async_context(
                    connect(f"ws://127.0.0.1:{port}/ws?matchId=demo&since=1")
                ) for _ in range(50)]

                await asyncio.gather(*(ws.send(json.dumps({"type": "auth"})) for ws in sockets))
                ready_messages = await asyncio.gather(*(
                    asyncio.wait_for(ws.recv(), timeout=10)
                    for ws in sockets
                ))

                assert all(
                    json.loads(message) == {"type": "ready"}
                    for message in ready_messages
                )

                await asyncio.to_thread(add_balls, store, 2)
                for seq in (2, 3):
                    messages = await asyncio.gather(*(
                        asyncio.wait_for(ws.recv(), timeout=10)
                        for ws in sockets
                    ))

                    assert [
                        json.loads(message)["seq"]
                        for message in messages
                    ] == [seq] * 50

        asyncio.run(exercise())
    finally:
        server.should_exit = True
        thread.join(timeout=15)
        listener.close()
        assert not thread.is_alive()
