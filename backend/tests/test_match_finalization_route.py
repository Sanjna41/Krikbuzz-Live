"""Admin finalization route requires a database-proven standard chase."""

from fastapi import HTTPException
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.ball_models import Ball
from app.database import Base
from app.models import Match, User


@pytest.fixture
def finalization_client(monkeypatch):
    from app.main import app, finalize_successful_chase

    root = create_engine("sqlite+pysqlite:///:memory:")
    sessions = sessionmaker(bind=root, expire_on_commit=False, autoflush=False)
    try:
        Base.metadata.create_all(root)
        with sessions.begin() as db:
            db.add(User(id=1, name="Admin", email="admin@example.test",
                        password_hash="fixture-only", role="admin"))
            db.add(Match(id="chase", team_a="A", team_b="B", status="live", is_demo=False))
            db.add(Match(id="not-complete", team_a="C", team_b="D", status="live", is_demo=False))
            for seq in range(1, 11):
                db.add(Ball(match_id="chase", seq=seq, innings=1, over_number=(seq - 1) // 6,
                            ball_number=(seq - 1) % 6 + 1, runs_off_bat=0, extras=0,
                            extra_type=None, total_runs=0, is_legal=True, is_wicket=True,
                            wicket_type="bowled", innings_runs=0, innings_wickets=seq,
                            legal_balls=seq))
            db.add(Ball(match_id="chase", seq=11, innings=2, over_number=0, ball_number=1,
                        runs_off_bat=1, extras=0, extra_type=None, total_runs=1, is_legal=True,
                        is_wicket=False, wicket_type=None, innings_runs=1, innings_wickets=0,
                        legal_balls=1))
            db.add(Ball(match_id="not-complete", seq=1, innings=1, over_number=0, ball_number=1,
                        runs_off_bat=0, extras=0, extra_type=None, total_runs=0, is_legal=True,
                        is_wicket=False, wicket_type=None, innings_runs=0, innings_wickets=0,
                        legal_balls=1))
            db.add(Ball(match_id="not-complete", seq=2, innings=2, over_number=0, ball_number=1,
                        runs_off_bat=1, extras=0, extra_type=None, total_runs=1, is_legal=True,
                        is_wicket=False, wicket_type=None, innings_runs=1, innings_wickets=0,
                        legal_balls=1))

        yield app, finalize_successful_chase, sessions
    finally:
        root.dispose()


def test_admin_finalizes_only_database_proven_successful_chase(finalization_client):
    _, finalize, sessions = finalization_client
    with sessions() as db:
        admin = db.get(User, 1)
        assert finalize("chase", admin, db) == {
            "match_id": "chase", "status": "completed"}
    with sessions() as db:
        assert db.get(Match, "chase").status == "completed"


def test_admin_cannot_finalize_plausible_but_unproven_short_chase(finalization_client):
    _, finalize, sessions = finalization_client
    with sessions() as db:
        admin = db.get(User, 1)
        with pytest.raises(HTTPException) as exc:
            finalize("not-complete", admin, db)
        assert exc.value.status_code == 409
    with sessions() as db:
        assert db.get(Match, "not-complete").status == "live"


def test_finalization_route_requires_admin_authentication(finalization_client):
    app, _, _ = finalization_client
    route = next(route for route in app.routes
                 if getattr(route, "path", None) == "/api/matches/{match_id}/finalize")
    assert any(dependency.call.__name__ == "require_admin"
               for dependency in route.dependant.dependencies)
