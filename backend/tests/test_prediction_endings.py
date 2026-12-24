"""Prediction lifecycle tests using a disposable PostgreSQL schema."""
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.ball_models import Ball
from app.database import Base
from app.models import Match, User
from app.prediction_models import OverResult, Prediction
from app.predictions import finalize_match, on_delivery
from app.simulation import Delivery, append_delivery


@pytest.fixture
def lifecycle_store():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to a disposable PostgreSQL database")
    root = create_engine(url)
    schema = "test_endings_" + uuid4().hex
    with root.begin() as conn:
        conn.execute(CreateSchema(schema))
    engine = root.execution_options(schema_translate_map={None: schema})
    sessions = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    try:
        Base.metadata.create_all(engine)
        with sessions.begin() as db:
            db.add(Match(id="demo", team_a="A", team_b="B", status="scheduled",
                         is_demo=True, simulation_enabled=True))
            db.add(User(id=1, name="Fan", email="fixture@example.com",
                        password_hash="fixture", role="fan"))
        yield sessions
    finally:
        with root.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        root.dispose()


def predict(db, innings, over, bucket="0-5"):
    db.add(Prediction(match_id="demo", user_id=1, innings=innings, over_number=over, bucket=bucket))
    db.flush()


def deliveries(db, *events):
    for event in events:
        append_delivery(db, "demo", event)


def test_all_out_partial_is_scored_once_and_future_over_voided(lifecycle_store):
    with lifecycle_store.begin() as db:
        predict(db, 1, 0)
        predict(db, 1, 1)
        deliveries(db, *([Delivery(runs_off_bat=1, wicket_type="caught")] * 3),
                   *([Delivery(extras=1, extra_type="wide", wicket_type="stumped")] * 7))
        ball = db.scalar(select(Ball).order_by(Ball.seq.desc()).limit(1))
        on_delivery(db, ball)
    with lifecycle_store() as db:
        predictions = list(db.scalars(select(Prediction).order_by(Prediction.over_number)))
        assert [(p.status, p.points) for p in predictions] == [("scored", 3), ("void", None)]
        assert db.scalar(select(func.count()).select_from(OverResult)) == 1
        assert db.scalar(select(OverResult.runs)) == 10


def test_successful_chase_scores_partial_and_is_idempotent(lifecycle_store):
    with lifecycle_store.begin() as db:
        predict(db, 1, 0)
        deliveries(db, *([Delivery(wicket_type="caught")] * 10))
        predict(db, 2, 0)
        predict(db, 2, 1)
        deliveries(db, Delivery(runs_off_bat=1))
        db.get(Match, "demo").is_demo = False
        db.flush()
        finalize_match(db, "demo", "chase")
        finalize_match(db, "demo", "chase")
    with lifecycle_store() as db:
        rows = list(db.scalars(select(Prediction).order_by(Prediction.innings, Prediction.over_number)))
        assert [(p.status, p.points) for p in rows] == [("scored", 10), ("scored", 10), ("void", None)]
        assert db.get(Match, "demo").status == "completed"
        results = db.execute(select(OverResult.innings, OverResult.over_number, OverResult.runs)
                             .order_by(OverResult.innings, OverResult.over_number)).all()
        assert results == [(1, 0, 0), (1, 1, 0), (2, 0, 1)]


def test_abandonment_voids_only_unresolved_predictions(lifecycle_store):
    with lifecycle_store.begin() as db:
        predict(db, 1, 0)
        deliveries(db, *([Delivery()] * 6))
        predict(db, 1, 1)
        deliveries(db, Delivery(runs_off_bat=4))
        predict(db, 1, 2)
        db.get(Match, "demo").is_demo = False
        db.flush()
        finalize_match(db, "demo", "abandoned")
        finalize_match(db, "demo", "abandoned")
    with lifecycle_store() as db:
        rows = list(db.scalars(select(Prediction).order_by(Prediction.over_number)))
        assert [(p.status, p.points) for p in rows] == [("scored", 10), ("void", None), ("void", None)]
        assert db.get(Match, "demo").status == "abandoned"


