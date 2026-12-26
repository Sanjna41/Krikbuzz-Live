"""Standalone summary-worker startup checks."""
import threading

import pytest

from app import innings_summary_worker as worker, worker_supervisor


def test_standalone_worker_checks_schema_before_connecting(monkeypatch):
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
