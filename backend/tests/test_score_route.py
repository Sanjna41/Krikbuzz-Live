from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.ball_models import Ball
from app.database import Base, get_db
from app.main import app
from app.models import Match
from app.simulation import Delivery, append_delivery


def test_latest_score_snapshot():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    with sessions.begin() as db:
        db.add(Match(id="demo", team_a="A", team_b="B", status="scheduled",
                     is_demo=True, simulation_enabled=True))

    def override_db():
        with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    try:
        with TestClient(app) as client:
            assert client.get("/api/matches/demo/score").json() == {"ball": None}
            assert client.get("/api/matches/missing/score").status_code == 404
            with sessions.begin() as db:
                append_delivery(db, "demo", Delivery(runs_off_bat=4))
                append_delivery(db, "demo", Delivery(extras=1, extra_type="wide"))
                append_delivery(db, "demo", Delivery(runs_off_bat=1))
            ball = client.get("/api/matches/demo/score").json()["ball"]
            assert (ball["seq"], ball["innings_runs"], ball["overs"]) == (3, 6, "0.2")
            page = client.get("/api/matches/demo/history?limit=2").json()
            assert [b["seq"] for b in page["balls"]] == [2, 3]
            assert page["has_older"]
            older = client.get("/api/matches/demo/history?before=2&limit=2").json()
            assert [b["seq"] for b in older["balls"]] == [1]
            assert not older["has_older"]
            assert client.get("/api/matches/missing/history").status_code == 404
            assert client.get("/api/matches/demo/history?limit=0").status_code == 422
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()
