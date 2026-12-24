import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.auth import create_access_token
from app.database import Base, get_db
from app.main import app
from app.models import Match, User
from app.prediction_models import OverResult, Prediction
from app.simulation import Delivery, append_delivery


@pytest.fixture
def prediction_store():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to a disposable PostgreSQL database")
    root = create_engine(url)
    schema = "test_predictions_" + uuid4().hex
    with root.begin() as conn:
        conn.execute(CreateSchema(schema))
    engine = root.execution_options(schema_translate_map={None: schema})
    sessions = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    try:
        Base.metadata.create_all(engine)
        with sessions.begin() as db:
            db.add(Match(id="demo", team_a="A", team_b="B", status="scheduled",
                         is_demo=True, simulation_enabled=True))
            users = [User(name=f"Fan {i}", email=f"fan{i}@example.test",
                          password_hash="test-fixture", role="fan") for i in range(4)]
            db.add_all(users)
            db.flush()
            tokens = [create_access_token(user.id) for user in users]

        def override_db():
            with sessions() as db:
                yield db

        app.dependency_overrides[get_db] = override_db
        with TestClient(app) as client:
            yield client, sessions, [{"Authorization": f"Bearer {token}"} for token in tokens]
    finally:
        app.dependency_overrides.pop(get_db, None)
        with root.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        root.dispose()


def send(client, headers, bucket="0-5", innings=1, over=0):
    return client.post("/api/matches/demo/predictions", headers=headers,
                       json={"innings": innings, "over": over, "bucket": bucket})


def deliver(sessions, deliveries):
    with sessions.begin() as db:
        for delivery in deliveries:
            append_delivery(db, "demo", delivery)


def test_submission_validation_and_locking(prediction_store):
    client, sessions, headers = prediction_store
    assert client.get("/api/matches/demo/prediction-options").json()["target"] == {"innings": 1, "over": 0}
    assert send(client, {}).status_code in (401, 403)
    assert send(client, headers[0], "bad").status_code == 422
    assert send(client, headers[0]).status_code == 201
    assert send(client, headers[0]).status_code == 409
    # A wide starts the over even though it does not count as a legal ball.
    deliver(sessions, [Delivery(extras=1, extra_type="wide")])
    assert send(client, headers[1]).status_code == 409
    assert client.get("/api/matches/demo/prediction-options").json()["target"] == {"innings": 1, "over": 1}
    assert send(client, headers[1], over=1).status_code == 201
    assert len(client.get("/api/matches/demo/predictions/me", headers=headers[1]).json()) == 1


def test_scoring_results_and_ranking_are_idempotent(prediction_store):
    client, sessions, headers = prediction_store
    for header, bucket in zip(headers, ("0-5", "6-10", "11+", "0-5")):
        assert send(client, header, bucket).status_code == 201
    deliver(sessions, [Delivery(runs_off_bat=1), Delivery(runs_off_bat=1)] + [Delivery()] * 4)
    for _ in range(2):
        result = client.get("/api/matches/demo/prediction-results").json()
        assert result == [{"innings": 1, "over": 0, "runs": 2, "bucket": "0-5"}]
    board = client.get("/api/matches/demo/leaderboard").json()
    assert [(r["rank"], r["total_points"], r["correct_predictions"]) for r in board] == [
        (1, 10, 1), (1, 10, 1), (3, 3, 0), (4, 0, 0)]
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(OverResult)) == 1
        assert db.scalar(select(func.count()).select_from(Prediction).where(Prediction.status == "scored")) == 4


def test_innings_end_voids_unplayed_over(prediction_store):
    client, sessions, headers = prediction_store
    deliver(sessions, [Delivery(wicket_type="caught")])
    assert send(client, headers[0], over=1).status_code == 201
    deliver(sessions, [Delivery(extras=1, extra_type="wide", wicket_type="stumped")] * 9)
    mine = client.get("/api/matches/demo/predictions/me", headers=headers[0]).json()
    assert mine[0]["status"] == "void"
    assert client.get("/api/matches/demo/prediction-options").json()["target"] == {"innings": 2, "over": 0}
    assert send(client, headers[1], innings=2, over=0).status_code == 201


def test_concurrent_duplicate_submissions(prediction_store):
    client, sessions, headers = prediction_store
    barrier = Barrier(8)

    def submit(_):
        barrier.wait(timeout=10)
        return send(client, headers[0]).status_code

    with ThreadPoolExecutor(max_workers=8) as pool:
        statuses = list(pool.map(submit, range(8)))
    assert statuses.count(201) == 1
    assert statuses.count(409) == 7
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(Prediction)) == 1


def test_submission_cannot_race_the_first_delivery(prediction_store):
    client, sessions, headers = prediction_store
    started = Event()

    def submit():
        started.set()
        return send(client, headers[0]).status_code

    with ThreadPoolExecutor(max_workers=1) as pool:
        with sessions() as db:
            append_delivery(db, "demo", Delivery(extras=1, extra_type="wide"))
            future = pool.submit(submit)
            assert started.wait(timeout=10)
            db.commit()
        assert future.result(timeout=10) == 409
