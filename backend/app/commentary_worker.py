"""Run independently with python -m app.commentary_worker."""
from datetime import datetime, timedelta, timezone
import logging
import threading

from sqlalchemy import case, create_engine, or_, select, text
from sqlalchemy.orm import sessionmaker

from app import ai_budget
from app.ball_models import Ball
from app.commentary_models import BallCommentary
from app.database import SessionLocal, bound_transaction
from app.config import get_settings
from app.match_intelligence import commentary_options, generate_commentary
from app.worker_observability import safe_error_category

log = logging.getLogger(__name__)
LOCK_NAMESPACE = 18008008
POLL_SECONDS = 1


def should_generate_ai(ball):
    return (ball.seq - 1) % get_settings().gemini_commentary_every_n_balls == 0


def process_ball(sessions, ball_id: int, generate=None) -> bool:
    """The transaction lock is released on commit, rollback, or worker death."""
    generate = generate or generate_commentary
    with sessions.begin() as db:
        bound_transaction(db)
        acquired = db.scalar(text("SELECT pg_try_advisory_xact_lock(:ns, :id)"),
                             {"ns": LOCK_NAMESPACE, "id": ball_id})
        if not acquired:
            return False
        ball = db.get(Ball, ball_id)
        if ball is None:
            return False
        row = db.get(BallCommentary, ball_id)
        now = datetime.now(timezone.utc)
        if row and (row.source == "ai" or (row.next_attempt_at and row.next_attempt_at > now)):
            return False
        retry_at = None
        sampled = should_generate_ai(ball)
        if not sampled:
            wording = commentary_options(ball)[0]
            source = "fallback"
            log.info("Commentary fallback source=unsampled")
        else:
            try:
                log.info("Commentary generation attempt")
                wording = generate(ball)
                if wording not in commentary_options(ball):
                    raise ValueError("Unverified commentary")
                source = "ai"
                log.info("Commentary generation accepted")
            except ai_budget.BudgetDeferred as exc:
                retry_at = exc.retry_at
                wording = commentary_options(ball)[0]
                source = "fallback"
                log.warning("Commentary fallback exception=%s category=%s",
                            type(exc).__name__, safe_error_category(exc))
            except Exception as exc:
                log.warning("Commentary fallback exception=%s category=%s",
                            type(exc).__name__, safe_error_category(exc))
                wording = commentary_options(ball)[0]
                source = "fallback"
        attempts = row.attempts + 1 if row else 1
        if row is None:
            row = BallCommentary(ball_id=ball_id)
            db.add(row)
        row.text = wording
        row.source = source
        row.attempts = attempts
        row.updated_at = now
        row.next_attempt_at = None
        if source == "fallback" and sampled:
            row.next_attempt_at = max(datetime.now(timezone.utc) + timedelta(
                seconds=min(300, 15 * 2 ** min(attempts - 1, 5))), retry_at or now)
    log.info("Commentary persistence succeeded source=%s", source)
    return True


def run_batch(sessions=SessionLocal, stop=None) -> int:
    log.info("Commentary scan started")
    now = datetime.now(timezone.utc)
    with sessions() as db:
        bound_transaction(db)
        ids = list(db.scalars(select(Ball.id).outerjoin(BallCommentary, BallCommentary.ball_id == Ball.id)
            .where(or_(BallCommentary.ball_id.is_(None),
                       (BallCommentary.source == "fallback") & (BallCommentary.next_attempt_at <= now)))
            .order_by(case((BallCommentary.ball_id.is_(None), 0), else_=1), Ball.id).limit(32)))
    count = 0
    skipped = failed = 0
    for ball_id in ids:
        if stop is not None and stop.is_set():
            break
        try:
            if process_ball(sessions, ball_id):
                count += 1
            else:
                skipped += 1
        except Exception as exc:
            # A database or unexpected worker error leaves the transaction recoverable.
            failed += 1
            log.warning("Commentary processing failed exception=%s category=%s",
                        type(exc).__name__, safe_error_category(exc))
    skipped += len(ids) - count - skipped - failed
    log.info("Commentary scan completed processed=%d skipped=%d failed=%d",
             count, skipped, failed)
    return count


def run_worker(stop=None, sessions=SessionLocal):
    stop = stop or threading.Event()
    while not stop.is_set():
        try:
            count = run_batch(sessions, stop=stop)
        except Exception as exc:
            log.warning("Commentary scan failed exception=%s category=%s",
                        type(exc).__name__, safe_error_category(exc))
            count = 0
        if not count:
            stop.wait(POLL_SECONDS)


def run_isolated_worker(stop):
    """Keep slow provider transactions out of the API's connection pool."""
    engine = create_engine(get_settings().database_url, pool_pre_ping=True,
                           pool_size=1, max_overflow=0, pool_timeout=5,
                           connect_args={"connect_timeout": 5, "tcp_user_timeout": 10000,
                                         "keepalives": 1, "keepalives_idle": 5,
                                         "keepalives_interval": 2, "keepalives_count": 2})
    sessions = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    log.info("Commentary worker ready")
    try:
        run_worker(stop, sessions)
    finally:
        engine.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    try:
        run_worker()
    except KeyboardInterrupt:
        pass
