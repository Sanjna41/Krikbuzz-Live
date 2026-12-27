"""Cached, read-only proxy for the public SportScore cricket endpoints."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
import re
from threading import Event, Lock
from time import monotonic
from typing import Any, Callable

import httpx
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse


router = APIRouter(prefix="/api/cricket", tags=["cricket-provider"])
SPORTSCORE_BASE = "https://sportscore.com/api/v1"
LIVE_TTL = 60
FIXTURE_TTL = 300
DETAIL_TTL = 30
STALE_LIMITS = {"live": 300, "fixtures": 6 * 60 * 60, "match": 15 * 60}
TIMEOUT = httpx.Timeout(12.0, connect=5.0)


@dataclass
class CacheEntry:
    payload: Any
    fetched_at: datetime
    expires_at: float


_cache: dict[str, CacheEntry] = {}
_inflight: dict[str, Event] = {}
_failures: dict[str, tuple[float, int, str | None]] = {}
_cache_lock = Lock()


class ProviderResponseError(Exception):
    def __init__(self, status_code: int, retry_after: str | None = None):
        self.status_code = status_code
        self.retry_after = retry_after if retry_after and retry_after.isdigit() and int(retry_after) <= 3600 else None


def clear_sportscore_cache() -> None:
    """Reset only process-local provider cache (used by isolated tests)."""
    with _cache_lock:
        _cache.clear()
        _failures.clear()
        for event in _inflight.values():
            event.set()
        _inflight.clear()


def _provider_json(url: str, params: dict[str, str] | None = None) -> Any:
    response = httpx.get(url, params=params, headers={"Accept": "application/json"}, timeout=TIMEOUT)
    if response.status_code >= 400:
        raise ProviderResponseError(response.status_code, response.headers.get("Retry-After"))
    return response.json()


def _cached_json(key: str, category: str, ttl: int, fetch: Callable[[], Any]) -> JSONResponse:
    """Cache per endpoint, coalesce concurrent misses, and serve bounded stale data."""
    while True:
        with _cache_lock:
            now = monotonic()
            entry = _cache.get(key)
            if entry and now < entry.expires_at:
                return _json_response(entry, stale=False)
            failure = _failures.get(key)
            if failure and failure[0] > now:
                if entry and (datetime.now(timezone.utc) - entry.fetched_at).total_seconds() <= STALE_LIMITS[category]:
                    return _json_response(entry, stale=True)
                headers = {"Retry-After": failure[2]} if failure[2] else None
                raise HTTPException(status_code=failure[1],
                                    detail="Cricket provider data is temporarily unavailable.",
                                    headers=headers)
            if failure:
                _failures.pop(key, None)
            waiter = _inflight.get(key)
            if waiter is None:
                waiter = Event()
                _inflight[key] = waiter
                break
        waiter.wait(timeout=TIMEOUT.read + 1)

    try:
        payload = fetch()
        fetched_at = datetime.now(timezone.utc)
        entry = CacheEntry(payload=payload, fetched_at=fetched_at, expires_at=monotonic() + ttl)
        with _cache_lock:
            _cache[key] = entry
            _failures.pop(key, None)
        return _json_response(entry, stale=False)
    except (httpx.HTTPError, ValueError, ProviderResponseError) as exc:
        status = 429 if isinstance(exc, ProviderResponseError) and exc.status_code == 429 else 503
        retry_after = exc.retry_after if isinstance(exc, ProviderResponseError) else None
        cooldown = max(5, int(retry_after) if retry_after else 5)
        with _cache_lock:
            _failures[key] = (monotonic() + cooldown, status, retry_after)
            entry = _cache.get(key)
        if entry and (datetime.now(timezone.utc) - entry.fetched_at).total_seconds() <= STALE_LIMITS[category]:
            return _json_response(entry, stale=True)
        # Do not return upstream bodies, URLs, or raw exception text to clients.
        headers = {"Retry-After": exc.retry_after} if isinstance(exc, ProviderResponseError) and exc.retry_after else None
        raise HTTPException(status_code=status, detail="Cricket provider data is temporarily unavailable.",
                            headers=headers) from None
    finally:
        with _cache_lock:
            event = _inflight.pop(key, None)
            if event:
                event.set()


def _json_response(entry: CacheEntry, *, stale: bool) -> JSONResponse:
    return JSONResponse(
        content=entry.payload,
        headers={
            "X-SportScore-Stale": "true" if stale else "false",
            "X-SportScore-Fetched-At": entry.fetched_at.isoformat(),
            "Cache-Control": "no-store",
        },
    )


@router.get("/live")
def live_matches():
    return _cached_json(
        "live", "live", LIVE_TTL,
        lambda: _provider_json(f"{SPORTSCORE_BASE}/cricket/live/"),
    )


@router.get("/fixtures")
def fixtures(date_value: date = Query(alias="date")):
    day = date_value.isoformat()
    return _cached_json(
        f"fixtures:{day}", "fixtures", FIXTURE_TTL,
        lambda: _provider_json(f"{SPORTSCORE_BASE}/fixtures/", {"sport": "cricket", "date": day}),
    )


@router.get("/match")
def match_details(slug: str = Query(min_length=1, max_length=160)):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", slug):
        raise HTTPException(status_code=422, detail="Invalid match slug.")
    return _cached_json(
        f"match:{slug}", "match", DETAIL_TTL,
        lambda: _provider_json(f"{SPORTSCORE_BASE}/match/", {"sport": "cricket", "slug": slug}),
    )
