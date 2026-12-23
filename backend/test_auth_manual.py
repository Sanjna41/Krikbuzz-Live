
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import app
from app.database import SessionLocal
from app.models import User
from app.auth import decode_access_token

client = TestClient(app)

email = "krikbuzz_test@example.com"
password = "TestPassword123!"

# Clean up an earlier test account, if present.
with SessionLocal() as db:
    old_user = db.scalar(select(User).where(User.email == email))
    if old_user:
        db.delete(old_user)
        db.commit()

# 1. Test signup
signup_response = client.post(
    "/api/auth/signup",
    json={
        "name": "Krikbuzz Test",
        "email": email,
        "password": password,
    },
)

print("Signup status:", signup_response.status_code)
assert signup_response.status_code == 201, signup_response.text

signup_data = signup_response.json()
assert signup_data["user"]["role"] == "fan"
assert signup_data["user"]["email"] == email
assert signup_data["token"]

print("Signup successful")

# 2. Verify password is hashed in database
with SessionLocal() as db:
    user = db.scalar(select(User).where(User.email == email))
    assert user.password_hash != password
    print("Password hashing verified")

# 3. Test login
login_response = client.post(
    "/api/auth/login",
    json={"email": email, "password": password},
)

print("Login status:", login_response.status_code)
assert login_response.status_code == 200, login_response.text

login_data = login_response.json()
assert login_data["token"]

# 4. Verify JWT
payload = decode_access_token(login_data["token"])
assert payload["sub"] == str(login_data["user"]["id"])

print("Login successful")
print("JWT verification successful")

# 5. Test incorrect password
wrong_response = client.post(
    "/api/auth/login",
    json={"email": email, "password": "WrongPassword123!"},
)

assert wrong_response.status_code == 401
print("Incorrect password rejected")

print("\nAll authentication tests passed!")

