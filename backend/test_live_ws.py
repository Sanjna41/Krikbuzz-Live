import asyncio
import json
import httpx
import websockets

BASE_URL = "http://127.0.0.1:8000"

async def main():
    email = input("Enter your registered email: ").strip()
    password = input("Enter your password: ")

    async with httpx.AsyncClient(base_url=BASE_URL) as client:
        response = await client.post(
            "/api/auth/login",
            json={"email": email, "password": password},
        )
        response.raise_for_status()
        token = response.json()["token"]

    uri = "ws://127.0.0.1:8000/ws?matchId=demo&since=0"

    async with websockets.connect(uri) as ws:
        await ws.send(json.dumps({
            "type": "auth",
            "token": token,
        }))

        ready = json.loads(await ws.recv())
        print("Connection:", ready)

        for _ in range(6):
            event = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
            print("Live event:", event)

asyncio.run(main())
