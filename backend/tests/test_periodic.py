"""The shared background loop behind the app's periodic sweeps (#135)."""

from __future__ import annotations

import asyncio
import logging
import unittest

from app.services.periodic import PeriodicTask

_log = logging.getLogger("tests.periodic")


class PeriodicTaskTests(unittest.IsolatedAsyncioTestCase):
    async def test_runs_at_start_and_stop_ends_it(self) -> None:
        ran = asyncio.Event()

        async def _run() -> None:
            ran.set()

        periodic = PeriodicTask("t-start", _run, _log, "failed")
        periodic.start(3600)
        try:
            await asyncio.wait_for(ran.wait(), timeout=5)
        finally:
            await periodic.stop()

        self.assertIsNone(periodic.task)

    async def test_failed_run_is_logged_and_loop_continues(self) -> None:
        calls = 0
        second = asyncio.Event()

        async def _run() -> None:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("boom")
            second.set()

        periodic = PeriodicTask("t-fail", _run, _log, "sweep failed")
        with self.assertLogs(_log, level="ERROR") as logs:
            periodic.start(0)
            try:
                await asyncio.wait_for(second.wait(), timeout=5)
            finally:
                await periodic.stop()

        self.assertGreaterEqual(calls, 2)
        self.assertIn("sweep failed", logs.output[0])
        self.assertIn("boom", logs.records[0].exc_text or "")

    async def test_start_is_idempotent_while_running(self) -> None:
        async def _run() -> None:
            return None

        periodic = PeriodicTask("t-idem", _run, _log, "failed")
        periodic.start(3600)
        first = periodic.task
        periodic.start(3600)
        try:
            self.assertIs(periodic.task, first)
        finally:
            await periodic.stop()

    async def test_stop_when_not_started_is_a_no_op(self) -> None:
        async def _run() -> None:
            return None

        periodic = PeriodicTask("t-none", _run, _log, "failed")
        await periodic.stop()

        self.assertIsNone(periodic.task)
