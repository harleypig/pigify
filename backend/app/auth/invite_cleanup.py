"""Background clearing of refresh tokens from finished demo invites.

Revoking an invite clears its token at once, but expiry is a moment nobody
acts at: an unused invite passes its redeem window, or a redeemed one's
session runs out. This sweep clears those tokens on app startup and then
on a fixed cadence, so a finished invite does not keep a live credential at
rest. Best-effort: a failed sweep is logged and retried next interval.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging

from app.auth.invites import clear_finished_invite_tokens

log = logging.getLogger(__name__)

# Demo sessions default to an hour, so a quarter-hour cadence keeps a
# finished invite's token at rest for a small fraction of that.
DEFAULT_INTERVAL_SECONDS = 15 * 60

_task: asyncio.Task | None = None


async def _loop(interval_seconds: int) -> None:
    while True:
        try:
            cleared = await clear_finished_invite_tokens()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("invite cleanup: sweep failed")
        else:
            if cleared:
                log.info("invite cleanup: cleared %d refresh token(s)", cleared)
        await asyncio.sleep(interval_seconds)


def start_periodic_cleanup(
    interval_seconds: int = DEFAULT_INTERVAL_SECONDS,
) -> None:
    """Schedule the periodic sweep. Idempotent."""
    global _task
    if _task is not None and not _task.done():
        return
    _task = asyncio.create_task(_loop(interval_seconds), name="invite-token-cleanup")


async def stop_periodic_cleanup() -> None:
    """Cancel the periodic sweep, if running."""
    global _task
    task = _task
    _task = None
    if task is None or task.done():
        return
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError, Exception):
        await task
