"""Ordered live delivery backed by committed PostgreSQL ball records."""
import os
import asyncio
from dataclasses import dataclass, field
import logging

import anyio
import jwt
from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect
from sqlalchemy import func, select


from app.auth import decode_access_token
from app.ball_models import Ball
from app.ball_routes import BallResponse
from app.database import SessionLocal
from app.models import Match, User
from app.community_models import ChatMessage
from app.community_routes import ChatResponse

log = logging.getLogger(__name__)
router = APIRouter()
POLL_SECONDS = 0.25
BATCH_SIZE = 256
QUEUE_SIZE = 256
AUTH_TIMEOUT_SECONDS = 8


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

    def latest_chat(self, match_id: str) -> int:
        with SessionLocal() as db:
            return db.scalar(select(func.coalesce(func.max(ChatMessage.id), 0))
                             .where(ChatMessage.match_id == match_id))

    def fetch_chat(self, match_id: str, after: int, through: int | None = None) -> list[dict]:
        stmt = select(ChatMessage).where(ChatMessage.match_id == match_id, ChatMessage.id > after)
        if through is not None:
            stmt = stmt.where(ChatMessage.id <= through)
        with SessionLocal() as db:
            return [{"type": "chat", "match_id": match_id,
                     "message": ChatResponse.model_validate(row).model_dump(mode="json")}
                    for row in db.scalars(stmt.order_by(ChatMessage.id).limit(BATCH_SIZE))]


@dataclass
class Hub:
    match_id: str
    ready: asyncio.Future
    subscribers: set = field(default_factory=set)
    chat_subscribers: set = field(default_factory=set)
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task | None = None


class LiveManager:
    def __init__(self, store: BallStore):
        self.store = store
        self.hubs: dict[str, Hub] = {}

    def wake(self, match_id: str | None):
        for hub in self.hubs.values():
            if match_id is None or hub.match_id == match_id:
                hub.wake.set()

    def register(self, match_id: str, chat: bool = False):
        # All registry changes occur on the event loop, without an intervening await.
        hub = self.hubs.get(match_id)
        if hub is None:
            hub = Hub(match_id, asyncio.get_running_loop().create_future())
            self.hubs[match_id] = hub
            hub.task = asyncio.create_task(self._poll(hub))
        queue = asyncio.Queue(maxsize=QUEUE_SIZE)
        hub.subscribers.add(queue)
        if chat:
            hub.chat_subscribers.add(queue)
        return hub, queue

    def unregister(self, hub: Hub, queue: asyncio.Queue):
        hub.subscribers.discard(queue)
        hub.chat_subscribers.discard(queue)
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
            chat_cursor = await asyncio.to_thread(self.store.latest_chat, hub.match_id)
            hub.ready.set_result(None)
        except Exception as exc:
            if not hub.ready.done():
                hub.ready.set_exception(exc)
            return
        while True:
            hub.wake.clear()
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
                more_chat = False
                if hub.chat_subscribers:
                    chats = await asyncio.to_thread(self.store.fetch_chat, hub.match_id, chat_cursor)
                    for event in chats:
                        chat_cursor = event["message"]["id"]
                        for queue in hub.chat_subscribers:
                            if queue.full():
                                while not queue.empty():
                                    queue.get_nowait()
                                queue.put_nowait(None)
                            if not queue.full():
                                queue.put_nowait(event)
                    more_chat = len(chats) == BATCH_SIZE
                if len(events) == BATCH_SIZE or more_chat:
                    continue
            except Exception:
                log.exception("Live polling failed for match %s", hub.match_id)
            try:
                await asyncio.wait_for(hub.wake.wait(), timeout=POLL_SECONDS)
            except asyncio.TimeoutError:
                pass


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


async def send_chat_replay(websocket, match_id, last, cutoff):
    while last < cutoff:
        events = await asyncio.to_thread(manager.store.fetch_chat, match_id, last, cutoff)
        if not events:
            break
        for event in events:
            await websocket.send_json(event)
            last = event["message"]["id"]
    return last


