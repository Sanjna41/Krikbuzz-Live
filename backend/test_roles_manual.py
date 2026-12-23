from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import app
from app.database import SessionLocal
from app.models import User
from app.auth import create_access_token
from app.security import hash_password


def test_simulation_access_roles():
    client = TestClient(app)

    fan_email = "krikbuzz_temp_fan@example.com"
    admin_email = "krikbuzz_temp_admin@example.com"

    db = SessionLocal()

    try:
        # Remove old temporary accounts if they exist.
        for email in [fan_email, admin_email]:
            old_user = db.scalar(
                select(User).where(User.email == email)
            )
            if old_user:
                db.delete(old_user)

        db.commit()

        # Create temporary fan and admin accounts.
        fan = User(
            name="Temporary Fan",
            email=fan_email,
            password_hash=hash_password("FanTest@2026"),
            role="fan",
        )

        admin = User(
            name="Temporary Admin",
            email=admin_email,
            password_hash=hash_password("AdminTest@2026"),
            role="admin",
        )

        db.add_all([fan, admin])
        db.commit()

        db.refresh(fan)
        db.refresh(admin)

        fan_token = create_access_token(fan.id)
        admin_token = create_access_token(admin.id)

        # 1. No token must be rejected.
        response = client.post(
            "/api/matches/demo/simulate",
            json={"action": "start"},
        )
        assert response.status_code == 401
        print("Unauthenticated access blocked")

        # 2. Fan must not control simulation.
        response = client.post(
            "/api/matches/demo/simulate",
            json={"action": "start"},
            headers={"Authorization": f"Bearer {fan_token}"},
        )
        assert response.status_code == 403
        print("Fan access blocked")

        # 3. Admin can access simulation endpoint.
        response = client.post(
            "/api/matches/demo/simulate",
            json={"action": "start"},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert response.status_code == 200
        print("Admin access granted")

        print("All simulation authorization tests passed!")

    finally:
        # Always remove temporary accounts.
        for email in [fan_email, admin_email]:
            user = db.scalar(
                select(User).where(User.email == email)
            )
            if user:
                db.delete(user)

        db.commit()
        db.close()

        print("Temporary accounts cleaned up")