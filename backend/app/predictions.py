"""Prediction rules. Call writers while holding the match row lock."""
from typing import Literal

from sqlalchemy import case, func, inspect, select, update
from sqlalchemy.orm import Session

from app.ball_models import Ball
from app.models import Match
from app.prediction_models import OverResult, Prediction

BUCKETS = ("0-5", "6-10", "11+")
TERMINAL_STATUSES = ("completed", "finished", "abandoned")


def bucket_for(runs: int) -> str:
    return BUCKETS[0] if runs <= 5 else BUCKETS[1] if runs <= 10 else BUCKETS[2]


def points_for(predicted: str, actual: str) -> int:
    distance = abs(BUCKETS.index(predicted) - BUCKETS.index(actual))
    return 10 if distance == 0 else 3 if distance == 1 else 0


def next_over(db: Session, match_id: str) -> tuple[int, int] | None:
    last = db.scalar(select(Ball).where(Ball.match_id == match_id).order_by(Ball.seq.desc()).limit(1))
    if last is None:
        return (1, 0)
    if last.legal_balls >= 120 or last.innings_wickets >= 10:
        return (last.innings + 1, 0)
    if last.over_number == 19:
        return None
    return (last.innings, last.over_number + 1)


def settle_over(db: Session, match_id: str, innings: int, over: int, runs: int) -> None:
    """Settle pending predictions once; callers hold the match lock."""
    existing = db.scalar(select(OverResult).where(
        OverResult.match_id == match_id, OverResult.innings == innings, OverResult.over_number == over
    ).execution_options(populate_existing=True))
    if existing is None:
        db.add(OverResult(match_id=match_id, innings=innings, over_number=over, runs=runs))
    elif existing.runs != runs:
        raise ValueError("Stored over result conflicts with delivery totals")
    actual = bucket_for(runs)
    pending = db.scalars(select(Prediction).where(
        Prediction.match_id == match_id, Prediction.innings == innings,
        Prediction.over_number == over, Prediction.status == "pending"
    ).execution_options(populate_existing=True))
    for prediction in pending:
        prediction.points = points_for(prediction.bucket, actual)
        prediction.actual_bucket = actual
        prediction.status = "scored"
    db.flush()


def over_runs(db: Session, match_id: str, innings: int, over: int) -> int:
    return db.scalar(select(func.coalesce(func.sum(Ball.total_runs), 0)).where(
        Ball.match_id == match_id, Ball.innings == innings, Ball.over_number == over
    ))


def on_delivery(db: Session, ball: Ball) -> None:
    ended = ball.legal_balls >= 120 or ball.innings_wickets >= 10
    complete = ball.is_legal and ball.legal_balls % 6 == 0
    if complete or ended:
        runs = over_runs(db, ball.match_id, ball.innings, ball.over_number)
        settle_over(db, ball.match_id, ball.innings, ball.over_number, runs)
    if ended:
        # An all-out innings can end before the predicted next over starts.
        db.execute(update(Prediction).where(
            Prediction.match_id == ball.match_id, Prediction.innings == ball.innings,
            Prediction.over_number > ball.over_number, Prediction.status == "pending"
        ).values(status="void", points=None, actual_bucket=None))


def finalize_match(db: Session, match_id: str, reason: Literal["chase", "abandoned"]) -> None:
    """Apply a trusted terminal event in the caller's transaction.

    The continuously running demo does not emit terminal events. Pausing the
    simulator is not a terminal event. The caller owns the transaction and
    must flush any local match edits before calling.
    """
    if reason not in ("chase", "abandoned"):
        raise ValueError("Unknown terminal reason")
    if any(isinstance(obj, Match) and inspect(obj).identity == (match_id,)
           and db.is_modified(obj, include_collections=False) for obj in db.dirty):
        raise ValueError("Flush pending match changes before finalization")
    # FOR UPDATE alone does not refresh an object already in the identity map.
    match = db.scalar(select(Match).where(Match.id == match_id).with_for_update()
                      .execution_options(populate_existing=True))
    if match is None:
        raise ValueError("Match not found")
    status = "completed" if reason == "chase" else "abandoned"
    if match.is_demo:
        raise ValueError("The continuous demo does not accept terminal events")
    current = match.status.lower()
    compatible = current == status or (reason == "chase" and current == "finished")
    if current in TERMINAL_STATUSES and not compatible:
        raise ValueError("Match already finalized")
    # The caller may have added the final delivery in this transaction.
    db.flush()
    if reason == "chase":
        last = db.scalar(select(Ball).where(Ball.match_id == match_id).order_by(Ball.seq.desc())
                         .limit(1).execution_options(populate_existing=True))
        first = db.scalar(select(Ball).where(Ball.match_id == match_id, Ball.innings == 1)
                          .order_by(Ball.seq.desc()).limit(1).execution_options(populate_existing=True))
        first_crossing = (db.scalar(select(func.min(Ball.seq)).where(
            Ball.match_id == match_id, Ball.innings == 2,
            Ball.innings_runs > first.innings_runs,
        )) if first is not None else None)
        first_innings_complete = (first is not None and
                                  (first.legal_balls >= 120 or first.innings_wickets >= 10))
        if (last is None or first is None or last.innings != 2 or not first_innings_complete
                or last.innings_runs <= first.innings_runs or first_crossing != last.seq):
            raise ValueError("Stored deliveries do not establish a successful chase")
        settle_over(db, match_id, last.innings, last.over_number,
                    over_runs(db, match_id, last.innings, last.over_number))
    # Also reconcile completed overs if another component set terminal status
    # before calling us. Existing results only score still-pending predictions.
    backfill_results(db, match_id)
    db.execute(update(Prediction).where(
        Prediction.match_id == match_id, Prediction.status == "pending"
    ).values(status="void", points=None, actual_bucket=None)
      .execution_options(synchronize_session="fetch"))
    if not compatible:
        match.status = status
    db.flush()


def backfill_results(db: Session, match_id: str) -> None:
    """Populate results for overs completed before this feature was installed."""
    rows = db.execute(select(
        Ball.innings, Ball.over_number, func.sum(Ball.total_runs),
        func.sum(case((Ball.is_legal.is_(True), 1), else_=0)), func.max(Ball.innings_wickets)
    ).where(Ball.match_id == match_id).group_by(Ball.innings, Ball.over_number)
      .having((func.sum(case((Ball.is_legal.is_(True), 1), else_=0)) >= 6) |
              (func.max(Ball.innings_wickets) >= 10)))
    for innings, over, runs, _, _ in rows:
        settle_over(db, match_id, innings, over, runs)
