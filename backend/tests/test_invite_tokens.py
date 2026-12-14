"""A demo invite's Spotify refresh token stays server-side and is cleared.

Regression tests for #128 - demo-invite refresh tokens reached the guest's
cookie and outlived the invite. The token must never enter the session (the
cookie is signed, not encrypted), access tokens for a demo session are minted
from the invite row, and the row's token is cleared once the invite is
revoked or its window is over.
"""

from __future__ import annotations

import asyncio
import json
import time
from contextlib import AbstractContextManager
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

from app.auth import invite_cleanup
from app.auth import invites as invites_svc
from app.auth.session import require_fresh_token
from app.db.repositories import invites as invites_repo
from app.db.session import system_session_scope
from app.models.playlist import User
from app.services.spotify import SpotifyService
from tests._helpers import IsolatedDBTestCase

_TOKEN = "demo-account-refresh-token"


class _Req:
    def __init__(self) -> None:
        self.session: dict = {}


async def _seed(code: str, **kw) -> int:
    async with system_session_scope() as session:
        invite = await invites_repo.create(session, code=code, **kw)
        await session.commit()
        return invite.id


async def _stored_token(code: str) -> str | None:
    async with system_session_scope() as session:
        invite = await invites_repo.get_by_code(session, code)
        assert invite is not None
        return invite.refresh_token


async def _set(code: str, **fields) -> None:
    async with system_session_scope() as session:
        invite = await invites_repo.get_by_code(session, code)
        assert invite is not None
        for name, value in fields.items():
            setattr(invite, name, value)
        await session.commit()


def _spotify(refresh: AsyncMock) -> MagicMock:
    instance = MagicMock()
    instance.get_current_user = AsyncMock(
        return_value=User(id="demo-account", display_name="Demo")
    )
    cls = MagicMock(return_value=instance)
    cls.refresh_access_token = refresh
    return cls


def _no_cookie_refresh() -> AbstractContextManager[AsyncMock]:
    """Stub the cookie-token refresh path so it never reaches Spotify.

    A regression that puts the refresh token back in the cookie sends
    require_fresh_token down that path; without this it calls the real
    token endpoint.
    """
    return patch.object(
        SpotifyService,
        "refresh_access_token",
        AsyncMock(side_effect=AssertionError("refreshed from the cookie")),
    )