async def stream(websocket: WebSocket, match_id: str, queue: asyncio.Queue, since: int, cutoff: int,
                 chat_last: int | None = None):
    last = await send_replay(websocket, match_id, since, cutoff)
    while True:
        event = await queue.get()
        if event is None:
            latest = await asyncio.to_thread(manager.store.latest, match_id)
            last = await send_replay(websocket, match_id, last, latest)
            if chat_last is not None:
                latest_chat = await asyncio.to_thread(manager.store.latest_chat, match_id)
                chat_last = await send_chat_replay(websocket, match_id, chat_last, latest_chat)
        elif event["type"] == "chat":
            if chat_last is not None and event["message"]["id"] > chat_last:
                chat_last = await send_chat_replay(websocket, match_id, chat_last, event["message"]["id"])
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



def valid_websocket_token(token: str) -> bool:
    """Validate a supplied access token and confirm its user still exists."""
    if not isinstance(token, str) or not token or len(token) > 8192 or token.strip() != token:
        return False
    try:
        payload = decode_access_token(token)
        subject = payload.get("sub")
        if (type(payload.get("exp")) is not int or not isinstance(subject, str)
                or not subject.isascii() or not subject.isdecimal() or len(subject) > 10):
            return False
        user_id = int(subject)
        if not 0 < user_id <= 2147483647:
            return False
    except (jwt.InvalidTokenError, KeyError, ValueError, TypeError, OverflowError):
        return False
    with SessionLocal() as db:
        return db.get(User, user_id) is not None


async def authenticate_websocket(websocket: WebSocket) -> bool:
    try:
        message = await asyncio.wait_for(websocket.receive_json(), timeout=AUTH_TIMEOUT_SECONDS)
    except (asyncio.TimeoutError, ValueError, TypeError, KeyError):
        return False
    if not isinstance(message, dict) or message.get("type") != "auth":
        return False
    if set(message) - {"type", "token"}:
        return False
    if "token" not in message:
        return True
    return await asyncio.to_thread(valid_websocket_token, message["token"])


def is_allowed_websocket_origin(origin: str | None) -> bool:
    if origin is None:
        return True

    raw_origins = os.getenv(
        "CORS_ALLOWED_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173",
    )

    allowed_origins = {
        item.strip().rstrip("/")
        for item in raw_origins.split(",")
        if item.strip()
    }

    return origin.rstrip("/") in allowed_origins


@router.websocket("/ws")
async def websocket_balls(
    websocket: WebSocket,
    match_id: str = Query(alias="matchId"),
    since: int = Query(default=0, ge=0),
):
    origin = websocket.headers.get("origin")

    if not is_allowed_websocket_origin(origin):
        await websocket.close(
            code=1008,
            reason="Origin not allowed",
        )
        return
    protocols = websocket.scope.get("subprotocols", [])
    chat = "krikbuzz.chat.v1" in protocols
    await websocket.accept(subprotocol="krikbuzz.chat.v1" if chat else None)
    hub = queue = None
    tasks = []

    try:
        if not await asyncio.to_thread(manager.store.exists, match_id):
            await websocket.close(code=1008, reason="Match not found")
            return

        if not await authenticate_websocket(websocket):
            await websocket.close(code=1008, reason="Authentication failed")
            return

        hub, queue = manager.register(match_id, chat=chat)

        await asyncio.shield(hub.ready)
        cutoff = await asyncio.to_thread(manager.store.latest, match_id)
        chat_cutoff = await asyncio.to_thread(manager.store.latest_chat, match_id) if chat else None

        if since > cutoff:
            await websocket.close(
                code=1008,
                reason="Sequence is ahead of the match",
            )
            return
        await websocket.send_json({"type": "ready"})

        tasks = [
            asyncio.create_task(
                stream(websocket, match_id, queue, since, cutoff, chat_cutoff)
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
