"""Worker supervision tests. PostgreSQL tests require a disposable database."""
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app import database, worker_supervisor as supervisor


def settings(sim=False, commentary=False):
    return SimpleNamespace(run_simulator_in_api=sim, run_commentary_in_api=commentary,
                           worker_retry_seconds=0.5, worker_shutdown_seconds=5)


def wait_until(predicate, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    pytest.fail("Condition did not become true")


def test_disabled_supervisor_does_not_start_threads():
    worker = supervisor.WorkerSupervisor(settings())
    worker.start()
    assert worker.thread is None
    worker.stop()


def test_preflight_logs_stage_and_sanitizes_exception(caplog):
    caplog.set_level("INFO")
    secret_detail = "do-not-log-this-diagnostic"
    with pytest.raises(RuntimeError):
        supervisor.WorkerSupervisor._preflight(
            "database_identity_validation",
            lambda: (_ for _ in ()).throw(RuntimeError(secret_detail)),
        )
    assert "stage=database_identity_validation" in caplog.text
    assert "exception=RuntimeError category=worker_error" in caplog.text
    assert secret_detail not in caplog.text


def test_supervisor_start_is_logged_without_blocking(caplog, monkeypatch):
    caplog.set_level("INFO")
    worker = supervisor.WorkerSupervisor(settings(commentary=True))
    def finish():
        worker.stop_event.set()
    monkeypatch.setattr(worker, "_run", finish)
    worker.start()
    worker.thread.join(timeout=2)
    assert "Worker supervisor started" in caplog.text


@pytest.mark.parametrize("url", [None, "postgresql+psycopg://host-pooler/db",
                                "postgresql+psycopg://pgbouncer/db"])
def test_direct_connection_is_required(monkeypatch, url):
    monkeypatch.setattr(database, "get_settings",
                        lambda: SimpleNamespace(simulator_database_url=SecretStr(url) if url else None))
    with pytest.raises(RuntimeError, match="direct PostgreSQL"):
        database.create_direct_engine()


@pytest.fixture
def disposable(monkeypatch):
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to a disposable PostgreSQL database")
    root = create_engine(url)
    schema = "test_supervisor_" + uuid4().hex
    with root.begin() as conn:
        conn.execute(CreateSchema(schema))
    engine = root.execution_options(schema_translate_map={None: schema})
    monkeypatch.setattr(supervisor, "engine", engine)
    monkeypatch.setattr(supervisor, "create_direct_engine", lambda: engine)
    monkeypatch.setattr(supervisor, "check_schema", lambda: None)
    monkeypatch.setattr(supervisor, "CHECK_SECONDS", 0.05)
    try:
        yield engine
    finally:
        with root.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        root.dispose()


def test_leadership_transfer_and_shutdown(disposable, monkeypatch):
    lock = threading.Lock()
    active = 0
    maximum = 0

    def target(stop):
        nonlocal active, maximum
        with lock:
            active += 1
            maximum = max(maximum, active)
        try:
            stop.wait()
        finally:
            with lock:
                active -= 1

    monkeypatch.setattr(supervisor.simulation, "run_worker", target)
    first = supervisor.WorkerSupervisor(settings(sim=True))
    second = supervisor.WorkerSupervisor(settings(sim=True))
    first.start()
    try:
        wait_until(lambda: active == 1)
        second.start()
        wait_until(lambda: second.thread is not None and second.thread.is_alive())
        first.stop()
        wait_until(lambda: active == 1)
        assert maximum == 1
    finally:
        first.stop()
        second.stop()
    assert active == 0


def test_failed_worker_is_restarted(disposable, monkeypatch):
    calls = []
    running = threading.Event()

    def target(stop):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("test failure")
        running.set()
        stop.wait()

    monkeypatch.setattr(supervisor.commentary_worker, "run_isolated_worker", target)
    worker = supervisor.WorkerSupervisor(settings(commentary=True))
    worker.start()
    try:
        assert running.wait(10)
        assert len(calls) == 2
    finally:
        worker.stop()
    assert not worker.thread.is_alive()


def test_commentary_batch_stops_between_balls(monkeypatch):
    from app import commentary_worker

    stop = threading.Event()

    class Session:
        def scalars(self, statement):
            return [1, 2]

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    calls = []

    def process(sessions, ball_id):
        calls.append(ball_id)
        stop.set()
        return True

    monkeypatch.setattr(commentary_worker, "process_ball", process)
    monkeypatch.setattr(commentary_worker, "bound_transaction", lambda db: None)
    assert commentary_worker.run_batch(Session, stop=stop) == 1
    assert calls == [1]


def test_commentary_scan_logs_counts_and_safe_failure(caplog, monkeypatch):
    caplog.set_level("INFO")
    from app import commentary_worker

    class Session:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def scalars(self, statement):
            return [1, 2, 3]

    monkeypatch.setattr(commentary_worker, "bound_transaction", lambda db: None)
    def process(sessions, ball_id):
        if ball_id == 1:
            return True
        if ball_id == 2:
            return False
        raise RuntimeError("private driver detail")
    monkeypatch.setattr(commentary_worker, "process_ball", process)
    assert commentary_worker.run_batch(Session) == 1
    assert "Commentary scan started" in caplog.text
    assert "processed=1 skipped=1 failed=1" in caplog.text
    assert "exception=RuntimeError category=worker_error" in caplog.text
    assert "private driver detail" not in caplog.text


def test_commentary_attempt_fallback_and_persistence_logs_are_safe(caplog, monkeypatch):
    caplog.set_level("INFO")
    from app import commentary_worker
    from app.ball_models import Ball
    from app.match_intelligence import commentary_options

    ball = SimpleNamespace(seq=1, is_wicket=False, runs_off_bat=4, total_runs=4,
                           extras=0, extra_type=None)
    class Transaction:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def scalar(self, statement, params):
            return True
        def get(self, model, key):
            return ball if model is Ball else None
        def add(self, row):
            pass
    class Sessions:
        @staticmethod
        def begin():
            return Transaction()

    monkeypatch.setattr(commentary_worker, "bound_transaction", lambda db: None)
    monkeypatch.setattr(commentary_worker, "get_settings",
                        lambda: SimpleNamespace(gemini_commentary_every_n_balls=1))
    assert commentary_worker.process_ball(Sessions, 1,
                                          lambda delivery: commentary_options(delivery)[0])
    def provider_failure(delivery):
        raise RuntimeError("private provider response")
    assert commentary_worker.process_ball(Sessions, 1, provider_failure)
    assert "Commentary generation attempt" in caplog.text
    assert "Commentary generation accepted" in caplog.text
    assert "Commentary fallback exception=RuntimeError category=worker_error" in caplog.text
    assert "Commentary persistence succeeded source=ai" in caplog.text
    assert "Commentary persistence succeeded source=fallback" in caplog.text
    assert "private provider response" not in caplog.text


def test_commentary_uses_a_separate_pool(monkeypatch):
    from app import commentary_worker

    captured = []
    monkeypatch.setattr(commentary_worker, "get_settings", lambda: SimpleNamespace(
        database_url="postgresql+psycopg://localhost/test"))

    def run(stop, sessions):
        captured.append(sessions.kw["bind"])

    monkeypatch.setattr(commentary_worker, "run_worker", run)
    commentary_worker.run_isolated_worker(threading.Event())
    assert len(captured) == 1
    assert captured[0] is not database.engine
    assert captured[0].pool.size() == 1


def test_direct_endpoint_schema_mismatch_is_rejected(disposable):
    url = os.environ["TEST_DATABASE_URL"]
    direct = create_engine(url, connect_args={"options": "-csearch_path=pg_catalog"})
    try:
        with pytest.raises(RuntimeError, match="different database schema"):
            database.verify_same_database(direct, disposable)
    finally:
        direct.dispose()


class HeartbeatConnection:
    invalidated = False

    def __init__(self, fail=False):
        self.calls = 0
        self.blocked = threading.Event()
        self.release = threading.Event()
        self.fail = fail

    def scalar(self, statement, params=None):
        self.calls += 1
        if self.calls > 1:
            self.blocked.set()
            if self.fail:
                raise ConnectionError("disconnected")
            self.release.wait(10)
        return 123

    def commit(self):
        pass


def start_fake_leader(monkeypatch, conn):
    monkeypatch.setattr(supervisor, "bound_transaction", lambda conn: None)
    monkeypatch.setattr(supervisor, "CHECK_SECONDS", 0.01)
    worker = supervisor.WorkerSupervisor(SimpleNamespace(
        run_simulator_in_api=True, run_commentary_in_api=False,
        worker_retry_seconds=0.5, worker_shutdown_seconds=0.1))
    child_stopped = threading.Event()
    child_started = threading.Event()
    errors = []

    def child(stop):
        child_started.set()
        stop.wait(10)
        child_stopped.set()

    monkeypatch.setattr(supervisor.simulation, "run_worker", child)

    def lead():
        try:
            worker._lead(conn, 123)
        except Exception as exc:
            errors.append(type(exc))

    worker.thread = threading.Thread(target=lead, daemon=True)
    worker.thread.start()
    assert child_started.wait(5)
    assert conn.blocked.wait(5)
    return worker, child_stopped, errors


def test_stop_signals_child_during_hung_heartbeat(monkeypatch):
    conn = HeartbeatConnection()
    worker, stopped, _ = start_fake_leader(monkeypatch, conn)
    try:
        worker.stop()
        assert stopped.wait(1)
        assert worker.thread.is_alive()
    finally:
        conn.release.set()
        worker.thread.join(5)
    assert not worker.thread.is_alive()


def test_watchdog_stops_children_without_shutdown(monkeypatch):
    monkeypatch.setattr(supervisor, "HEARTBEAT_DEADLINE_SECONDS", 0.05)
    conn = HeartbeatConnection()
    worker, stopped, _ = start_fake_leader(monkeypatch, conn)
    try:
        assert stopped.wait(2)
    finally:
        conn.release.set()
        worker.stop()
        worker.thread.join(5)
    assert not worker.thread.is_alive()


def test_lost_leadership_signals_child(monkeypatch):
    conn = HeartbeatConnection(fail=True)
    worker, stopped, errors = start_fake_leader(monkeypatch, conn)
    try:
        assert stopped.wait(2)
        worker.thread.join(5)
        assert errors == [ConnectionError]
    finally:
        worker.stop()


@pytest.mark.parametrize("actual", [None, [], ["004_community"],
                                    ["013_unexpected_revision"]])
def test_schema_gate_rejects_missing_or_outdated(monkeypatch, actual):
    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def scalars(self, statement):
            if actual is None:
                raise RuntimeError("missing alembic_version")
            return actual

    monkeypatch.setattr(supervisor, "bound_transaction", lambda conn: None)
    monkeypatch.setattr(supervisor, "engine", SimpleNamespace(connect=Connection))
    monkeypatch.setattr(supervisor, "ScriptDirectory", lambda path: SimpleNamespace(
        get_heads=lambda: ["012_summary_watermark_baseline"]))
    with pytest.raises(RuntimeError):
        supervisor.check_schema()


def test_schema_gate_accepts_exact_current_head(monkeypatch):
    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def scalars(self, statement):
            return ["012_summary_watermark_baseline"]

    monkeypatch.setattr(supervisor, "bound_transaction", lambda conn: None)
    monkeypatch.setattr(supervisor, "engine", SimpleNamespace(connect=Connection))
    monkeypatch.setattr(supervisor, "ScriptDirectory", lambda path: SimpleNamespace(
        get_heads=lambda: ["012_summary_watermark_baseline"]))
    supervisor.check_schema()


def test_different_database_is_rejected(monkeypatch):
    class Connection:
        def __init__(self, direct):
            self.direct = direct

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def begin(self):
            return self

        def scalar(self, statement, params=None):
            return True if "pg_try_advisory" in str(statement) else "public"

        def execute(self, *args):
            pass

    monkeypatch.setattr(database, "bound_transaction", lambda conn: None)
    app = SimpleNamespace(connect=lambda: Connection(False))
    direct = SimpleNamespace(connect=lambda: Connection(True))
    with pytest.raises(RuntimeError, match="does not address"):
        database.verify_same_database(direct, app)


def test_unstable_session_is_rejected_and_probe_released(monkeypatch):
    released = []

    class Connection:
        invalidated = False

        def __init__(self, pids):
            self.pids = iter(pids)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def execute(self, *args):
            pass

        def commit(self):
            pass

        def scalar(self, statement, params=None):
            sql = str(statement)
            if "pg_backend_pid" in sql:
                return next(self.pids)
            if "pg_advisory_unlock" in sql:
                released.append(True)
            return True

    owner = Connection([101, 103, 103])
    peer = Connection([101, 101])
    connections = iter([owner, peer])
    monkeypatch.setattr(database, "bound_transaction", lambda conn: None)
    with pytest.raises(RuntimeError, match="does not preserve"):
        database.verify_session_locks(SimpleNamespace(connect=lambda: next(connections)))
    assert released == [True]


def test_leadership_retained_until_slow_commentary_stops(disposable, monkeypatch):
    entered = threading.Event()
    release = threading.Event()

    def slow_commentary(stop):
        entered.set()
        stop.wait(5)
        release.wait(10)

    monkeypatch.setattr(supervisor.commentary_worker, "run_isolated_worker", slow_commentary)
    config = settings(commentary=True)
    config.worker_shutdown_seconds = 0.1
    worker = supervisor.WorkerSupervisor(config)
    worker.start()
    try:
        assert entered.wait(10)
        worker.stop()
        assert worker.thread.is_alive()
        with disposable.begin() as conn:
            assert not conn.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"),
                                   {"key": supervisor.LEADER_LOCK})
    finally:
        release.set()
        worker.thread.join(10)
    assert not worker.thread.is_alive()
    with disposable.begin() as conn:
        assert conn.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"),
                           {"key": supervisor.LEADER_LOCK})