class RedeemKeepsTokenServerSideTests(IsolatedDBTestCase):
    async def _redeem(self, refresh: AsyncMock) -> _Req:
        await _seed("real", kind="real", refresh_token=_TOKEN, ttl_seconds=7200)
        req = _Req()
        with (
            patch.object(invites_svc, "SpotifyService", _spotify(refresh)),
            patch.object(invites_svc, "provision_user", AsyncMock(return_value=3)),
        ):
            await invites_svc.redeem_invite(req, "real")  # type: ignore[arg-type]
        return req

    async def test_session_carries_no_refresh_token(self) -> None:
        req = await self._redeem(
            AsyncMock(return_value={"access_token": "a1", "expires_in": 3600})
        )

        self.assertNotIn(_TOKEN, json.dumps(req.session))
        self.assertIsNone(req.session.get("refresh_token"))
        self.assertIsNotNone(req.session.get("grant_invite_id"))

    async def test_rotated_token_never_reaches_the_session(self) -> None:
        req = await self._redeem(
            AsyncMock(
                return_value={
                    "access_token": "a1",
                    "expires_in": 3600,
                    "refresh_token": "rotated",
                }
            )
        )

        self.assertNotIn("rotated", json.dumps(req.session))
        self.assertEqual(await _stored_token("real"), "rotated")

    async def test_access_token_is_minted_from_the_server_copy(self) -> None:
        refresh = AsyncMock(return_value={"access_token": "a1", "expires_in": 3600})
        req = await self._redeem(refresh)
        req.session["token_expires_at"] = time.time() - 1
        refresh.reset_mock()
        refresh.return_value = {"access_token": "a2", "expires_in": 3600}

        with (
            patch.object(invites_svc, "SpotifyService", _spotify(refresh)),
            _no_cookie_refresh(),
        ):
            token = await require_fresh_token(req)  # type: ignore[arg-type]

        self.assertEqual(token, "a2")
        refresh.assert_awaited_once_with(_TOKEN)
        self.assertNotIn(_TOKEN, json.dumps(req.session))

    async def test_revoked_invite_mints_no_new_access_token(self) -> None:
        refresh = AsyncMock(return_value={"access_token": "a1", "expires_in": 3600})
        req = await self._redeem(refresh)
        req.session["token_expires_at"] = time.time() - 1
        await _set("real", revoked_at=datetime.now(UTC))
        refresh.reset_mock()

        with (
            patch.object(invites_svc, "SpotifyService", _spotify(refresh)),
            _no_cookie_refresh(),
        ):
            token = await require_fresh_token(req)  # type: ignore[arg-type]

        self.assertEqual(token, "a1")
        refresh.assert_not_awaited()
        self.assertIsNone(await _stored_token("real"))

    async def test_session_window_over_mints_no_new_access_token(self) -> None:
        refresh = AsyncMock(return_value={"access_token": "a1", "expires_in": 3600})
        req = await self._redeem(refresh)
        req.session["token_expires_at"] = time.time() - 1
        await _set("real", activated_at=datetime.now(UTC) - timedelta(hours=3))
        refresh.reset_mock()

        with (
            patch.object(invites_svc, "SpotifyService", _spotify(refresh)),
            _no_cookie_refresh(),
        ):
            await require_fresh_token(req)  # type: ignore[arg-type]

        refresh.assert_not_awaited()
        self.assertIsNone(await _stored_token("real"))


class RotatedTokenReachesEveryLiveInviteTests(IsolatedDBTestCase):
    """#135 - every invite for the demo account holds the same refresh token,
    so a rotation seen by one must reach the others that are still live."""

    async def _seed_siblings(self) -> None:
        now = datetime.now(UTC)
        await _seed("unused-sibling", kind="real", refresh_token=_TOKEN)
        await _seed("live-sibling", kind="real", refresh_token=_TOKEN)
        await _set("live-sibling", activated_at=now - timedelta(minutes=10))
        # Finished but not yet swept: it must not be handed the new token.
        await _seed("over-sibling", kind="real", refresh_token=_TOKEN, ttl_seconds=60)
        await _set("over-sibling", activated_at=now - timedelta(hours=1))
        await _seed("other-account", kind="real", refresh_token="other-token")

    async def _assert_siblings(self) -> None:
        self.assertEqual(await _stored_token("unused-sibling"), "rotated")
        self.assertEqual(await _stored_token("live-sibling"), "rotated")
        self.assertEqual(await _stored_token("over-sibling"), _TOKEN)
        self.assertEqual(await _stored_token("other-account"), "other-token")

    async def test_refresh_rotation_reaches_every_live_invite(self) -> None:
        invite_id = await _seed("refresher", kind="real", refresh_token=_TOKEN)
        await _set("refresher", activated_at=datetime.now(UTC))
        await self._seed_siblings()
        refresh = AsyncMock(
            return_value={
                "access_token": "a2",
                "expires_in": 3600,
                "refresh_token": "rotated",
            }
        )

        with patch.object(invites_svc, "SpotifyService", _spotify(refresh)):
            token_data = await invites_svc.refresh_invite_access_token(invite_id)

        assert token_data is not None
        self.assertNotIn("refresh_token", token_data)
        self.assertEqual(await _stored_token("refresher"), "rotated")
        await self._assert_siblings()

    async def test_redeem_rotation_reaches_every_live_invite(self) -> None:
        await _seed("redeemed", kind="real", refresh_token=_TOKEN)
        await self._seed_siblings()
        refresh = AsyncMock(
            return_value={
                "access_token": "a1",
                "expires_in": 3600,
                "refresh_token": "rotated",
            }
        )

        with (
            patch.object(invites_svc, "SpotifyService", _spotify(refresh)),
            patch.object(invites_svc, "provision_user", AsyncMock(return_value=3)),
        ):
            await invites_svc.redeem_invite(_Req(), "redeemed")  # type: ignore[arg-type]

        self.assertEqual(await _stored_token("redeemed"), "rotated")
        await self._assert_siblings()


