"""End-to-end worker checks using a disposable PostgreSQL schema."""
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.ball_models import Ball
from app.database import Base
from app.models import Match
from app.simulation import BALL_INTERVAL_SECONDS, set_simulation


def test_real_worker_interval_pause_and_restart():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to a disposable PostgreSQL database")
    root = create_engine(url)
    schema = "test_worker_" + uuid4().hex
    with root.begin() as conn:
        conn.execute(CreateSchema(schema))
    engine = root.execution_options(schema_translate_map={None: schema})
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    workers = []
    env = dict(os.environ, DATABASE_URL=url, SIMULATOR_DATABASE_URL=url,
               PGOPTIONS=f"-csearch_path={schema}")
    backend = Path(__file__).resolve().parents[1]

    def start():
        proc = subprocess.Popen(
            [sys.executable, "-m", "app.simulation"], cwd=backend, env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        workers.append(proc)
        return proc

    def stop(proc):
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)

    def read_balls():
        with sessions() as db:
            return db.scalars(select(Ball).where(Ball.match_id == "demo").order_by(Ball.seq)).all()

    def await_count(count, proc, timeout=15):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            assert proc.poll() is None, "Worker exited before generating deliveries"
            balls = read_balls()
            if len(balls) >= count:
                return balls
            time.sleep(0.1)
        pytest.fail(f"Worker did not persist {count} deliveries in time")

    try:
        Base.metadata.create_all(engine)
        with sessions.begin() as db:
            db.add(Match(id="demo", team_a="A", team_b="B", status="scheduled",
                         is_demo=True, simulation_enabled=True))
        assert 0 < BALL_INTERVAL_SECONDS <= 3
        first = start()
        balls = await_count(3, first)
        assert [b.seq for b in balls] == list(range(1, len(balls) + 1))
        gaps = [(b.timestamp - a.timestamp).total_seconds() for a, b in zip(balls, balls[1:])]
        assert all(0 < gap <= 3 for gap in gaps), gaps

        duplicate = start()
        assert duplicate.wait(timeout=15) == 0
        assert first.poll() is None

        with sessions.begin() as db:
            set_simulation(db, "demo", False)
        paused = read_balls()
        time.sleep(BALL_INTERVAL_SECONDS + 0.3)
        assert len(read_balls()) == len(paused)
        stop(first)

        with sessions.begin() as db:
            set_simulation(db, "demo", True)
        resumed = start()
        after = await_count(len(paused) + 1, resumed)
        assert after[len(paused)].seq == paused[-1].seq + 1
        assert after[len(paused)].innings == paused[-1].innings or (
            after[len(paused)].innings == paused[-1].innings + 1
            and (paused[-1].legal_balls == 120 or paused[-1].innings_wickets == 10)
        )
    finally:
        for proc in workers:
            stop(proc)
        with root.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        root.dispose()
