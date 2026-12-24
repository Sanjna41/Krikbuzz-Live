
from getpass import getpass

import httpx


BASE_URL = "http://127.0.0.1:8000"


def main():
    email = input("Admin email: ").strip().lower()
    password = getpass("Admin password: ")

    with httpx.Client(base_url=BASE_URL, timeout=10) as client:
        login = client.post(
            "/api/auth/login",
            json={"email": email, "password": password},
        )

        if login.status_code != 200:
            print("Login failed:", login.status_code, login.text)
            return

        token = login.json()["token"]

        response = client.post(
            "/api/matches/demo/simulate",
            json={"action": "start"},
            headers={"Authorization": f"Bearer {token}"},
        )

        if response.is_success:
            print("Demo simulation enabled successfully!")
            print(response.json())
        else:
            print("Could not start simulation:")
            print(response.status_code, response.text)


if __name__ == "__main__":
    main()