class ReplaceRefreshTokenMatchTests(IsolatedDBTestCase):
    async def test_refreshing_invite_takes_new_token_after_sibling_rotated(
        self,
    ) -> None:
        """#160 - the by-id half of the match: a sibling's rotation landed
        first, so the refreshing invite no longer holds `old_token`. It still
        takes the token its own refresh was issued; the sibling keeps its own."""
        now = datetime.now(UTC)
        invite_id = await _seed("refresher", kind="real", refresh_token="sibling-new")
        await _seed("sibling", kind="real", refresh_token="sibling-new")

        async with system_session_scope() as session:
            await invites_repo.replace_refresh_token(
                session, invite_id, _TOKEN, "own-new", now
            )
            await session.commit()

        self.assertEqual(await _stored_token("refresher"), "own-new")
        self.assertEqual(await _stored_token("sibling"), "sibling-new")

    async def test_holders_are_selected_inside_the_write_transaction(
        self,
    ) -> None:
        """#160 - SQLite opens its transaction at the first write, so a SELECT
        issued before it reads outside it, and a revoke committed in between
        would have its token written back."""
        invite_id = await _seed("refresher", kind="real", refresh_token=_TOKEN)
        statements: list[str] = []

        async with system_session_scope() as session:
            conn = await session.connection()
            driver = (await conn.get_raw_connection()).driver_connection
            await driver.set_trace_callback(statements.append)
            await invites_repo.replace_refresh_token(
                session, invite_id, _TOKEN, "rotated", datetime.now(UTC)
            )
            await session.commit()
            await driver.set_trace_callback(None)

        # IMMEDIATE takes the write lock at BEGIN; a plain BEGIN would leave
        # the SELECT holding only a read snapshot a revoke can overtake.
        self.assertEqual(statements[0], "BEGIN IMMEDIATE", statements)
        self.assertTrue(statements[1].startswith("SELECT"), statements)
        self.assertEqual(await _stored_token("refresher"), "rotated")

    async def test_rotation_after_an_earlier_write_in_the_same_session(
        self,
    ) -> None:
        """A transaction the session already opened is reused, not begun
        again: SQLite refuses a nested `BEGIN`."""
        invite_id = await _seed("refresher", kind="real", refresh_token=_TOKEN)

        async with system_session_scope() as session:
            await invites_repo.mark_activated(session, invite_id)
            await session.flush()
            await invites_repo.replace_refresh_token(
                session, invite_id, _TOKEN, "rotated", datetime.now(UTC)
            )
            await session.commit()

        self.assertEqual(await _stored_token("refresher"), "rotated")


class RevokeClearsTokenTests(IsolatedDBTestCase):
    async def test_repo_revoke_clears_token(self) -> None:
        await _seed("r1", kind="real", refresh_token=_TOKEN)

        async with system_session_scope() as session:
            self.assertTrue(await invites_repo.revoke(session, "r1"))
            await session.commit()

        self.assertIsNone(await _stored_token("r1"))

    async def test_revoke_invite_clears_token_of_a_used_invite(self) -> None:
        await _seed("r2", kind="real", refresh_token=_TOKEN)
        await _set("r2", activated_at=datetime.now(UTC))

        with patch.object(invites_svc, "apply_system_migrations", AsyncMock()):
            self.assertTrue(await invites_svc.revoke_invite("r2"))

        self.assertIsNone(await _stored_token("r2"))


