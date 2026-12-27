"""Delivery generation and transactional scorekeeping for the simulated match."""
from dataclasses import dataclass
import logging
import random
import threading
import time

from sqlalchemy import select, text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

from app.ball_models import Ball
from app.database import (bound_transaction, engine, create_direct_engine,
                          verify_lock_owner, verify_same_database, verify_session_locks)
from app.models import Match
from app.player_statistics import (batting_order, bowler_for_over,
                                   bowler_gets_wicket_credit,
                                   delivery_counts_as_faced,
                                   pair_after_innings_history, starting_pair,
                                   bowling_order)
from app.predictions import on_delivery
from app.event_outbox_models import enqueue

log = logging.getLogger(__name__)
DEMO_ID = "demo"
LOCK_KEY = 741836219045
BALL_INTERVAL_SECONDS = 2


@dataclass(frozen=True)
class Delivery:
    runs_off_bat: int = 0
    extras: int = 0
    extra_type: str | None = None
    wicket_type: str | None = None
    dismissed_end: str = "striker"

    def __post_init__(self):
        if self.runs_off_bat < 0 or self.extras < 0:
            raise ValueError("Runs cannot be negative")
        if self.extra_type not in (None, "wide", "no_ball", "bye", "leg_bye"):
            raise ValueError("Unknown extra type")
        if (self.extra_type is None) != (self.extras == 0):
            raise ValueError("Extras and extra type must agree")
        if self.extra_type in ("wide", "bye", "leg_bye") and self.runs_off_bat:
            raise ValueError("These extras cannot include bat runs")
        if self.dismissed_end not in ("striker", "non_striker"):
            raise ValueError("Dismissed end must be striker or non_striker")
        if self.wicket_type is None and self.dismissed_end != "striker":
            raise ValueError("A dismissed end requires a wicket")

    @property
    def legal(self) -> bool:
        return self.extra_type not in ("wide", "no_ball")


def random_delivery() -> Delivery:
    roll = random.random()
    if roll < 0.04:
        return Delivery(extras=1, extra_type="wide")
    if roll < 0.06:
        return Delivery(extras=1, extra_type="no_ball")
    if roll < 0.14:
        return Delivery(wicket_type="caught")
    return Delivery(runs_off_bat=random.choices([0, 1, 2, 3, 4, 6], [22, 35, 12, 2, 20, 9])[0])


def set_simulation(db: Session, match_id: str, enabled: bool) -> None:
    match = db.scalar(select(Match).where(Match.id == match_id).with_for_update())
    if match is None or not match.is_demo:
        raise ValueError("A demo match is required")
    match.simulation_enabled = enabled
    match.status = "scheduled" if enabled else "paused"


def append_delivery(db: Session, match_id: str, delivery: Delivery) -> Ball | None:
    """Call within a transaction. The match row serializes writers and controls."""
    match = db.scalar(select(Match).where(Match.id == match_id).with_for_update())
    if match is None or not match.is_demo or not match.simulation_enabled:
        return None
    previous = db.scalar(select(Ball).where(Ball.match_id == match_id).order_by(Ball.seq.desc()).limit(1))
    seq = previous.seq + 1 if previous else 1
    innings = previous.innings if previous else 1
    runs = previous.innings_runs if previous else 0
    wickets = previous.innings_wickets if previous else 0
    legal = previous.legal_balls if previous else 0
    starts_innings = previous is None or legal >= 120 or wickets >= 10
    if previous is not None and (legal >= 120 or wickets >= 10):
        innings += 1
        runs = wickets = legal = 0
    batting = batting_order(db, match_id, innings)
    bowling = bowling_order(db, match_id, innings)
    pair = starting_pair(batting) if starts_innings else pair_after_innings_history(
        db, match_id, innings, batting)
    bowler = bowler_for_over(bowling, legal // 6) if pair is not None else None
    # Never write partial attribution for an inning whose starting state is unknown.
    if pair is None or bowler is None:
        pair = None
        bowler = None
    striker_id, non_striker_id = pair if pair is not None else (None, None)
    dismissed_player_id = None
    if delivery.wicket_type is not None and pair is not None:
        dismissed_player_id = striker_id if delivery.dismissed_end == "striker" else non_striker_id
    ball = Ball(
        match_id=match_id, seq=seq, innings=innings,
        over_number=legal // 6, ball_number=legal % 6 + 1,
        runs_off_bat=delivery.runs_off_bat, extras=delivery.extras,
        extra_type=delivery.extra_type, total_runs=delivery.runs_off_bat + delivery.extras,
        is_legal=delivery.legal, is_wicket=delivery.wicket_type is not None,
        wicket_type=delivery.wicket_type,
        striker_id=striker_id,
        non_striker_id=non_striker_id,
        bowler_id=bowler,
        dismissed_player_id=dismissed_player_id,
        batter_faced=delivery_counts_as_faced(delivery.extra_type) if pair is not None else None,
        bowler_credited_wicket=(bowler_gets_wicket_credit(delivery.wicket_type)
                                if bowler is not None else None),
        innings_runs=runs + delivery.runs_off_bat + delivery.extras,
        innings_wickets=wickets + int(delivery.wicket_type is not None),
        legal_balls=legal + int(delivery.legal),
    )
    match.status = "live"
    db.add(ball)
    db.flush()
    on_delivery(db, ball)
    enqueue(db, "ball", match_id, seq)
    return ball


def acquire_worker_lock(connection: Connection) -> bool:
    bound_transaction(connection)
    acquired = bool(connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": LOCK_KEY}))
    connection.commit()
    return acquired


def release_worker_lock(connection: Connection) -> None:
    bound_transaction(connection)
    connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": LOCK_KEY})
    connection.commit()


def run_worker(stop: threading.Event | None = None) -> None:
    """Run with a direct connection. A second worker exits if the lock is held."""
    stop = stop or threading.Event()
    direct = None
    phase = "startup"
    try:
        direct = create_direct_engine()
        verify_same_database(direct, engine)
        verify_session_locks(direct)
        with direct.connect() as connection:
            acquired = False
            try:
                acquired = acquire_worker_lock(connection)
                if not acquired:
                    log.info("Demo worker already running")
                    return
                pid = connection.scalar(text("SELECT pg_backend_pid()"))
                verify_lock_owner(connection, LOCK_KEY, pid)
                connection.commit()
                log.info("Demo worker started")
                phase = "delivery_transaction"
                while not stop.is_set():
                    started = time.monotonic()
                    with Session(bind=connection) as db, db.begin():
                        bound_transaction(db)
                        verify_lock_owner(db, LOCK_KEY, pid)
                        append_delivery(db, DEMO_ID, random_delivery())
                    stop.wait(max(0, BALL_INTERVAL_SECONDS - (time.monotonic() - started)))
            except Exception:
                # Ownership is uncertain after a connection or commit error.
                connection.invalidate()
                raise
            finally:
                if acquired and not connection.invalidated:
                    try:
                        release_worker_lock(connection)
                    except Exception:
                        connection.invalidate()
                        log.warning("Demo lock release failed; connection invalidated")
                log.info("Demo worker stopped")
    except Exception as exc:
        original = getattr(exc, "orig", exc)
        sqlstate = (
            getattr(original, "sqlstate", None)
            or getattr(original, "pgcode", None)
            or "unavailable"
        )
        log.error(
            "Demo worker failed phase=%s error_type=%s sqlstate=%s",
            phase,
            type(exc).__name__,
            sqlstate,
        )
        raise
    finally:
        if direct is not None:
            direct.dispose()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    try:
        run_worker()
    except KeyboardInterrupt:
        pass
