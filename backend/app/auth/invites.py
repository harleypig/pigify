"""Demo invites: mint, redeem, list, revoke.

An invite is a single-use, time-boxed code the owner mints (via the invites
CLI) and shares as a demo link. Redeeming it establishes a session that
expires `ttl_seconds` after activation (enforced by the session seam), then
burns the code so it can't start another session.

Redeem reuses the rest of the auth machinery: `provision_user` for the
per-user DB, `establish_session` with `grant_type=demo_invite` and an
`expires_at`, and — for *real* invites — `SpotifyService.refresh_access_token`
to mint a live token from the demo account's refresh token. *Placeholder*
invites get a synthetic UI-only identity.

The demo account's refresh token never leaves the system DB: the session
cookie is signed, not encrypted, so a real demo session carries only the
invite id, and later access tokens are minted from the invite row
(:func:`refresh_invite_access_token`). Once an invite is finished — revoked,
past its redeem window, or past the session it started — its token is
cleared (:func:`clear_finished_invite_tokens`).
"""

from __future__ import annotations

import secrets
import time
from datetime import UTC, datetime, timedelta

from fastapi import Request

from app.auth.provisioning import provision_user
from app.auth.session import GRANT_DEMO_INVITE, establish_session
from app.db.bootstrap import apply_system_migrations
from app.db.models.system import Invite
from app.db.repositories import invites as invites_repo
from app.db.session import system_session_scope
from app.services.spotify import SpotifyService

KIND_REAL = "real"
KIND_PLACEHOLDER = "placeholder"

# How long an invite can be redeemed for, and how long the resulting session
# lasts once it is. Both overridable per-invite at mint time.
DEFAULT_LIFETIME_SECONDS = 7 * 24 * 3600  # a week to redeem the link
DEFAULT_DURATION_SECONDS = 3600  # an hour of access once redeemed


class InviteError(Exception):
    """A demo invite could not be redeemed (invalid, used, or misconfigured)."""


def generate_code() -> str:
    """A URL-safe, hard-to-guess invite code."""
    return secrets.token_urlsafe(24)


def _as_utc(dt: datetime) -> datetime:
    """Normalise a stored datetime to UTC-aware (SQLite returns it naive)."""
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


async def create_invite(
    *,
    kind: str,
    refresh_token: str | None = None,
    label: str | None = None,
    duration_seconds: int = DEFAULT_DURATION_SECONDS,
    lifetime_seconds: int = DEFAULT_LIFETIME_SECONDS,
) -> str:
    """Mint an invite and return its code. Owner action (CLI).

    `lifetime_seconds` is how long the invitee has to redeem the link;
    `duration_seconds` is how long their session lasts once they do.
    """
    if kind not in (KIND_REAL, KIND_PLACEHOLDER):
        raise InviteError(f"unknown invite kind: {kind!r}")
    if kind == KIND_REAL and not refresh_token:
        raise InviteError("a real invite needs --refresh-token")

    await apply_system_migrations()
    code = generate_code()
    redeem_by = datetime.now(UTC) + timedelta(seconds=lifetime_seconds)
    async with system_session_scope() as session:
        await invites_repo.create(
            session,
            code=code,
            kind=kind,
            refresh_token=refresh_token,
            label=label,
            ttl_seconds=duration_seconds,
            redeem_by=redeem_by,
        )
        await session.commit()
    return code


async def redeem_invite(request: Request, code: str) -> None:
    """Validate `code` and establish a time-boxed demo session, or raise."""
    # 1. Validate, and snapshot the fields we need (the row is read in its
    #    own short transaction).
    async with system_session_scope() as session:
        invite = await invites_repo.get_by_code(session, code)
        if invite is None or invite.revoked_at is not None:
            raise InviteError("This demo link is invalid.")
        if invite.activated_at is not None:
            raise InviteError("This demo link has already been used.")
        # Neither revoked nor used, so this is the redeem-window half of the
        # cleanup rule — one predicate, so both agree at the deadline.
        if invites_repo.is_finished(invite, datetime.now(UTC)):
            invite.refresh_token = None
            await session.commit()
            raise InviteError("This demo link has expired.")
        invite_id = invite.id
        kind = invite.kind
        refresh_token = invite.refresh_token
        label = invite.label
        ttl_seconds = invite.ttl_seconds

    # 2. Establish the session. A failure here (e.g. token mint) does NOT
    #    burn the invite, so a transient error is retryable.
    expires_at = time.time() + ttl_seconds
    if kind == KIND_REAL:
        if not refresh_token:
            raise InviteError("This demo link is misconfigured.")
        token_data = await SpotifyService.refresh_access_token(refresh_token)
        access_token = token_data["access_token"]
        rotated_token = token_data.get("refresh_token")
        user = await SpotifyService(access_token).get_current_user()
        internal_id = await provision_user(
            spotify_id=user.id,
            display_name=label or user.display_name,
            email=user.email,
        )
        establish_session(
            request,
            spotify_id=user.id,
            access_token=access_token,
            pigify_user_id=internal_id,
            grant_type=GRANT_DEMO_INVITE,
            token_expires_in=token_data.get("expires_in"),
            expires_at=expires_at,
            invite_id=invite_id,
        )
    else:
        rotated_token = None
        spotify_id = f"demo-{invite_id}"
        internal_id = await provision_user(
            spotify_id=spotify_id,
            display_name=label or "Demo",
        )
        establish_session(
            request,
            spotify_id=spotify_id,
            placeholder=True,
            pigify_user_id=internal_id,
            grant_type=GRANT_DEMO_INVITE,
            expires_at=expires_at,
        )

    # 3. Burn the invite (single-use), keeping a rotated refresh token
    #    server-side rather than losing it.
    async with system_session_scope() as session:
        await invites_repo.mark_activated(session, invite_id)
        if rotated_token and refresh_token:
            await invites_repo.replace_refresh_token(
                session, invite_id, refresh_token, rotated_token, datetime.now(UTC)
            )
        await session.commit()


async def refresh_invite_access_token(invite_id: int) -> dict | None:
    """Mint a Spotify access token for a demo session from the invite row.

    Returns Spotify's token response without any ``refresh_token`` in it (a
    rotated one is stored on every live invite that held the old one), or
    ``None`` once the invite is finished or holds no token — clearing a
    finished invite's token on the way. Raises whatever the Spotify refresh
    raises.
    """
    async with system_session_scope() as session:
        invite = await invites_repo.get(session, invite_id)
        if invite is None or invite.refresh_token is None:
            return None
        if invites_repo.is_finished(invite, datetime.now(UTC)):
            invite.refresh_token = None
            await session.commit()
            return None
        refresh_token = invite.refresh_token

    token_data = dict(await SpotifyService.refresh_access_token(refresh_token))
    rotated_token = token_data.pop("refresh_token", None)
    if rotated_token:
        async with system_session_scope() as session:
            await invites_repo.replace_refresh_token(
                session, invite_id, refresh_token, rotated_token, datetime.now(UTC)
            )
            await session.commit()
    return token_data


async def clear_finished_invite_tokens() -> int:
    """Clear the refresh token of every finished invite. Returns the count."""
    async with system_session_scope() as session:
        cleared = await invites_repo.clear_finished_tokens(session, datetime.now(UTC))
        await session.commit()
        return cleared


async def list_invites() -> list[Invite]:
    await apply_system_migrations()
    async with system_session_scope() as session:
        return await invites_repo.list_all(session)


async def revoke_invite(code: str) -> bool:
    await apply_system_migrations()
    async with system_session_scope() as session:
        ok = await invites_repo.revoke(session, code)
        await session.commit()
        return ok
