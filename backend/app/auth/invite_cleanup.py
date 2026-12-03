"""Background clearing of refresh tokens from finished demo invites.

Revoking an invite clears its token at once, but expiry is a moment nobody
acts at: an unused invite passes its redeem window, or a redeemed one's
session runs out. This sweep clears those tokens on app startup and then
on a fixed cadence, so a finished invite does not keep a live credential at
rest. Best-effort: a failed sweep is logged and retried next interval.
"""

from __future__ import annotations

import logging

from app.auth.invites import clear_finished_invite_tokens
from app.services.periodic import PeriodicTask

log = logging.getLogger(__name__)

# Demo sessions default to an hour, so a quarter-hour cadence keeps a
# finished invite's token at rest for a small fraction of that.
DEFAULT_INTERVAL_SECONDS = 15 * 60


async def _sweep() -> None:
    cleared = await clear_finished_invite_tokens()
    if cleared:
        log.info("invite cleanup: cleared %d refresh token(s)", cleared)


_periodic = PeriodicTask(
    "invite-token-cleanup", _sweep, log, "invite cleanup: sweep failed"
)


def start_periodic_cleanup(
    interval_seconds: int = DEFAULT_INTERVAL_SECONDS,
) -> None:
    """Schedule the periodic sweep. Idempotent."""
    _periodic.start(interval_seconds)


async def stop_periodic_cleanup() -> None:
    """Cancel the periodic sweep, if running."""
    await _periodic.stop()
