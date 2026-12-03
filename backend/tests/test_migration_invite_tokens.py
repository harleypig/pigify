"""The system migration that clears refresh tokens from finished invites.

#128 - tokens from used, revoked or expired invites stayed at rest. The
migration must clear exactly those rows and leave alone an unused invite
still inside its redeem window and a redeemed one whose session is live.
"""

from __future__ import annotations

import shutil
import tempfile
import unittest
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from alembic import command

from app.config import settings
from app.db import bootstrap
from app.db import engines as db_engines
from app.db.paths import system_db_url

_PREVIOUS = "0003_system_invites"
_TOKEN = "demo-account-refresh-token"


class ClearFinishedInviteTokensMigrationTest(unittest.TestCase):
    def setUp(self) -> None:
        self._old_data_dir = settings.DATA_DIR
        self._tmp_dir = tempfile.mkdtemp(prefix="pigify-migration-invites-")
        settings.DATA_DIR = self._tmp_dir
        db_engines._user_engines.clear()
        db_engines._system_engine = None
        self.cfg = bootstrap._make_alembic_config("system", system_db_url())
        self.engine = sa.create_engine(bootstrap._to_sync_url(system_db_url()))

    def tearDown(self) -> None:
        self.engine.dispose()
        db_engines._user_engines.clear()
        db_engines._system_engine = None
        settings.DATA_DIR = self._old_data_dir
        shutil.rmtree(self._tmp_dir, ignore_errors=True)

    def _insert(self, code: str, **fields) -> None:
        now = datetime.now(UTC)
        row = {
            "code": code,
            "kind": "real",
            "refresh_token": _TOKEN,
            "ttl_seconds": 3600,
            "redeem_by": None,
            "activated_at": None,
            "revoked_at": None,
            "created_at": now,
            "updated_at": now,
            **fields,
        }
        # Reflected, so the datetimes are bound through the schema's DATETIME
        # type as the app binds them, not through sqlite3's deprecated
        # default adapter.
        invites = sa.Table("invites", sa.MetaData(), autoload_with=self.engine)
        with self.engine.begin() as conn:
            conn.execute(invites.insert().values(**row))

    def _tokens(self) -> dict[str, str | None]:
        with self.engine.connect() as conn:
            rows = conn.execute(sa.text("SELECT code, refresh_token FROM invites"))
            return dict(rows.tuples().all())

    def test_clears_finished_rows_and_keeps_live_ones(self) -> None:
        command.upgrade(self.cfg, _PREVIOUS)
        now = datetime.now(UTC)
        self._insert("unused-no-deadline")
        self._insert("unused-window-open", redeem_by=now + timedelta(days=1))
        self._insert("session-live", activated_at=now - timedelta(minutes=10))
        self._insert("unused-expired", redeem_by=now - timedelta(minutes=1))
        self._insert(
            "session-over", ttl_seconds=600, activated_at=now - timedelta(hours=1)
        )
        self._insert("revoked-unused", revoked_at=now)
        self._insert(
            "revoked-live",
            activated_at=now - timedelta(minutes=10),
            revoked_at=now,
        )
        # Redeemed just before the deadline: the live session outranks a
        # redeem window that has since closed.
        self._insert(
            "session-live-past-redeem-by",
            activated_at=now - timedelta(minutes=10),
            redeem_by=now - timedelta(minutes=5),
        )
        self._insert(
            "session-over-redeem-by-open",
            ttl_seconds=600,
            activated_at=now - timedelta(hours=1),
            redeem_by=now + timedelta(days=1),
        )

        command.upgrade(self.cfg, "head")

        self.assertEqual(
            self._tokens(),
            {
                "unused-no-deadline": _TOKEN,
                "unused-window-open": _TOKEN,
                "session-live": _TOKEN,
                "unused-expired": None,
                "session-over": None,
                "revoked-unused": None,
                "revoked-live": None,
                "session-live-past-redeem-by": _TOKEN,
                "session-over-redeem-by-open": None,
            },
        )


if __name__ == "__main__":
    unittest.main()
