"""Leased transactional outbox relay. Duplicate notifications are harmless hints."""
import asyncio
from datetime import timedelta
import logging
from uuid import uuid4

from sqlalchemy import and_, func, or_, select, update

from app.database import SessionLocal
from app.event_outbox_models import RealtimeOutbox as Outbox

log = logging.getLogger(__name__)
LEASE_SECONDS = 15


def claim():
    with SessionLocal.begin() as db:
        now = func.clock_timestamp()
        row = db.scalar(select(Outbox).where(
            Outbox.published_at.is_(None), Outbox.next_attempt_at <= now,
            or_(Outbox.lease_until.is_(None), Outbox.lease_until <= now),
        ).order_by(Outbox.id).with_for_update(skip_locked=True).limit(1))
        if row is None:
            return None
        token = str(uuid4())
        row.lease_token = token
        row.lease_until = db.scalar(select(now)) + timedelta(seconds=LEASE_SECONDS)
        row.attempts += 1
        return row.id, token, row.kind, row.match_id, row.source_id, row.attempts


def finish(row_id, token, attempts, success):
    with SessionLocal.begin() as db:
        now = func.clock_timestamp()
        values = {"lease_token": None, "lease_until": None}
        if success:
            values["published_at"] = now
        else:
            values["next_attempt_at"] = now + timedelta(seconds=min(60, 2 ** min(attempts, 6)))
        result = db.execute(update(Outbox).where(
            Outbox.id == row_id, Outbox.lease_token == token,
            Outbox.lease_until > now, Outbox.published_at.is_(None),
        ).values(**values))
        return result.rowcount == 1


async def relay(bus):
    while True:
        try:
            item = await asyncio.to_thread(claim)
            if item is None:
                await asyncio.sleep(0.25)
                continue
            row_id, token, kind, match_id, source_id, attempts = item
            try:
                await asyncio.wait_for(bus.publish(kind, match_id, source_id), timeout=5)
            except asyncio.CancelledError:
                raise
            except Exception:
                await asyncio.to_thread(finish, row_id, token, attempts, False)
                await asyncio.sleep(0.25)
                continue
            if not await asyncio.to_thread(finish, row_id, token, attempts, True):
                log.info("Outbox lease expired before acknowledgement")
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Outbox relay failed")
            await asyncio.sleep(1)
