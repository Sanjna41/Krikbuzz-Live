"""Player attribution and Ask statistics use only persisted, known delivery facts."""
import os
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.ball_models import Ball
from app.database import Base
from app.match_intelligence import answer_match
from app.models import Match, MatchPlayer, Player, Team
from app.player_statistics import (bowler_gets_wicket_credit,
                                   delivery_counts_as_faced,
                                   running_runs_for_rotation)
from app.simulation import Delivery, append_delivery


@pytest.fixture
def player_db(monkeypatch):
    from app import main  # Register all mapped tables.
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to a disposable local PostgreSQL database")
    root = create_engine(url)
    schema = "test_player_stats_" + uuid4().hex
    with root.begin() as conn:
        conn.execute(CreateSchema(schema))
    engine = root.execution_options(schema_translate_map={None: schema})
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    try:
        Base.metadata.create_all(engine)
        with sessions.begin() as db:
            db.add(Match(id="demo", team_a="Demo Royals", team_b="Demo Strikers",
                         is_demo=True, simulation_enabled=True))
            db.add_all([
                Team(id="demo-team-a", name="Fictional Demo Royals", is_fictional=True),
                Team(id="demo-team-b", name="Fictional Demo Strikers", is_fictional=True),
            ])
            db.flush()
            for side, team_id, code in (("team_a", "demo-team-a", "royals"),
                                        ("team_b", "demo-team-b", "strikers")):
                roster = []
                for number in range(1, 5):
                    player_id = f"{code}-player-{number:02d}"
                    db.add(Player(id=player_id, team_id=team_id,
                                  name=f"Fictional Demo {code.title()} Player {number:02d}",
                                  is_fictional=True))
                    roster.append((number, player_id))
                db.flush()
                db.add_all([
                    MatchPlayer(id=f"demo-{code}-roster-{number:02d}", match_id="demo",
                                team_id=team_id, player_id=player_id, side=side,
                                batting_order=number, bowling_order=number)
                    for number, player_id in roster
                ])
        yield sessions
    finally:
        with root.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        root.dispose()


def test_extra_and_wicket_rules_are_explicit():
    assert delivery_counts_as_faced("wide") is False
    assert delivery_counts_as_faced("no_ball") is True
    assert delivery_counts_as_faced("bye") is True
    assert running_runs_for_rotation(0, 1, "wide") == 0
    assert running_runs_for_rotation(4, 1, "no_ball") == 4
    assert running_runs_for_rotation(0, 2, "bye") == 2
    assert bowler_gets_wicket_credit("caught") is True
    assert bowler_gets_wicket_credit("bowled") is True
    assert bowler_gets_wicket_credit("run_out") is False


def test_simulator_persists_consistent_player_state_and_grounded_answers(player_db):
    with player_db.begin() as db:
        deliveries = [
            Delivery(extras=1, extra_type="wide"),
            Delivery(runs_off_bat=4, extras=1, extra_type="no_ball"),
            Delivery(runs_off_bat=1),
            Delivery(wicket_type="caught"),
            Delivery(), Delivery(), Delivery(), Delivery(),
            Delivery(runs_off_bat=1, wicket_type="run_out", dismissed_end="non_striker"),
            Delivery(runs_off_bat=2),
        ]
        balls = [append_delivery(db, "demo", delivery) for delivery in deliveries]
        assert all(ball is not None for ball in balls)
        assert balls[0].striker_id == "royals-player-01"
        assert balls[0].non_striker_id == "royals-player-02"
        assert balls[0].batter_faced is False
        assert balls[1].striker_id == "royals-player-01"
        assert balls[1].batter_faced is True
        assert balls[2].striker_id == "royals-player-01"
        assert balls[3].striker_id == "royals-player-02"
        assert balls[3].dismissed_player_id == "royals-player-02"
        assert balls[3].bowler_credited_wicket is True
        assert balls[8].non_striker_id == "royals-player-03"
        assert balls[8].dismissed_player_id == "royals-player-03"
        assert balls[8].bowler_credited_wicket is False
        assert balls[9].striker_id == "royals-player-04"
        assert balls[9].bowler_id != balls[0].bowler_id
        assert "Fictional Demo" in answer_match(db, "demo", "Who is the top scorer?")
        assert "Royals Player 01" in answer_match(db, "demo", "Who is the top scorer?")
        assert "1 wicket" in answer_match(db, "demo", "Who is the top wicket-taker?")
        assert "Royals Player 04's strike rate is 200.00" in answer_match(
            db, "demo", "What is the current batter's strike rate?")
        assert "Royals Player 04 and Fictional Demo Royals Player 01: 2 runs from 1 faced balls" in answer_match(
            db, "demo", "What is the current partnership?")


