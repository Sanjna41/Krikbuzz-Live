import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.ball_models import Ball
from app.database import Base, get_db
from app.main import app
from app.models import Match
from app import simulation


@pytest.fixture
def store(monkeypatch):
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to a disposable PostgreSQL database")
    root = create_engine(url)
    schema = "test_step3_" + uuid4().hex
    with root.begin() as conn:
        conn.execute(CreateSchema(schema))
    engine = root.execution_options(schema_translate_map={None: schema})
    try:
        Base.metadata.create_all(engine)
        sessions = sessionmaker(bind=engine, expire_on_commit=False)
        with sessions.begin() as db:
            db.add(Match(id="demo", team_a="A", team_b="B", status="scheduled",
                         is_demo=True, simulation_enabled=True))
        monkeypatch.setattr(simulation, "engine", engine)
        monkeypatch.setattr(simulation, "create_direct_engine", lambda: engine)
        yield sessions, engine
    finally:
        with root.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        root.dispose()


def test_delivery_score_and_replay(store):
    sessions, _ = store
    with sessions.begin() as db:
        simulation.append_delivery(db, "demo", simulation.Delivery(extras=1, extra_type="wide"))
        simulation.append_delivery(db, "demo", simulation.Delivery(runs_off_bat=4, extras=1, extra_type="no_ball"))
        simulation.append_delivery(db, "demo", simulation.Delivery(wicket_type="caught"))
        simulation.append_delivery(db, "demo", simulation.Delivery(extras=2, extra_type="bye"))
    with sessions() as db:
        balls = db.scalars(select(Ball).order_by(Ball.seq)).all()
        assert [b.seq for b in balls] == [1, 2, 3, 4]
        assert [b.ball_number for b in balls] == [1, 1, 1, 2]
        assert [b.legal_balls for b in balls] == [0, 0, 1, 2]
        assert balls[-1].innings_runs == 8
        assert balls[-1].innings_wickets == 1
        assert balls[-1].overs == "0.2"
        assert balls[-1].run_rate == 24

    def override_db():
        with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    try:
        with TestClient(app) as client:
            response = client.get("/api/matches/demo/balls?since=2")
            assert response.status_code == 200
            assert [b["seq"] for b in response.json()["balls"]] == [3, 4]
            assert client.get("/api/matches/missing/balls").status_code == 404
            assert client.get("/api/matches/demo/balls?since=-1").status_code == 422
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_over_and_innings_rollover(store):
    sessions, _ = store
    with sessions.begin() as db:
        for _ in range(120):
            simulation.append_delivery(db, "demo", simulation.Delivery(runs_off_bat=1))
        last = simulation.append_delivery(db, "demo", simulation.Delivery(runs_off_bat=2))
        assert (last.seq, last.innings, last.over_number, last.ball_number) == (121, 2, 0, 1)
        assert (last.innings_runs, last.legal_balls) == (2, 1)


def test_wicket_ends_innings(store):
    sessions, _ = store
    with sessions.begin() as db:
        for _ in range(10):
            simulation.append_delivery(db, "demo", simulation.Delivery(wicket_type="bowled"))
        last = simulation.append_delivery(db, "demo", simulation.Delivery())
        assert (last.innings, last.innings_wickets, last.legal_balls) == (2, 0, 1)


def test_stop_start_and_exclusive_worker_lock(store):
    sessions, engine = store
    with sessions.begin() as db:
        simulation.set_simulation(db, "demo", False)
    with sessions.begin() as db:
        assert simulation.append_delivery(db, "demo", simulation.Delivery()) is None
        simulation.set_simulation(db, "demo", True)
    with engine.connect() as first, engine.connect() as second:
        assert simulation.acquire_worker_lock(first)
        try:
            assert not simulation.acquire_worker_lock(second)
        finally:
            simulation.release_worker_lock(first)
        assert simulation.acquire_worker_lock(second)
        simulation.release_worker_lock(second)


def test_worker_generates_without_clients(store, monkeypatch):
    sessions, _ = store
    monkeypatch.setattr(simulation, "BALL_INTERVAL_SECONDS", 0.05)
    stop = threading.Event()
    worker = threading.Thread(target=simulation.run_worker, args=(stop,))
    worker.start()
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with sessions() as db:
                count = db.scalar(select(func.count()).select_from(Ball))
            if count >= 2:
                break
            time.sleep(0.05)
        assert count >= 2
        with sessions.begin() as db:
            simulation.set_simulation(db, "demo", False)
        with sessions() as db:
            stopped_count = db.scalar(select(func.count()).select_from(Ball))
        time.sleep(0.2)
        with sessions() as db:
            assert db.scalar(select(func.count()).select_from(Ball)) == stopped_count
    finally:
        stop.set()
        worker.join(timeout=10)
    assert not worker.is_alive()


def test_concurrent_deliveries_are_sequenced(store):
    sessions, _ = store

    def write_delivery(_):
        with sessions.begin() as db:
            return simulation.append_delivery(db, "demo", simulation.Delivery(runs_off_bat=1)).seq

    with ThreadPoolExecutor(max_workers=4) as pool:
        sequences = list(pool.map(write_delivery, range(12)))
    assert sorted(sequences) == list(range(1, 13))
    with sessions() as db:
        last = db.scalar(select(Ball).order_by(Ball.seq.desc()).limit(1))
        assert (last.innings_runs, last.legal_balls, last.overs) == (12, 12, "2.0")