class ExpiryClearsTokenTests(IsolatedDBTestCase):
    async def test_clears_only_finished_invites(self) -> None:
        now = datetime.now(UTC)
        await _seed("unused-live", kind="real", refresh_token=_TOKEN)
        await _seed(
            "unused-window-open",
            kind="real",
            refresh_token=_TOKEN,
            redeem_by=now + timedelta(days=1),
        )
        await _seed("session-live", kind="real", refresh_token=_TOKEN, ttl_seconds=3600)
        await _set("session-live", activated_at=now - timedelta(minutes=10))
        await _seed(
            "unused-expired",
            kind="real",
            refresh_token=_TOKEN,
            redeem_by=now - timedelta(minutes=1),
        )
        await _seed("session-over", kind="real", refresh_token=_TOKEN, ttl_seconds=600)
        await _set("session-over", activated_at=now - timedelta(minutes=11))
        await _seed("revoked", kind="real", refresh_token=_TOKEN)
        await _set("revoked", revoked_at=now)
        # Redeemed just before the deadline: the live session outranks a
        # redeem window that has since closed.
        await _seed(
            "session-live-past-redeem-by",
            kind="real",
            refresh_token=_TOKEN,
            ttl_seconds=3600,
            redeem_by=now - timedelta(minutes=5),
        )
        await _set(
            "session-live-past-redeem-by", activated_at=now - timedelta(minutes=10)
        )
        await _seed(
            "session-over-redeem-by-open",
            kind="real",
            refresh_token=_TOKEN,
            ttl_seconds=600,
            redeem_by=now + timedelta(days=1),
        )
        await _set(
            "session-over-redeem-by-open", activated_at=now - timedelta(minutes=11)
        )

        cleared = await invites_svc.clear_finished_invite_tokens()

        self.assertEqual(cleared, 4)
        for code in (
            "unused-live",
            "unused-window-open",
            "session-live",
            "session-live-past-redeem-by",
        ):
            self.assertEqual(await _stored_token(code), _TOKEN, code)
        for code in (
            "unused-expired",
            "session-over",
            "revoked",
            "session-over-redeem-by-open",
        ):
            self.assertIsNone(await _stored_token(code), code)

    async def test_redeeming_an_expired_invite_clears_its_token(self) -> None:
        await _seed(
            "late",
            kind="real",
            refresh_token=_TOKEN,
            redeem_by=datetime.now(UTC) - timedelta(minutes=1),
        )

        with self.assertRaises(invites_svc.InviteError):
            await invites_svc.redeem_invite(_Req(), "late")  # type: ignore[arg-type]

        self.assertIsNone(await _stored_token("late"))


class PeriodicSweepTests(IsolatedDBTestCase):
    async def test_sweep_runs_on_start_and_stops(self) -> None:
        swept = asyncio.Event()

        async def _sweep() -> int:
            swept.set()
            return 1

        with patch.object(invite_cleanup, "clear_finished_invite_tokens", _sweep):
            invite_cleanup.start_periodic_cleanup(interval_seconds=3600)
            try:
                await asyncio.wait_for(swept.wait(), timeout=5)
            finally:
                await invite_cleanup.stop_periodic_cleanup()

        self.assertIsNone(invite_cleanup._periodic.task)

    async def test_failed_sweep_does_not_end_the_loop(self) -> None:
        calls = 0
        second = asyncio.Event()

        async def _sweep() -> int:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("db unavailable")
            second.set()
            return 0

        with patch.object(invite_cleanup, "clear_finished_invite_tokens", _sweep):
            invite_cleanup.start_periodic_cleanup(interval_seconds=0)
            try:
                await asyncio.wait_for(second.wait(), timeout=5)
            finally:
                await invite_cleanup.stop_periodic_cleanup()

        self.assertGreaterEqual(calls, 2)
