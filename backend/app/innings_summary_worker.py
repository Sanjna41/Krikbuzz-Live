"""Independent worker: python -m app.innings_summary_worker."""
import logging
from dataclasses import dataclass
import time
import threading
from datetime import datetime, timezone

from sqlalchemy import create_engine, select, tuple_
from sqlalchemy.orm import sessionmaker

from app.config import get_settings
from app.innings_summary import scan_innings, process_summary, summary_due
from app.innings_summary_models import InningsHistoryVersion, InningsSummary
from app.worker_observability import safe_error_category

log = logging.getLogger(__name__)


SCAN_SIZE = 64
PROCESS_SIZE = 8
RECONCILE_SECONDS = 60


def verify_worker_schema():
    """Fail before creating a polling loop if this worker and DB are incompatible."""
    # Lazy import avoids a module cycle: worker_supervisor imports this module
    # to start its embedded target, while both paths share its revision check.
    from app.worker_supervisor import check_schema

    try:
        check_schema()
    except Exception as exc:
        raise RuntimeError(
            "Innings summary worker requires the current Alembic application head; "
            "apply the application migrations before starting the worker"
        ) from exc


@dataclass
class ScanProgress:
    cursor: tuple | None = None
    sweeping: bool = True
    reconcile_at: float = 0

    def advance(self, next_cursor, last_seen, now):
        if next_cursor is not None:
            self.cursor = next_cursor
            return
        # Poll after the high-water mark between periodic full reconciliations.
        self.cursor = last_seen
        if self.sweeping:
            self.sweeping = False
            self.reconcile_at = now + RECONCILE_SECONDS
        elif now >= self.reconcile_at:
            self.cursor = None
            self.sweeping = True


def run_batch(sessions, stop=None, cursor=None):
    """Advance past every inspected key, including failures and active claims."""
    log.info("Innings summary scan started")
    with sessions() as db:
        scanned = list(db.execute(scan_innings(after=cursor, limit=SCAN_SIZE)).mappings())
        keys = [(r["match_id"], r["innings"]) for r in scanned if r["complete"]]
        rows = {(r.match_id, r.innings): r for r in db.execute(select(
            InningsSummary.match_id, InningsSummary.innings, InningsSummary.status,
            InningsSummary.next_attempt_at, InningsSummary.statistics,
            InningsSummary.source_version).where(
            tuple_(InningsSummary.match_id, InningsSummary.innings).in_(keys)))} if keys else {}
        versions = {(r.match_id, r.innings): r.version for r in db.execute(select(
            InningsHistoryVersion.match_id, InningsHistoryVersion.innings,
            InningsHistoryVersion.version).where(
            tuple_(InningsHistoryVersion.match_id, InningsHistoryVersion.innings).in_(keys)))} if keys else {}
        now = datetime.now(timezone.utc)
        eligible = []
        for key in keys:
            row = rows.get(key)
            if summary_due(row, now, versions.get(key, 0)):
                eligible.append(key)

    count = 0
    failed = 0
    attempted = []
    for key in eligible[:PROCESS_SIZE]:
        if stop and stop.is_set():
            break
        attempted.append(key)
        try:
            log.info("Innings summary generation attempt")
            persisted = process_summary(sessions, *key)
            count += int(persisted)
            if not persisted:
                log.info("Innings summary attempt skipped")
        except Exception as exc:
            failed += 1
            log.warning("Innings summary processing failed exception=%s category=%s",
                        type(exc).__name__, safe_error_category(exc))
    if len(attempted) == PROCESS_SIZE:
        next_cursor = attempted[-1]
    elif len(scanned) == SCAN_SIZE:
        next_cursor = (scanned[-1]["match_id"], scanned[-1]["innings"])
    else:
        next_cursor = None
    last_seen = next_cursor or ((scanned[-1]["match_id"], scanned[-1]["innings"])
                                if scanned else cursor)
    log.info("Innings summary scan completed scanned=%d eligible=%d processed=%d skipped=%d failed=%d",
             len(scanned), len(eligible), count, len(scanned) - count - failed, failed)
    return count, next_cursor, last_seen


def run_worker(stop=None):
    verify_worker_schema()
    stop = stop or threading.Event()
    engine = create_engine(get_settings().database_url, pool_pre_ping=True, pool_size=1,
                           max_overflow=0, pool_timeout=5,
                           connect_args={"connect_timeout": 5})
    sessions = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    log.info("Innings summary worker ready")
    try:
        progress = ScanProgress()
        while not stop.is_set():
            try:
                count, next_cursor, last_seen = run_batch(sessions, stop, progress.cursor)
                progress.advance(next_cursor, last_seen, time.monotonic())
            except Exception as exc:
                log.warning("Innings summary scan failed exception=%s category=%s",
                            type(exc).__name__, safe_error_category(exc))
                count, next_cursor = 0, None
                # Retry the same page after a scan failure.
            if not count and next_cursor is None:
                stop.wait(10)
    finally:
        engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    try:
        run_worker()
    except KeyboardInterrupt:
        pass