def test_commentary_http_total_timeout_is_reported(monkeypatch):
    from app import ai_service
    monkeypatch.setattr(ai_service.ai_budget, "reserve_request", lambda *args: None)
    import asyncio
    from fastapi import HTTPException
    from app import ai_service

    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def post(self, *args, **kwargs):
            await asyncio.sleep(10)

    monkeypatch.setattr(ai_service.httpx, "AsyncClient", Client)
    monkeypatch.setattr(ai_service, "get_settings", lambda: SimpleNamespace(
        gemini_api_key=SecretStr("test-only"), gemini_model="test-model"))
    with pytest.raises(HTTPException) as exc:
        ai_service.classify("test", "facts", "wording", ["a"], total_timeout=0.02)
    assert exc.value.status_code == 503


def test_shutdown_during_slow_gemini_request(disposable, monkeypatch):
    from app import ai_service
    monkeypatch.setattr(ai_service.ai_budget, "reserve_request", lambda *args: None)
    import asyncio
    from app import ai_service, commentary_worker
    from app.main import app  # Register all model tables.
    from app.ball_models import Ball
    from app.commentary_models import BallCommentary
    from app.database import Base
    from app.models import Match

    Base.metadata.create_all(disposable)
    sessions = sessionmaker(bind=disposable, expire_on_commit=False)
    with sessions.begin() as db:
        db.add(Match(id="slow", team_a="A", team_b="B"))
        db.flush()
        ball = Ball(match_id="slow", seq=1, innings=1, over_number=0, ball_number=1,
                    runs_off_bat=4, extras=0, total_runs=4, is_legal=True,
                    is_wicket=False, innings_runs=4, innings_wickets=0, legal_balls=1)
        db.add(ball)
        db.flush()
        ball_id = ball.id
    entered = threading.Event()

    class Client:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def post(self, *args, **kwargs):
            entered.set()
            await asyncio.sleep(10)

    monkeypatch.setattr(ai_service.httpx, "AsyncClient", Client)
    monkeypatch.setattr(ai_service, "get_settings", lambda: SimpleNamespace(
        gemini_api_key=SecretStr("test-only"), gemini_model="test-model"))
    monkeypatch.setattr(commentary_worker, "generate_commentary", lambda ball:
                        ai_service.classify("test", "facts", "wording", ["a"], total_timeout=0.3))
    monkeypatch.setattr(commentary_worker, "run_isolated_worker", lambda stop:
                        commentary_worker.process_ball(sessions, ball_id))
    config = settings(commentary=True)
    config.worker_shutdown_seconds = 0.05
    worker = supervisor.WorkerSupervisor(config)
    worker.start()
    try:
        assert entered.wait(5)
        worker.stop()
        worker.thread.join(5)
        assert not worker.thread.is_alive()
        with sessions() as db:
            assert db.get(BallCommentary, ball_id).source == "fallback"
    finally:
        worker.stop()
        worker.thread.join(5)


