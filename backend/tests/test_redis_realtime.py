"""Cross-process Redis/PostgreSQL tests. Requires disposable services."""
import json
import asyncio
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from uuid import uuid4

import httpx
import pytest
from redis import Redis
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema
from websockets.sync.client import connect

from app.database import Base
from app.community_models import ChatMessage
from app.event_outbox_models import enqueue
from app.models import Match
from app.simulation import Delivery, append_delivery


def test_subscription_reconnects_after_connection_loss():
    from app.realtime_bus import RealtimeBus

    async def scenario():
        received = asyncio.Event()
        wakes = []

        class Subscription:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def subscribe(self, channel):
                pass

            async def get_message(self, **kwargs):
                if self.number == 1:
                    raise ConnectionError("disconnected")
                if self.number == 2:
                    self.number = 3
                    return {"type": "message", "data": '{"match_id":"demo"}'}
                await asyncio.Event().wait()

        class Client:
            count = 0

            def pubsub(self):
                self.count += 1
                sub = Subscription()
                sub.number = self.count
                return sub

        def wake(match_id):
            wakes.append(match_id)
            if match_id == "demo":
                received.set()

        bus = RealtimeBus(wake)
        bus.client = Client()
        task = asyncio.create_task(bus.listen())
        try:
            await asyncio.wait_for(received.wait(), timeout=5)
            assert bus.client.count >= 2 and "demo" in wakes
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        assert task.cancelled()

    asyncio.run(scenario())


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_two_instances_replay_chat_and_redis_notifications():
    url, redis_url = os.getenv("TEST_DATABASE_URL"), os.getenv("TEST_REDIS_URL")
    if not url or not redis_url:
        pytest.skip("Set TEST_DATABASE_URL and TEST_REDIS_URL to disposable services")
    root = create_engine(url)
    schema, channel = "test_redis_" + uuid4().hex, "krikbuzz:test:" + uuid4().hex
    with root.begin() as conn:
        conn.execute(CreateSchema(schema))
    engine = root.execution_options(schema_translate_map={None: schema})
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    processes = []
    redis = Redis.from_url(redis_url, decode_responses=True, socket_timeout=3)
    try:
        Base.metadata.create_all(engine)
        # Chat's user FK is real, and messages are committed under the match lock.
        from app.models import User
        with sessions.begin() as db:
            db.add(Match(id="demo", team_a="A", team_b="B", status="live",
                         is_demo=True, simulation_enabled=True))
            user = User(name="Fan", email="fan@example.com", password_hash="fixture", role="fan")
            db.add(user)
            db.flush()
            user_id = user.id
            append_delivery(db, "demo", Delivery(runs_off_bat=1))
        backend = Path(__file__).resolve().parents[1]
        ports = [free_port(), free_port(), free_port()]
        unavailable_port = free_port()
        for index, port in enumerate(ports):
            env = dict(os.environ, DATABASE_URL=url, PGOPTIONS=f"-csearch_path={schema}",
                       REDIS_URL=redis_url if index < 2 else f"redis://127.0.0.1:{unavailable_port}/0",
                       REDIS_CHANNEL=channel)
            processes.append(subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
                 "--port", str(port), "--log-level", "error"], cwd=backend, env=env,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            ))
        for port, proc in zip(ports, processes):
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                assert proc.poll() is None, "API instance exited"
                try:
                    if httpx.get(f"http://127.0.0.1:{port}/api/health", timeout=1).status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                time.sleep(0.1)
            else:
                pytest.fail("API instance did not start")
        with redis.pubsub() as sub:
            sub.subscribe(channel)
            # Wait for the subscription acknowledgement before writing.
            assert sub.get_message(timeout=5)["type"] == "subscribe"
            urls = [f"ws://127.0.0.1:{p}/ws?matchId=demo&since=0" for p in ports]
            with connect(urls[0], subprotocols=["krikbuzz.chat.v1"]) as a, \
                 connect(urls[1], subprotocols=["krikbuzz.chat.v1"]) as b, connect(urls[0]) as legacy, \
                 connect(f"ws://127.0.0.1:{ports[2]}/ws?matchId=demo&since=0",
                         subprotocols=["krikbuzz.chat.v1"]) as offline:
                for ws in (a, b, legacy, offline):
                    ws.send(json.dumps({"type": "auth"}))
                    assert json.loads(ws.recv(timeout=10)) == {"type": "ready"}
                    assert json.loads(ws.recv(timeout=10))["seq"] == 1
                with sessions.begin() as db:
                    from sqlalchemy import select
                    db.scalar(select(Match).where(Match.id == "demo").with_for_update())
                    message = ChatMessage(match_id="demo", user_id=user_id, text="Great shot!")
                    db.add(message)
                    db.flush()
                    chat_id = message.id
                    enqueue(db, "chat", "demo", chat_id)
                    append_delivery(db, "demo", Delivery(runs_off_bat=4))
                # The third instance has no reachable Redis and must recover from PostgreSQL.
                for ws in (a, b, offline):
                    events = [json.loads(ws.recv(timeout=10)) for _ in range(2)]
                    assert {e["type"] for e in events} == {"ball", "chat"}
                    assert next(e for e in events if e["type"] == "ball")["seq"] == 2
                    assert next(e for e in events if e["type"] == "chat")["message"]["id"] == chat_id
                assert json.loads(legacy.recv(timeout=10))["seq"] == 2
                # Duplicate and out-of-order Redis hints cannot duplicate database events.
                redis.publish(channel, json.dumps({"kind": "ball", "match_id": "demo", "source_id": 2}))
                with sessions.begin() as db:
                    append_delivery(db, "demo", Delivery(runs_off_bat=1))
                for ws in (a, b, legacy, offline):
                    assert json.loads(ws.recv(timeout=10))["seq"] == 3
            seen = set()
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and not {("ball", 2), ("chat", chat_id)} <= seen:
                msg = sub.get_message(timeout=1)
                if msg and msg["type"] == "message":
                    data = json.loads(msg["data"])
                    seen.add((data["kind"], data["source_id"]))
            assert {("ball", 2), ("chat", chat_id)} <= seen
            with connect(f"ws://127.0.0.1:{ports[1]}/ws?matchId=demo&since=1") as ws:
                ws.send(json.dumps({"type": "auth"}))
                assert json.loads(ws.recv(timeout=10)) == {"type": "ready"}
                assert [json.loads(ws.recv(timeout=10))["seq"] for _ in range(2)] == [2, 3]
            base = f"http://127.0.0.1:{ports[1]}/api/matches/demo/chat"
            assert [m["id"] for m in httpx.get(base).json()] == [chat_id]
            assert httpx.get(base, params={"after_id": chat_id}).json() == []
    finally:
        redis.close()
        for proc in processes:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)
        with root.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        root.dispose()
