"""Background cleanup of expired enrichment_cache rows.

Per-user SQLite DBs accumulate cache rows from track-detail enrichment
(Last.fm / MusicBrainz / Wikipedia). Each row may carry an `expires_at`
timestamp; once that passes the row is dead weight. We sweep them out
on app startup and then on a fixed cadence.

The cleanup is best-effort: a failure on one user DB is logged but
must not stop the loop or block the rest of the app.
"""

from __future__ import annotations

import logging

from app.db.bootstrap import known_user_ids
from app.db.repositories import enrichment_cache as cache_repo
from app.db.session import user_session_scope
from app.services.periodic import PeriodicTask

log = logging.getLogger(__name__)

# Default cadence: once per day. Cache TTLs in this app are measured in
# hours-to-days, so daily sweeping keeps the table small without doing
# wasted work.
DEFAULT_INTERVAL_SECONDS = 24 * 60 * 60


async def purge_user(spotify_id: str) -> int:
    """Purge expired enrichment_cache rows for one user. Returns row count."""
    async with user_session_scope(spotify_id) as session:
        purged = await cache_repo.purge_expired(session)
        await session.commit()
        return purged


async def purge_all_users() -> int:
    """Sweep every known per-user DB. Returns the total rows purged."""
    try:
        ids = await known_user_ids()
    except Exception:
        log.exception("cache cleanup: failed to list known users")
        return 0

    total = 0
    for sid in ids:
        try:
            purged = await purge_user(sid)
        except Exception:
            log.exception("cache cleanup: failed for user %s", sid)
            continue
        if purged:
            log.info(
                "cache cleanup: purged %d expired rows for user %s",
                purged,
                sid,
            )
            total += purged
    log.info("cache cleanup: swept %d user(s), purged %d row(s)", len(ids), total)
    return total


# The first sweep runs as soon as the task starts, so a long-running
# deployment gets a clean slate on every restart.
_periodic = PeriodicTask(
    "enrichment-cache-cleanup",
    purge_all_users,
    log,
    "cache cleanup: unexpected error in periodic sweep",
)


def start_periodic_cleanup(
    interval_seconds: int = DEFAULT_INTERVAL_SECONDS,
) -> None:
    """Schedule the periodic cleanup task. Idempotent."""
    _periodic.start(interval_seconds)


async def stop_periodic_cleanup() -> None:
    """Cancel the periodic cleanup task, if running."""
    await _periodic.stop()
