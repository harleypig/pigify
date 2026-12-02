"""Per-user rate limiting for the endpoints that fan out to Spotify/Last.fm.

A sliding-window count kept in process memory, keyed by bucket and session
user. pigify runs one worker per instance, so this sees every request; under
several workers each would keep its own count.

A request with no session at all is not counted: every limited route needs
a token and refuses such a request with 401 before any upstream work. A
session that holds a token but no Spotify id (a legacy cookie could) cannot
be attributed to a user, so it is refused with 401 here rather than served
unlimited. A client-IP key would pool every user behind a reverse proxy, and
a token key would reset on each hourly refresh.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Callable, Coroutine
from time import monotonic

from fastapi import HTTPException, Request

from app.auth.session import read_grant
from app.config import settings

# (bucket, spotify_id) -> monotonic times of the requests in the window.
_hits: dict[tuple[str, str], deque[float]] = {}


def reset() -> None:
    """Forget every recorded request (tests)."""
    _hits.clear()


def enforce(request: Request, bucket: str, limit: int) -> None:
    """Count this request against ``bucket``, or raise 429 when over ``limit``.

    ``limit`` is requests per ``RATE_LIMIT_WINDOW_SEC``; 0 disables the
    check (settings refuse a negative value). The 429 carries a
    ``Retry-After`` of whole seconds until the oldest request in the window
    ages out. A session with a token but no Spotify id gets a 401.
    """
    if limit <= 0:
        return

    grant = read_grant(request)
    if grant is None:
        return

    if not grant.spotify_id:
        raise HTTPException(status_code=401, detail="Not authenticated")

    window = settings.RATE_LIMIT_WINDOW_SEC
    now = monotonic()
    hits = _hits.setdefault((bucket, grant.spotify_id), deque())

    while hits and hits[0] <= now - window:
        hits.popleft()

    if len(hits) >= limit:
        retry_after = max(1, math.ceil(hits[0] + window - now))
        raise HTTPException(
            status_code=429,
            detail=f"Too many requests; try again in {retry_after} seconds.",
            headers={"Retry-After": str(retry_after)},
        )

    hits.append(now)


def rate_limit(
    bucket: str, limit_setting: str
) -> Callable[[Request], Coroutine[None, None, None]]:
    """A route dependency enforcing the limit named by ``limit_setting``.

    The setting is read per request, so a changed value applies at once.
    """

    # Async so it runs on the event loop: a sync dependency would run in the
    # threadpool, where the check-then-append in enforce() could race.
    async def dependency(request: Request) -> None:
        enforce(request, bucket, getattr(settings, limit_setting))

    return dependency
