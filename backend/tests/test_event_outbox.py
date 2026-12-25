"""PostgreSQL transaction and lease checks on an isolated schema."""
import os
import json
from pathlib import Path
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, inspect, select, update
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app import outbox_relay
from app.database import Base
from app.event_outbox_models import RealtimeOutbox
from app.models import Match
from app.simulation import Delivery, append_delivery


@pytest.fixture
def sessions(monkeypatch):
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to a disposable PostgreSQL database")
    root = create_engine(url)
    schema = "test_outbox_" + uuid4().hex
    with root.begin() as conn:
        conn.execute(CreateSchema(schema))
    engine = root.execution_options(schema_translate_map={None: schema})
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    try:
        Base.metadata.create_all(engine)
        monkeypatch.setattr(outbox_relay, "SessionLocal", factory)
        with factory.begin() as db:
            db.add(Match(id="demo", team_a="A", team_b="B", status="live",
                         is_demo=True, simulation_enabled=True))
        yield factory
    finally:
        with root.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        root.dispose()


def test_source_and_outbox_commit_and_rollback(sessions):
    with pytest.raises(ValueError):
        with sessions.begin() as db:
            append_delivery(db, "demo", Delivery(runs_off_bat=4))
            raise ValueError("rollback")
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(RealtimeOutbox)) == 0
    with sessions.begin() as db:
        ball = append_delivery(db, "demo", Delivery(runs_off_bat=4))
        assert ball.seq == 1
    with sessions() as db:
        row = db.scalar(select(RealtimeOutbox))
        assert (row.kind, row.match_id, row.source_id) == ("ball", "demo", 1)


def test_claims_are_exclusive_and_expired_publisher_cannot_ack(sessions):
    with sessions.begin() as db:
        append_delivery(db, "demo", Delivery())
    with ThreadPoolExecutor(max_workers=4) as pool:
        claims = list(pool.map(lambda _: outbox_relay.claim(), range(4)))
    assert len([c for c in claims if c]) == 1
    row_id, token, kind, match_id, source_id, attempts = next(c for c in claims if c)
    # Simulate publication followed by a crash / expired lease before acknowledgement.
    with sessions.begin() as db:
        db.execute(update(RealtimeOutbox).where(RealtimeOutbox.id == row_id)
                   .values(lease_until=func.clock_timestamp() - timedelta(seconds=1)))
    assert not outbox_relay.finish(row_id, token, attempts, True)
    replacement = outbox_relay.claim()
    assert replacement[0] == row_id
    assert replacement[1] != token
    assert replacement[2:5] == (kind, match_id, source_id)
    assert not outbox_relay.finish(row_id, token, attempts, True)
    assert outbox_relay.finish(row_id, replacement[1], replacement[5], True)
    assert outbox_relay.claim() is None


def test_failed_publication_is_retried_without_new_source(sessions):
    with sessions.begin() as db:
        append_delivery(db, "demo", Delivery())
    item = outbox_relay.claim()
    assert outbox_relay.finish(item[0], item[1], item[5], False)
    assert outbox_relay.claim() is None
    with sessions.begin() as db:
        db.execute(update(RealtimeOutbox).values(next_attempt_at=func.clock_timestamp() - timedelta(seconds=1)))
    retry = outbox_relay.claim()
    assert retry[0] == item[0] and retry[4] == item[4] and retry[5] == 2


def test_chat_writers_and_history_cursor(sessions, monkeypatch):
    from app import ai_service
    from app.community_routes import ChatRequest, list_chat, send_chat
    from app.models import User

    monkeypatch.setattr(ai_service, "moderate", lambda text: True)
    with sessions.begin() as db:
        user = User(name="Fan", email="fan@example.com", password_hash="fixture", role="fan")
        db.add(user)
        db.flush()
        user_id = user.id

    def post(n):
        with sessions() as db:
            return send_chat("demo", ChatRequest(text=f"Message {n}"), db.get(User, user_id), db).id

    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = sorted(pool.map(post, range(4)))
    with sessions() as db:
        events = db.scalars(select(RealtimeOutbox).where(RealtimeOutbox.kind == "chat")).all()
        assert sorted(e.source_id for e in events) == ids
        assert [m.id for m in list_chat("demo", db, after_id=ids[1])] == ids[2:]
        assert [m.id for m in list_chat("demo", db, after_id=None)] == ids


def test_outbox_migration_round_trip():
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to a disposable PostgreSQL database")
    root = create_engine(url)
    schema = "test_outbox_migration_" + uuid4().hex
    with root.begin() as conn:
        conn.execute(CreateSchema(schema))
    backend = Path(__file__).resolve().parents[1]
    env = dict(os.environ, DATABASE_URL=url, PGOPTIONS=f"-csearch_path={schema}")

    def migrate(action, revision):
        result = subprocess.run([sys.executable, "-m", "alembic", action, revision],
                                cwd=backend, env=env, capture_output=True, timeout=60)
        assert result.returncode == 0, f"Migration {action} {revision} failed"

    try:
        migrate("upgrade", "005_commentary")
        before = set(inspect(root).get_table_names(schema=schema))
        migrate("upgrade", "006_realtime_outbox")
        assert set(inspect(root).get_table_names(schema=schema)) == before | {"realtime_outbox"}
        migrate("downgrade", "005_commentary")
        assert set(inspect(root).get_table_names(schema=schema)) == before
        migrate("upgrade", "006_realtime_outbox")
        assert set(inspect(root).get_table_names(schema=schema)) == before | {"realtime_outbox"}
    finally:
        with root.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        root.dispose()


def test_publish_then_expired_lease_can_repeat_same_hint(sessions):
    from redis import Redis

    url = os.getenv("TEST_REDIS_URL")
    if not url:
        pytest.skip("Set TEST_REDIS_URL to a disposable Redis service")
    redis = Redis.from_url(url, decode_responses=True, socket_timeout=3)
    channel = "krikbuzz:test:" + uuid4().hex
    try:
        with sessions.begin() as db:
            append_delivery(db, "demo", Delivery())
        with redis.pubsub() as sub:
            sub.subscribe(channel)
            assert sub.get_message(timeout=5)["type"] == "subscribe"
            item = outbox_relay.claim()
            hint = json.dumps({"kind": item[2], "match_id": item[3], "source_id": item[4]})
            redis.publish(channel, hint)
            with sessions.begin() as db:
                db.execute(update(RealtimeOutbox).where(RealtimeOutbox.id == item[0])
                           .values(lease_until=func.clock_timestamp() - timedelta(seconds=1)))
            assert not outbox_relay.finish(item[0], item[1], item[5], True)
            replacement = outbox_relay.claim()
            assert replacement[0] == item[0] and replacement[2:5] == item[2:5]
            redis.publish(channel, hint)
            assert outbox_relay.finish(replacement[0], replacement[1], replacement[5], True)
            assert [sub.get_message(timeout=5)["data"] for _ in range(2)] == [hint, hint]
    finally:
        redis.close()
