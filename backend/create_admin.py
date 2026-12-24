
from getpass import getpass

from sqlalchemy import select

from app.database import SessionLocal
from app.models import User
from app.security import hash_password


def main():
    name = input("Admin name: ").strip()
    email = input("Admin email: ").strip().lower()
    password = getpass("Admin password: ")
    confirm = getpass("Confirm password: ")

    if not name or not email or len(password) < 12:
        print("Name and email are required; password must be at least 12 characters.")
        return

    if password != confirm:
        print("Passwords do not match.")
        return

    with SessionLocal() as db:
        existing = db.scalar(select(User).where(User.email == email))

        if existing:
            print("This email is already registered. Choose a new email.")
            return

        admin = User(
            name=name,
            email=email,
            password_hash=hash_password(password),
            role="admin",
        )

        db.add(admin)
        db.commit()

    print("Admin account created successfully.")


if __name__ == "__main__":
    main()
