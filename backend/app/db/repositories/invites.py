"""System-DB demo-invites repository."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.system import Invite


async def create(
    session: AsyncSession,
    *,
    code: str,
    kind: str,
    refresh_token: str | None = None,
    label: str | None = None,
    ttl_seconds: int = 3600,
    redeem_by: datetime | None = None,
) -> Invite:
    invite = Invite(
        code=code,
        kind=kind,
        refresh_token=refresh_token,
        label=label,
        ttl_seconds=ttl_seconds,
        redeem_by=redeem_by,
    )
    session.add(invite)
    await session.flush()
    return invite


async def get_by_code(session: AsyncSession, code: str) -> Invite | None:
    return (
        await session.execute(select(Invite).where(Invite.code == code))
    ).scalar_one_or_none()


async def get(session: AsyncSession, invite_id: int) -> Invite | None:
    return await session.get(Invite, invite_id)


async def mark_activated(session: AsyncSession, invite_id: int) -> None:
    """Burn an invite: record the activation time (single-use)."""
    invite = await session.get(Invite, invite_id)
    if invite is not None:
        invite.activated_at = datetime.now(UTC)


async def revoke(session: AsyncSession, code: str) -> bool:
    """Mark an invite revoked and drop its refresh token.

    Returns False if no such code.
    """
    invite = await get_by_code(session, code)
    if invite is None:
        return False
    if invite.revoked_at is None:
        invite.revoked_at = datetime.now(UTC)
    invite.refresh_token = None
    return True


def _as_utc(dt: datetime) -> datetime:
    """Normalise a stored datetime to UTC-aware (SQLite returns it naive)."""
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def is_finished(invite: Invite, now: datetime) -> bool:
    """True once nothing can use the invite's refresh token again.

    That is: revoked; never redeemed and past its redeem window; or redeemed
    and past the session it started. The session's deadline is taken before
    `activated_at` is written, so `activated_at + ttl_seconds` is never
    earlier than the moment the session itself expires.
    """
    if invite.revoked_at is not None:
        return True
    if invite.activated_at is None:
        return invite.redeem_by is not None and now >= _as_utc(invite.redeem_by)
    session_end = _as_utc(invite.activated_at) + timedelta(seconds=invite.ttl_seconds)
    return now >= session_end


async def _begin_write(session: AsyncSession) -> None:
    """Open the write transaction now, so the reads that follow sit inside it.

    SQLite's Python driver defers `BEGIN` to the first write, which leaves a
    preceding SELECT outside the transaction: a row changed by another
    process between the two is then overwritten from a stale read.
    `BEGIN IMMEDIATE` also takes the write lock, so that change waits instead.
    """
    conn = await session.connection()
    if conn.dialect.name != "sqlite":
        return
    driver = (await conn.get_raw_connection()).driver_connection
    # `session.connection()` checked it out, so it is never None here.
    assert driver is not None
    if not driver.in_transaction:
        await conn.exec_driver_sql("BEGIN IMMEDIATE")


async def replace_refresh_token(
    session: AsyncSession,
    invite_id: int,
    old_token: str,
    new_token: str,
    now: datetime,
) -> None:
    """Store a rotated refresh token on every live invite that held the old one.

    Every invite minted for the demo account holds the same token, so the
    rotation goes to the invite that refreshed and to each other invite still
    holding `old_token`. A finished invite is skipped; its token is cleared by
    the sweep instead.
    """
    # The match is by id as well as by `old_token` for one case: a sibling's
    # refresh rotated the shared token while this one was in flight, so this
    # invite no longer holds `old_token`. It then takes `new_token` and the
    # siblings keep theirs. Spotify says the presented token stops working
    # once a new one is issued, and is silent on whether issuing one voids a
    # sibling issued from the same token (read 2026-12-13):
    # https://developer.spotify.com/documentation/web-api/tutorials/refreshing-tokens
    # Deliberate, but unverified against Spotify (#160 - by-id match).
    await _begin_write(session)
    holders = (
        await session.execute(
            select(Invite).where(
                or_(Invite.id == invite_id, Invite.refresh_token == old_token)
            )
        )
    ).scalars()
    for invite in holders:
        if not is_finished(invite, now):
            invite.refresh_token = new_token


async def clear_finished_tokens(session: AsyncSession, now: datetime) -> int:
    """Null the refresh token of every finished invite. Returns the count."""
    holding = (
        await session.execute(select(Invite).where(Invite.refresh_token.is_not(None)))
    ).scalars()
    cleared = 0
    for invite in holding:
        if is_finished(invite, now):
            invite.refresh_token = None
            cleared += 1
    return cleared


async def list_all(session: AsyncSession) -> list[Invite]:
    return list(
        (await session.execute(select(Invite).order_by(Invite.id))).scalars().all()
    )
