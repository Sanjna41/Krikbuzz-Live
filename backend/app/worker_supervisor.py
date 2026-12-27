"""Optional, elected worker threads for single-service hosting."""
import logging
from pathlib import Path
import random
import threading
import time

from alembic.script import ScriptDirectory
from sqlalchemy import text

from app import commentary_worker, innings_summary_worker, simulation
from app.config import get_settings
from app.database import (bound_transaction, create_direct_engine, engine,
                          verify_lock_owner, verify_same_database, verify_session_locks)
from app.worker_observability import safe_error_category

log = logging.getLogger(__name__)
# Distinct from the simulator lock and the per-ball commentary lock namespace.
LEADER_LOCK = 741836219046
CHECK_SECONDS = 1
HEARTBEAT_DEADLINE_SECONDS = 15


def check_schema():
    scripts = ScriptDirectory(str(Path(__file__).resolve().parents[1] / "migrations"))
    expected = set(scripts.get_heads())
    with engine.connect() as conn:
        bound_transaction(conn)
        actual = set(conn.scalars(text("SELECT version_num FROM alembic_version")))
    if not expected or actual != expected:
        raise RuntimeError("Database migrations must be applied before starting workers")


class WorkerSupervisor:
    def __init__(self, settings=None):
        self.settings = settings or get_settings()
        self.stop_event = threading.Event()
        self._signal_lock = threading.Lock()
        self._child_stop = None
        self.thread = None

    def start(self):
        if not (self.settings.run_simulator_in_api or self.settings.run_commentary_in_api
                or getattr(self.settings, 'run_innings_summaries_in_api', False)):
            return
        if self.thread is not None:
            raise RuntimeError("Supervisor already started")
        self.thread = threading.Thread(target=self._run, name="worker-supervisor", daemon=True)
        self.thread.start()
        log.info("Worker supervisor started")

    @staticmethod
    def _preflight(stage, operation):
        log.info("Worker preflight started stage=%s", stage)
        try:
            result = operation()
        except Exception as exc:
            log.warning("Worker preflight failed stage=%s exception=%s category=%s",
                        stage, type(exc).__name__, safe_error_category(exc))
            raise
        log.info("Worker preflight completed stage=%s result=passed", stage)
        return result

    def stop(self):
        self.stop_event.set()
        with self._signal_lock:
            if self._child_stop is not None:
                self._child_stop.set()
        if self.thread:
            self.thread.join(self.settings.worker_shutdown_seconds)
            if self.thread.is_alive():
                log.warning("Worker supervisor exceeded shutdown budget")

    def _run(self):
        delay = self.settings.worker_retry_seconds
        while not self.stop_event.is_set():
            direct = None
            try:
                self._preflight("migration_revision_validation", check_schema)
                def create_and_validate_direct_connection():
                    candidate = create_direct_engine()
                    try:
                        with candidate.connect() as probe:
                            probe.scalar(text("SELECT 1"))
                    except Exception:
                        candidate.dispose()
                        raise
                    return candidate
                direct = self._preflight("direct_database_connection_validation",
                                         create_and_validate_direct_connection)
                self._preflight("database_identity_validation", lambda: verify_same_database(direct, engine))
                self._preflight("session_lock_validation", lambda: verify_session_locks(direct))
                with direct.connect() as conn:
                    acquired = False
                    try:
                        log.info("Worker preflight started stage=leader_lock_acquisition")
                        try:
                            bound_transaction(conn)
                            acquired = bool(conn.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": LEADER_LOCK}))
                            pid = conn.scalar(text("SELECT pg_backend_pid()"))
                            conn.commit()
                        except Exception as exc:
                            log.warning("Worker preflight failed stage=leader_lock_acquisition exception=%s category=%s",
                                        type(exc).__name__, safe_error_category(exc))
                            raise
                        log.info("Worker preflight completed stage=leader_lock_acquisition result=%s",
                                 "acquired" if acquired else "not_acquired")
                        if acquired:
                            log.info("Worker supervisor elected")
                            self._lead(conn, pid)
                    except Exception:
                        # Never return a possibly locked or disconnected session to a pool.
                        conn.invalidate()
                        raise
                    finally:
                        if acquired and not conn.invalidated:
                            try:
                                conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": LEADER_LOCK})
                                conn.commit()
                            except Exception:
                                conn.invalidate()
                                log.warning("Supervisor lock release failed")
                delay = self.settings.worker_retry_seconds
            except Exception as exc:
                log.warning("Worker supervisor unavailable exception=%s category=%s",
                            type(exc).__name__, safe_error_category(exc))
            finally:
                if direct is not None:
                    direct.dispose()
            self.stop_event.wait(delay + random.uniform(0, delay * 0.2))
            delay = min(60, delay * 2)

    def _lead(self, conn, pid):
        stop = threading.Event()
        with self._signal_lock:
            if self.stop_event.is_set():
                return
            self._child_stop = stop
        workers = {}
        retry_at = {}
        delays = {}
        targets = {}
        if self.settings.run_simulator_in_api:
            targets["simulator"] = simulation.run_worker
        if self.settings.run_commentary_in_api:
            targets["commentary"] = commentary_worker.run_isolated_worker
        if getattr(self.settings, "run_innings_summaries_in_api", False):
            targets["innings-summary"] = innings_summary_worker.run_worker

        progress = [time.monotonic()]

        def watchdog():
            # The database call below may be stuck in the driver or network.
            # A separate thread can still stop children without releasing leadership.
            while not stop.wait(CHECK_SECONDS):
                if time.monotonic() - progress[0] > HEARTBEAT_DEADLINE_SECONDS:
                    log.warning("Supervisor heartbeat stalled; stopping workers")
                    stop.set()
                    return

        monitor = threading.Thread(target=watchdog, name="worker-heartbeat-watchdog", daemon=True)
        monitor.start()

        def invoke(name, target):
            try:
                log.info("Worker started name=%s", name)
                target(stop)
            except Exception as exc:
                log.warning("Worker failed name=%s exception=%s category=%s", name,
                            type(exc).__name__, safe_error_category(exc))

        try:
            while not stop.is_set() and not self.stop_event.is_set():
                bound_transaction(conn)
                if conn.invalidated:
                    raise RuntimeError("Supervisor database session changed")
                verify_lock_owner(conn, LEADER_LOCK, pid)
                conn.commit()
                progress[0] = time.monotonic()
                if stop.is_set():
                    break
                now = time.monotonic()
                for name, target in targets.items():
                    thread = workers.get(name)
                    if thread is not None and not thread.is_alive():
                        workers.pop(name)
                        delay = delays.get(name, self.settings.worker_retry_seconds)
                        retry_at[name] = now + delay
                        delays[name] = min(60, delay * 2)
                        log.warning("Worker exited name=%s retry_scheduled=true", name)
                    if name not in workers and now >= retry_at.get(name, 0):
                        thread = threading.Thread(target=invoke, args=(name, target),
                                                  name=f"krikbuzz-{name}", daemon=True)
                        workers[name] = thread
                        thread.start()
                stop.wait(CHECK_SECONDS)
        finally:
            stop.set()
            monitor.join(timeout=1)
            # Hold leadership until child threads exit. The caller's stop() has
            # a bounded wait, but a live child must never lose its leader early.
            for thread in workers.values():
                while thread.is_alive():
                    thread.join(0.2)
            with self._signal_lock:
                if self._child_stop is stop:
                    self._child_stop = None
