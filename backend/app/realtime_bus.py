"""Redis notifications are wake-up hints. PostgreSQL remains authoritative."""
import asyncio
import json
import logging

from redis.asyncio import Redis

from app.config import get_settings

log = logging.getLogger(__name__)


class RealtimeBus:
    def __init__(self, wake):
        settings = get_settings()
        self.channel = settings.redis_channel
        self.url = settings.redis_url
        self.client = None
        self.task = None
        self.wake = wake

    async def start(self):
        if not self.url or not self.url.get_secret_value():
            log.info("Redis not configured; PostgreSQL polling remains active")
            return
        self.client = Redis.from_url(self.url.get_secret_value(), socket_connect_timeout=3,
                                     socket_timeout=5, decode_responses=True)
        self.task = asyncio.create_task(self.listen())

    async def listen(self):
        delay = 0.5
        while True:
            try:
                async with self.client.pubsub() as sub:
                    await sub.subscribe(self.channel)
                    self.wake(None)
                    delay = 0.5
                    while True:
                        message = await sub.get_message(ignore_subscribe_messages=True, timeout=1)
                        if message and message.get("type") == "message":
                            try:
                                event = json.loads(message["data"])
                                if isinstance(event, dict) and isinstance(event.get("match_id"), str):
                                    self.wake(event["match_id"])
                            except (ValueError, TypeError):
                                log.warning("Ignoring malformed Redis notification")
            except asyncio.CancelledError:
                raise
            except Exception:
                # Connection exceptions can contain URLs; never log credentials.
                log.warning("Redis subscription unavailable; PostgreSQL polling continues")
                await asyncio.sleep(delay)
                delay = min(delay * 2, 10)

    async def publish(self, kind: str, match_id: str, source_id: int):
        if self.client is None:
            raise RuntimeError("Redis is not configured")
        await self.client.publish(self.channel, json.dumps({
            "kind": kind, "match_id": match_id, "source_id": source_id,
        }))

    async def stop(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        if self.client:
            await self.client.aclose()
