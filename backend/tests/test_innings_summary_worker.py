"""Standalone summary-worker startup checks."""
import threading

import pytest

from app import innings_summary_worker as worker, worker_supervisor


def test_standalone_worker_checks_schema_before_connecting(caplog, monkeypatch):
    caplog.set_level("INFO")
    calls = []
    monkeypatch.setattr(worker, "verify_worker_schema", lambda: calls.append("schema"))

    class Engine:
        def dispose(self):
            calls.append("dispose")

    def create_engine(*args, **kwargs):
        calls.append("engine")
        return Engine()

    monkeypatch.setattr(worker, "create_engine", create_engine)
    monkeypatch.setattr(worker, "sessionmaker", lambda **kwargs: calls.append("sessions"))
    monkeypatch.setattr(worker, "get_settings", lambda: type("Settings", (), {
        "database_url": "postgresql+psycopg://test/db"})())
    stop = threading.Event()
    stop.set()
    worker.run_worker(stop)
    assert calls == ["schema", "engine", "sessions", "dispose"]
    assert "Innings summary worker ready" in caplog.text


@pytest.mark.parametrize("error", [
    RuntimeError("database is behind"),
    RuntimeError("database is ahead"),
])
def test_standalone_worker_fails_before_engine_or_polling(monkeypatch, error):
    monkeypatch.setattr(worker_supervisor, "check_schema",
                        lambda: (_ for _ in ()).throw(error))
    monkeypatch.setattr(worker, "create_engine", lambda *a, **k: pytest.fail("engine must not start"))
    with pytest.raises(RuntimeError, match="current Alembic application head"):
        worker.run_worker()


def test_summary_scan_logs_counts_and_failure_category(caplog, monkeypatch):
    caplog.set_level("INFO")
    class Result:
        def __init__(self, rows):
            self.rows = rows
        def mappings(self):
            return self
        def __iter__(self):
            return iter(self.rows)

    class Session:
        def __init__(self):
            self.calls = 0
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def execute(self, statement):
            self.calls += 1
            if self.calls == 1:
                return Result([{"match_id": "match", "innings": 1, "complete": True}])
            return Result([])

    monkeypatch.setattr(worker, "process_summary",
                        lambda *args: (_ for _ in ()).throw(RuntimeError("private detail")))
    assert worker.run_batch(Session) == (0, None, ("match", 1))
    assert "Innings summary scan started" in caplog.text
    assert "scanned=1 eligible=1 processed=0 skipped=0 failed=1" in caplog.text
    assert "exception=RuntimeError category=worker_error" in caplog.text
    assert "private detail" not in caplog.text