def test_demo_cannot_be_finalized_and_transaction_rolls_back(lifecycle_store):
    with pytest.raises(ValueError, match="continuous demo"):
        with lifecycle_store.begin() as db:
            predict(db, 1, 0)
            finalize_match(db, "demo", "abandoned")
    with lifecycle_store() as db:
        assert db.scalar(select(func.count()).select_from(Prediction)) == 0
        assert db.get(Match, "demo").status == "scheduled"


def prepare_chase(db):
    predict(db, 1, 0)
    deliveries(db, *([Delivery(wicket_type="caught")] * 10))
    predict(db, 2, 0)
    predict(db, 2, 1)
    deliveries(db, Delivery(runs_off_bat=1))
    db.get(Match, "demo").is_demo = False
    db.flush()


def prediction_states(db):
    return [(p.status, p.points) for p in db.scalars(
        select(Prediction).order_by(Prediction.innings, Prediction.over_number))]


def test_stale_match_cannot_overwrite_committed_terminal_state(lifecycle_store):
    with lifecycle_store.begin() as db:
        prepare_chase(db)
    with lifecycle_store() as stale:
        match = stale.get(Match, "demo")
        assert match.status == "live"
        with lifecycle_store.begin() as other:
            finalize_match(other, "demo", "abandoned")
        # The identity map still holds the old live match.
        assert match.status == "live"
        with pytest.raises(ValueError, match="already finalized"):
            finalize_match(stale, "demo", "chase")
        stale.rollback()
    with lifecycle_store() as db:
        assert db.get(Match, "demo").status == "abandoned"
        assert prediction_states(db) == [("scored", 10), ("void", None), ("void", None)]


def test_existing_terminal_state_reconciles_pending_results(lifecycle_store):
    with lifecycle_store.begin() as db:
        deliveries(db, *([Delivery()] * 6))
        # Simulate a terminal status written before prediction reconciliation.
        predict(db, 1, 0)
        predict(db, 1, 1)
        match = db.get(Match, "demo")
        match.is_demo = False
        match.status = "abandoned"
        db.flush()
        finalize_match(db, "demo", "abandoned")
        finalize_match(db, "demo", "abandoned")
    with lifecycle_store() as db:
        assert prediction_states(db) == [("scored", 10), ("void", None)]
        assert db.scalar(select(func.count()).select_from(OverResult)) == 1


def test_concurrent_conflicting_finalizations_have_one_winner(lifecycle_store):
    with lifecycle_store.begin() as db:
        prepare_chase(db)
    barrier = Barrier(2)

    def finish(reason):
        try:
            with lifecycle_store.begin() as db:
                barrier.wait(timeout=10)
                finalize_match(db, "demo", reason)
            return reason
        except ValueError as exc:
            assert str(exc) == "Match already finalized"
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(finish, ("chase", "abandoned")))
    assert outcomes.count("conflict") == 1
    winner = next(outcome for outcome in outcomes if outcome != "conflict")
    with lifecycle_store() as db:
        assert db.get(Match, "demo").status == ("completed" if winner == "chase" else "abandoned")
        assert prediction_states(db) == [
            ("scored", 10), ("scored", 10) if winner == "chase" else ("void", None), ("void", None)]


def test_concurrent_repeated_chase_scores_once(lifecycle_store):
    with lifecycle_store.begin() as db:
        prepare_chase(db)
    barrier = Barrier(2)

    def finish(_):
        with lifecycle_store.begin() as db:
            barrier.wait(timeout=10)
            finalize_match(db, "demo", "chase")

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(finish, range(2)))
    with lifecycle_store() as db:
        assert prediction_states(db) == [("scored", 10), ("scored", 10), ("void", None)]
        assert db.scalar(select(func.count()).select_from(OverResult)) == 3


def test_finalization_rolls_back_status_results_and_points(lifecycle_store):
    with lifecycle_store.begin() as db:
        prepare_chase(db)
    with pytest.raises(RuntimeError, match="rollback"):
        with lifecycle_store.begin() as db:
            finalize_match(db, "demo", "chase")
            raise RuntimeError("rollback")
    with lifecycle_store() as db:
        assert db.get(Match, "demo").status == "live"
        assert prediction_states(db) == [("scored", 10), ("pending", None), ("pending", None)]
        assert db.scalar(select(func.count()).select_from(OverResult)) == 2
