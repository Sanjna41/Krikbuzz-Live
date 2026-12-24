"""Ordered live delivery backed by committed PostgreSQL ball records."""
import asyncio
from dataclasses import dataclass, field
import logging

import anyio
from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect
from sqlalchemy import func, select

import jwt
from app.auth import decode_access_token

from app.ball_models import Ball
from app.ball_routes import BallResponse
from app.database import SessionLocal
from app.models import Match, User

log = logging.getLogger(__name__)
router = APIRouter()
POLL_SECONDS = 0.25
BATCH_SIZE = 256
QUEUE_SIZE = 256


class BallStore:
    """Each read uses a fresh session and sees only committed deliveries."""

    def exists(self, match_id: str) -> bool:
        with SessionLocal() as db:
            return db.get(Match, match_id) is not None

    def latest(self, match_id: str) -> int:
        with SessionLocal() as db:
            return db.scalar(select(func.coalesce(func.max(Ball.seq), 0))
                             .where(Ball.match_id == match_id))

    def fetch(self, match_id: str, after: int, through: int | None = None) -> list[dict]:
        stmt = select(Ball).where(Ball.match_id == match_id, Ball.seq > after)
        if through is not None:
            stmt = stmt.where(Ball.seq <= through)
        stmt = stmt.order_by(Ball.seq).limit(BATCH_SIZE)
        with SessionLocal() as db:
            return [
                {"type": "ball", **BallResponse.model_validate(ball).model_dump(mode="json")}
                for ball in db.scalars(stmt)
            ]


@dataclass
class Hub:
    match_id: str
    ready: asyncio.Future
    subscribers: set = field(default_factory=set)
    task: asyncio.Task | None = None


class LiveManager:
    def __init__(self, store: BallStore):
        self.store = store
        self.hubs: dict[str, Hub] = {}

    def register(self, match_id: str):
        # All registry changes occur on the event loop, without an intervening await.
        hub = self.hubs.get(match_id)
        if hub is None:
            hub = Hub(match_id, asyncio.get_running_loop().create_future())
            self.hubs[match_id] = hub
            hub.task = asyncio.create_task(self._poll(hub))
        queue = asyncio.Queue(maxsize=QUEUE_SIZE)
        hub.subscribers.add(queue)
        return hub, queue

    def unregister(self, hub: Hub, queue: asyncio.Queue):
        hub.subscribers.discard(queue)
        if not hub.subscribers:
            if self.hubs.get(hub.match_id) is hub:
                del self.hubs[hub.match_id]
            if hub.task is not None:
                hub.task.cancel()
                return hub.task
        return None

    async def _poll(self, hub: Hub):
        try:
            cursor = await asyncio.to_thread(self.store.latest, hub.match_id)
            hub.ready.set_result(None)
        except Exception as exc:
            if not hub.ready.done():
                hub.ready.set_exception(exc)
            return
        while True:
            try:
                events = await asyncio.to_thread(self.store.fetch, hub.match_id, cursor)
                for event in events:
                    cursor = event["seq"]
                    for queue in hub.subscribers:
                        if queue.full():
                            # Signal a database catch-up instead of dropping deliveries.
                            while not queue.empty():
                                queue.get_nowait()
                            queue.put_nowait(None)
                        if not queue.full():
                            queue.put_nowait(event)
                if len(events) == BATCH_SIZE:
                    continue
            except Exception:
                log.exception("Live polling failed for match %s", hub.match_id)
            await asyncio.sleep(POLL_SECONDS)


manager = LiveManager(BallStore())


async def send_replay(websocket: WebSocket, match_id: str, last: int, cutoff: int) -> int:
    while last < cutoff:
        events = await asyncio.to_thread(manager.store.fetch, match_id, last, cutoff)
        if not events:
            raise RuntimeError("Stored delivery sequence is incomplete")
        for event in events:
            if event["seq"] != last + 1:
                raise RuntimeError("Stored delivery sequence is incomplete")
            await websocket.send_json(event)
            last = event["seq"]
    return last


async def stream(websocket: WebSocket, match_id: str, queue: asyncio.Queue, since: int, cutoff: int):
    last = await send_replay(websocket, match_id, since, cutoff)
    while True:
        event = await queue.get()
        if event is None:
            latest = await asyncio.to_thread(manager.store.latest, match_id)
            last = await send_replay(websocket, match_id, last, latest)
        elif event["seq"] > last:
            if event["seq"] != last + 1:
                last = await send_replay(websocket, match_id, last, event["seq"])
            else:
                await websocket.send_json(event)
                last = event["seq"]


async def watch_disconnect(websocket: WebSocket):
    while True:
        message = await websocket.receive()
        if message["type"] == "websocket.disconnect":
            return



async def authenticate_websocket(websocket: WebSocket) -> bool:
    """Allow public viewing; validate tokens when provided."""

    try:
        message = await asyncio.wait_for(
            websocket.receive_json(),
            timeout=8,
        )
    except (asyncio.TimeoutError, ValueError, WebSocketDisconnect):
        return False

    if not isinstance(message, dict):
        return False

    if message.get("type") != "auth":
        return False

    token = message.get("token")

    if token is None:
        return True

    if not isinstance(token, str) or not token:
        return False

    try:
        payload = decode_access_token(token)
        user_id = int(payload["sub"])

        if user_id <= 0:
            return False

    except (
        jwt.InvalidTokenError,
        KeyError,
        ValueError,
        TypeError,
    ):
        return False

    def user_exists():
        with SessionLocal() as db:
            return db.get(User, user_id) is not None

    return await asyncio.to_thread(user_exists)

@router.websocket("/ws")
async def websocket_balls(
    websocket: WebSocket,
    match_id: str = Query(alias="matchId"),
    since: int = Query(default=0, ge=0),
):
    await websocket.accept()
    hub = queue = None
    tasks = []

    try:
        if not await asyncio.to_thread(manager.store.exists, match_id):
            await websocket.close(code=1008, reason="Match not found")
            return

        # Authenticate before registering or sending any ball data.
        if not await authenticate_websocket(websocket):
            await websocket.close(
                code=1008,
                reason="Authentication failed",
            )
            return


        hub, queue = manager.register(match_id)

        await asyncio.shield(hub.ready)
        cutoff = await asyncio.to_thread(manager.store.latest, match_id)

        if since > cutoff:
            await websocket.close(
                code=1008,
                reason="Sequence is ahead of the match",
            )
            return
        await websocket.send_json({"type": "ready"})

        tasks = [
            asyncio.create_task(
                stream(websocket, match_id, queue, since, cutoff)
            ),
            asyncio.create_task(watch_disconnect(websocket)),
        ]

        done, _ = await asyncio.wait(
            tasks,
            return_when=asyncio.FIRST_COMPLETED,
        )

        for task in done:
            task.result()

    except WebSocketDisconnect:
        pass

    except Exception:
        log.exception("WebSocket stream failed for match %s", match_id)
        try:
            await websocket.close(code=1011)
        except RuntimeError:
            pass

    finally:
        poll_task = None

        if hub is not None and queue is not None:
            poll_task = manager.unregister(hub, queue)

        for task in tasks:
            task.cancel()

        pending = [
            *tasks,
            *([poll_task] if poll_task is not None else []),
        ]

        if pending:
            with anyio.CancelScope(shield=True):
                await asyncio.gather(*pending, return_exceptions=True)
