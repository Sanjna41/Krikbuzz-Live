from fastapi.testclient import TestClient

from app.main import app


def test_health():
    with TestClient(app) as client:
        response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_matches_include_seeded_demo():
    # Requires the PostgreSQL database to be migrated first.
    with TestClient(app) as client:
        response = client.get("/api/matches")
    assert response.status_code == 200
    assert any(match["id"] == "demo" and match["is_demo"] for match in response.json())
