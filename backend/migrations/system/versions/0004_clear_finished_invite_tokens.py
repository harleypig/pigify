"""clear refresh tokens from finished invites

Revision ID: 0004_system_clear_invite_tokens
Revises: 0003_system_invites
Create Date: 2026-11-30 00:00:04

Data-only. Nulls `invites.refresh_token` on every invite that can no longer
use it: revoked; never redeemed and past `redeem_by`; or redeemed and past
`activated_at + ttl_seconds`, when the session it started has ended. An
unused invite inside its redeem window, and a redeemed one whose session is
still live, keep their token. Not reversible: the cleared tokens are gone.

The predicate is restated here rather than imported from the app, so this
revision keeps meaning what it meant when it ran.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004_system_clear_invite_tokens"
down_revision: Union[str, Sequence[str], None] = "0003_system_invites"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_invites = sa.table(
    "invites",
    sa.column("id", sa.Integer()),
    sa.column("refresh_token", sa.Text()),
    sa.column("ttl_seconds", sa.Integer()),
    sa.column("redeem_by", sa.DateTime(timezone=True)),
    sa.column("activated_at", sa.DateTime(timezone=True)),
    sa.column("revoked_at", sa.DateTime(timezone=True)),
)


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def _finished(row: sa.Row, now: datetime) -> bool:
    if row.revoked_at is not None:
        return True
    if row.activated_at is None:
        return row.redeem_by is not None and now >= _as_utc(row.redeem_by)
    return now >= _as_utc(row.activated_at) + timedelta(seconds=row.ttl_seconds)


def upgrade() -> None:
    bind = op.get_bind()
    now = datetime.now(UTC)
    holding = bind.execute(
        sa.select(
            _invites.c.id,
            _invites.c.ttl_seconds,
            _invites.c.redeem_by,
            _invites.c.activated_at,
            _invites.c.revoked_at,
        ).where(_invites.c.refresh_token.is_not(None))
    ).all()
    finished = [row.id for row in holding if _finished(row, now)]
    if finished:
        bind.execute(
            _invites.update()
            .where(_invites.c.id.in_(finished))
            .values(refresh_token=None)
        )


def downgrade() -> None:
    # Nothing to restore: the cleared tokens are not kept anywhere.
    pass