def test_legacy_innings_remains_unattributed(player_db):
    with player_db.begin() as db:
        legacy = Ball(match_id="demo", seq=1, innings=1, over_number=0, ball_number=1,
                      runs_off_bat=4, extras=0, extra_type=None, total_runs=4,
                      is_legal=True, is_wicket=False, wicket_type=None,
                      innings_runs=4, innings_wickets=0, legal_balls=1)
        db.add(legacy)
        db.flush()
        appended = append_delivery(db, "demo", Delivery(runs_off_bat=1))
        assert legacy.striker_id is None
        assert appended.striker_id is None
        assert appended.batter_faced is None
        assert answer_match(db, "demo", "Who is the top scorer?") == (
            "That statistic is not available from the stored delivery data.")


def test_player_migration_preserves_legacy_attribution_state():
    """Run the migration only in a disposable local PostgreSQL schema."""
    from sqlalchemy.engine import make_url
    from sqlalchemy.schema import CreateSchema, DropSchema
    import subprocess
    import sys
    from pathlib import Path

    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to a disposable local PostgreSQL database")
    parsed = make_url(url)
    if parsed.host not in {"127.0.0.1", "localhost", "::1"}:
        pytest.skip("Migration integration test requires a local PostgreSQL host")
    root = create_engine(url)
    schema = "test_player_migration_" + uuid4().hex
    with root.begin() as conn:
        conn.execute(CreateSchema(schema))
    backend = Path(__file__).resolve().parents[1]
    env = dict(os.environ, DATABASE_URL=url, PGOPTIONS=f"-csearch_path={schema}",
               PYTHONDONTWRITEBYTECODE="1")

    def migrate(action, revision):
        result = subprocess.run([sys.executable, "-m", "alembic", action, revision],
                                cwd=backend, env=env, capture_output=True, text=True, timeout=90)
        assert result.returncode == 0, f"Alembic {action} {revision} failed: {result.stderr}"

    try:
        migrate("upgrade", "012_summary_watermark_baseline")
        scoped = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
        with scoped.begin() as conn:
            # Migration 001 already creates the demo match. Add only a legacy
            # delivery so the migration must preserve its unattributed state.
            conn.execute(text("""
                INSERT INTO balls (match_id, seq, innings, over_number, ball_number, runs_off_bat,
                    extras, extra_type, total_runs, is_legal, is_wicket, wicket_type,
                    innings_runs, innings_wickets, legal_balls)
                VALUES ('demo', 1, 1, 0, 1, 4, 0, NULL, 4, true, false, NULL, 4, 0, 1)
            """))
        migrate("upgrade", "013_player_statistics")
        with scoped.connect() as conn:
            row = conn.execute(text("SELECT striker_id, non_striker_id, bowler_id, batter_faced "
                                    "FROM balls WHERE match_id='demo' AND seq=1")).one()
            assert tuple(row) == (None, None, None, None)
            assert conn.scalar(text("SELECT count(*) FROM match_players WHERE match_id='demo'")) == 22
    finally:
        with root.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        if "scoped" in locals():
            scoped.dispose()
        root.dispose()
