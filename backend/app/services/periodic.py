"""A background job that runs at startup and then on a fixed interval.

The app's maintenance sweeps share one shape: run once as soon as they are
started, then sleep and repeat until cancelled. They are best-effort, so a
failed run is logged and the loop carries on at the next interval.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable


class PeriodicTask:
    """One named background loop, started and stopped by its owning module.

    `run` failing with any ``Exception`` is logged to `log` as
    `failure_message` (with the traceback) and does not end the loop;
    cancellation does.
    """

    def __init__(
        self,
        name: str,
        run: Callable[[], Awaitable[object]],
        log: logging.Logger,
        failure_message: str,
    ) -> None:
        self._name = name
        self._run = run
        self._log = log
        self._failure_message = failure_message
        self.task: asyncio.Task | None = None

    async def _loop(self, interval_seconds: float) -> None:
        while True:
            try:
                await self._run()
            except Exception:
                self._log.exception(self._failure_message)
            await asyncio.sleep(interval_seconds)

    def start(self, interval_seconds: float) -> None:
        """Schedule the loop. Idempotent while it is running."""
        if self.task is not None and not self.task.done():
            return
        self.task = asyncio.create_task(self._loop(interval_seconds), name=self._name)

    async def stop(self) -> None:
        """Cancel the loop, if running, and wait for it to end."""
        task, self.task = self.task, None
        if task is None or task.done():
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task
