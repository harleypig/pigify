"""Running Alembic by hand must not leave a database file where it ran.

#135 - each ``alembic.ini`` carried ``sqlalchemy.url =
sqlite:///placeholder.db``, so ``alembic -c migrations/<scope>/alembic.ini
current`` created an empty ``placeholder.db`` in the working directory. The
system scope now resolves the real system DB (under ``DATA_DIR``), and the
user scope refuses without a target URL.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path

from alembic import command
from alembic.config import Config

from app.config import settings
from app.db import engines as db_engines

_MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


def _config(scope: str) -> Config:
    cfg = Config(str(_MIGRATIONS / scope / "alembic.ini"))
    # script_location is relative to backend/, where the documented commands
    # run; point it there so the test can run from an empty directory.
    cfg.set_main_option("script_location", str(_MIGRATIONS / scope))
    return cfg


class AlembicIniLeavesNoStrayFileTest(unittest.TestCase):
    def setUp(self) -> None:
        self._old_cwd = os.getcwd()
        self._old_data_dir = settings.DATA_DIR
        self._cwd = tempfile.mkdtemp(prefix="pigify-alembic-cwd-")
        self._data = tempfile.mkdtemp(prefix="pigify-alembic-data-")
        settings.DATA_DIR = self._data
        db_engines._user_engines.clear()
        db_engines._system_engine = None
        os.chdir(self._cwd)

    def tearDown(self) -> None:
        os.chdir(self._old_cwd)
        db_engines._user_engines.clear()
        db_engines._system_engine = None
        settings.DATA_DIR = self._old_data_dir
        shutil.rmtree(self._cwd, ignore_errors=True)
        shutil.rmtree(self._data, ignore_errors=True)

    def test_system_scope_uses_the_system_db_not_the_cwd(self) -> None:
        command.current(_config("system"))

        self.assertEqual(os.listdir(self._cwd), [])
        self.assertIn("pigify.db", os.listdir(self._data))

    def test_user_scope_without_a_url_refuses_and_writes_nothing(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "target_url"):
            command.current(_config("user"))

        self.assertEqual(os.listdir(self._cwd), [])
