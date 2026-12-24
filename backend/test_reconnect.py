import asyncio
import json
import httpx
import websockets

BASE_URL = "http://127.0.0.1:8000"

async def main():
    email = input("Registered email: ").strip()
    password = input("Password: ")

    async with httpx.AsyncClient(base_url=BASE_URL) as client:
        response = await client.post(
            "/api/auth/login",
            json={"email": email, "password": password},
        )
        response.raise_for_status()
        token = response.json()["token"]

    async with websockets.connect(
        "ws://127.0.0.1:8000/ws?matchId=demo&since=0"
    ) as ws:
        await ws.send(json.dumps({"type": "auth", "token": token}))
        await ws.recv()

        last = None
        for _ in range(3):
            event = json.loads(await ws.recv())
            last = event["seq"]
            print("Received:", last)

    print("\nDisconnected. Waiting for new balls...")
    await asyncio.sleep(6)

    uri = f"ws://127.0.0.1:8000/ws?matchId=demo&since={last}"

    async with websockets.connect(uri) as ws:
        await ws.send(json.dumps({"type": "auth", "token": token}))
        print("\nReconnect:", json.loads(await ws.recv()))

        for _ in range(4):
            event = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
            print("Replayed/live ball:", event["seq"])

asyncio.run(main())
