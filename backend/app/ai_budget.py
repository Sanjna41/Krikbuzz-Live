"""Shared PostgreSQL request reservations for Gemini. Reservations are never refunded."""
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import random

from fastapi import HTTPException
from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert

from app.ai_budget_models import GeminiBudgetState, GeminiReservation
from app.database import SessionLocal


class BudgetDeferred(HTTPException):
    def __init__(self, retry_at: datetime):
        super().__init__(503, "AI service is unavailable")
        self.retry_at = retry_at


def _locked_state(db):
    db.execute(insert(GeminiBudgetState).values(id=1, throttle_count=0).on_conflict_do_nothing())
    return db.scalar(select(GeminiBudgetState).where(GeminiBudgetState.id == 1).with_for_update())


def _now(db):
    return db.scalar(select(func.clock_timestamp())).astimezone(timezone.utc)


def reserve_request(kind, settings, sessions=SessionLocal):
    """Return a retry time on refusal, or None after committing a reservation."""
    if kind not in ("commentary", "summary", "interactive", "ask"):
        raise ValueError("Unknown request kind")
    with sessions.begin() as db:
        state = _locked_state(db)
        now = _now(db)
        # Gemini daily quotas reset at midnight Pacific, including DST transitions.
        day, tomorrow = db.execute(text("""
            SELECT d AT TIME ZONE 'America/Los_Angeles',
                   (d + interval '1 day') AT TIME ZONE 'America/Los_Angeles'
            FROM (SELECT date_trunc('day', CAST(:now AS timestamptz)
                AT TIME ZONE 'America/Los_Angeles') AS d) AS bounds
        """), {"now": now}).one()
        day, tomorrow = day.astimezone(timezone.utc), tomorrow.astimezone(timezone.utc)
        if state.cooldown_until and state.cooldown_until > now:
            return state.cooldown_until
        total = db.scalar(select(func.count()).select_from(GeminiReservation)
                          .where(GeminiReservation.created_at >= day))
        if total >= settings.gemini_daily_request_budget:
            return tomorrow
        # Keep part of the daily allowance available specifically for Ask.
        if kind != "ask":
            non_ask = db.scalar(select(func.count()).select_from(GeminiReservation).where(
                GeminiReservation.created_at >= day, GeminiReservation.kind != "ask"))
            if non_ask >= max(0, settings.gemini_daily_request_budget - settings.gemini_ask_reserved_requests):
                return tomorrow
        if kind == "commentary":
            commentary = db.scalar(select(func.count()).select_from(GeminiReservation).where(
                GeminiReservation.created_at >= day, GeminiReservation.kind == "commentary"))
            if commentary >= settings.gemini_commentary_daily_budget:
                return tomorrow
        if kind == "summary":
            summaries = db.scalar(select(func.count()).select_from(GeminiReservation).where(
                GeminiReservation.created_at >= day, GeminiReservation.kind == "summary"))
            if summaries >= settings.gemini_summary_daily_budget:
                return tomorrow
        recent = db.scalar(select(func.count()).select_from(GeminiReservation)
                           .where(GeminiReservation.created_at > now - timedelta(seconds=60)))
        if recent >= settings.gemini_requests_per_minute:
            return now + timedelta(seconds=60)
        db.execute(delete(GeminiReservation).where(GeminiReservation.created_at < day - timedelta(days=2)))
        db.add(GeminiReservation(kind=kind, created_at=now))
    return None


def _retry_delay(value, now):
    if not value:
        return None
    try:
        if value.strip().isdigit():
            delay = int(value.strip())
            # Reject unreasonable values before constructing a timedelta.
            return delay if 0 < delay <= 604800 else None
        date = parsedate_to_datetime(value)
        if date.tzinfo is None:
            return None
        delay = (date.astimezone(timezone.utc) - now).total_seconds()
        return delay if 0 < delay <= 604800 else None
    except (ValueError, TypeError, OverflowError):
        return None


def record_throttle(settings, retry_after=None, sessions=SessionLocal):
    with sessions.begin() as db:
        state = _locked_state(db)
        now = _now(db)
        if not state.last_throttle_at or now - state.last_throttle_at > timedelta(seconds=settings.gemini_backoff_max_seconds):
            state.throttle_count = 0
        state.throttle_count += 1
        state.last_throttle_at = now
        delay = _retry_delay(retry_after, now)
        if delay is None:
            exponent = min(state.throttle_count - 1, 20)
            delay = min(settings.gemini_backoff_max_seconds,
                        settings.gemini_backoff_base_seconds * 2 ** exponent * random.uniform(1, 1.2))
        until = now + timedelta(seconds=delay)
        state.cooldown_until = max(state.cooldown_until or until, until)
        return state.cooldown_until
