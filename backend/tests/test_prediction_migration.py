"""Exercise revision 003 in an isolated schema of a disposable PostgreSQL DB."""
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.ball_models import Ball
from app.models import Match, User
from app.prediction_models import OverResult, Prediction


def test_prediction_revision_round_trip():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to a disposable PostgreSQL database")
    root = create_engine(url)
    schema = "test_revision_" + uuid4().hex
    backend = Path(__file__).resolve().parents[1]
    with root.begin() as conn:
        conn.execute(CreateSchema(schema))
    engine = root.execution_options(schema_translate_map={None: schema})
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    env = dict(os.environ, DATABASE_URL=url, PGOPTIONS=f"-csearch_path={schema}",
               PYTHONDONTWRITEBYTECODE="1")

    def migrate(action, revision):
        result = subprocess.run(
            [sys.executable, "-m", "alembic", action, revision], cwd=backend,
            env=env, capture_output=True, text=True, timeout=60,
        )
        assert result.returncode == 0, f"Alembic {action} {revision} failed"

    def tables():
        return set(inspect(root).get_table_names(schema=schema))

    def check_records():
        with sessions() as db:
            assert db.get(Match, "preserved").team_a == "A"
            ball = db.scalar(select(Ball).where(Ball.match_id == "preserved"))
            assert (ball.seq, ball.total_runs) == (1, 4)

    try:
        migrate("upgrade", "002_ball_storage")
        before = tables()
        assert {"matches", "balls", "users"} <= before
        with sessions.begin() as db:
            db.add(Match(id="preserved", team_a="A", team_b="B", status="live",
                         is_demo=False, simulation_enabled=False))
            db.add(User(id=1, name="Fan", email="fixture@example.com",
                        password_hash="fixture", role="fan"))
            db.flush()
            db.add(Ball(match_id="preserved", seq=1, innings=1, over_number=0, ball_number=1,
                        runs_off_bat=4, extras=0, extra_type=None, total_runs=4, is_legal=True,
                        is_wicket=False, wicket_type=None, innings_runs=4, innings_wickets=0, legal_balls=1))
        check_records()
        migrate("upgrade", "003_predictions")
        assert tables() == before | {"predictions", "over_results"}
        check_records()
        with sessions.begin() as db:
            db.add(Prediction(match_id="preserved", user_id=1, innings=1, over_number=0, bucket="0-5"))
        for values in (
            {"over_number": 0, "bucket": "0-5"},
            {"over_number": 1, "bucket": "invalid"},
            {"over_number": 20, "bucket": "0-5"},
            {"over_number": 2, "bucket": "0-5", "points": 7},
        ):
            with pytest.raises(IntegrityError):
                with sessions.begin() as db:
                    db.add(Prediction(match_id="preserved", user_id=1, innings=1, **values))
        with pytest.raises(IntegrityError):
            with sessions.begin() as db:
                db.add(OverResult(match_id="preserved", innings=1, over_number=0, runs=-1))
        migrate("downgrade", "002_ball_storage")
        assert tables() == before
        check_records()
        migrate("upgrade", "003_predictions")
        assert tables() == before | {"predictions", "over_results"}
        check_records()
    finally:
        with root.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        root.dispose()