def test_two_api_instances_and_standalone_simulator():
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to a disposable PostgreSQL database")
    from app.main import app  # Load all model metadata.
    from app.ball_models import Ball
    from app.database import Base
    from app.models import Match

    def free_port():
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            return sock.getsockname()[1]

    root = create_engine(url)
    schema = "test_embedded_" + uuid4().hex
    with root.begin() as conn:
        conn.execute(CreateSchema(schema))
    engine = root.execution_options(schema_translate_map={None: schema})
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    processes = []
    backend = Path(__file__).resolve().parents[1]
    env = dict(os.environ, DATABASE_URL=url, SIMULATOR_DATABASE_URL=url,
               PGOPTIONS=f"-csearch_path={schema}", RUN_SIMULATOR_IN_API="true",
               RUN_COMMENTARY_IN_API="false", REDIS_URL="")
    try:
        Base.metadata.create_all(engine)
        with root.begin() as conn:
            conn.execute(text(f'CREATE TABLE "{schema}".alembic_version (version_num varchar(32) PRIMARY KEY)'))
            conn.execute(text(f'INSERT INTO "{schema}".alembic_version VALUES (:version)'),
                         {"version": "012_summary_watermark_baseline"})
        with sessions.begin() as db:
            db.add(Match(id="demo", team_a="A", team_b="B", status="scheduled",
                         is_demo=True, simulation_enabled=True))
        for _ in range(2):
            processes.append(subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
                 "--port", str(free_port()), "--log-level", "error"],
                cwd=backend, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))

        def generating():
            assert all(p.poll() is None for p in processes)
            with sessions() as db:
                return len(db.scalars(select(Ball)).all()) >= 2

        wait_until(generating, timeout=30)
        with root.begin() as conn:
            assert not conn.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"),
                                   {"key": supervisor.LEADER_LOCK})
            assert not conn.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"),
                                   {"key": supervisor.simulation.LOCK_KEY})
        standalone = subprocess.run([sys.executable, "-m", "app.simulation"], cwd=backend,
                                    env=env, capture_output=True, timeout=20)
        assert standalone.returncode == 0
        with sessions() as db:
            seqs = list(db.scalars(select(Ball.seq).order_by(Ball.seq)))
            assert seqs == list(range(1, len(seqs) + 1))
    finally:
        for proc in processes:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=10)
        with root.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        root.dispose()
