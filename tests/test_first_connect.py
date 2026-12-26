"""A failed first command never leaves a DB half set up: the schema version is committed
with the tables it describes, before the caller's own work starts."""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys

import pytest

from magic_manager import db


@pytest.fixture(params=["real", "template"])
def schema_setup(request, monkeypatch, _schema_template):
    """Run the test on the app's own ``_ensure_schema`` and on conftest's fast copy of it."""
    if request.param == "real":
        monkeypatch.setattr(db, "_ensure_schema", _schema_template)


def _stored_versions(path) -> list[int]:
    conn = sqlite3.connect(path)
    try:
        return [r[0] for r in conn.execute("SELECT version FROM schema_version")]
    finally:
        conn.close()


def _fail_in_connect(path) -> None:
    with pytest.raises(LookupError, match="first command failed"):
        with db.connect(path) as conn:
            conn.execute("INSERT INTO settings (key, value) VALUES ('k', 'v')")
            raise LookupError("first command failed")


def _assert_usable(path) -> None:
    assert _stored_versions(path) == [db.CURRENT_VERSION]
    with db.connect(path) as conn:
        # the failed body's own write is still rolled back
        assert conn.execute("SELECT count(*) FROM settings WHERE key = 'k'").fetchone()[0] == 0


def test_new_db_survives_a_failed_first_body(schema_setup, tmp_path):
    path = tmp_path / "fresh.db"
    _fail_in_connect(path)
    _assert_usable(path)


def test_first_connect_hands_over_no_open_transaction(schema_setup, tmp_path):
    """``begin_user_write`` skips its lock and ``catalog_first`` refuses inside one."""
    with db.connect(tmp_path / "fresh.db") as conn:
        assert not conn.in_transaction


def test_upgraded_db_survives_a_failed_first_body(schema_setup, tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    monkeypatch.setenv("MAGIC_MANAGER_DB", str(path))  # the pre-migration snapshot copies db_path()
    with monkeypatch.context() as m:
        m.setattr(db, "CURRENT_VERSION", db.CURRENT_VERSION - 1)
        with db.connect(path):
            pass
    assert _stored_versions(path) == [db.CURRENT_VERSION - 1]
    _fail_in_connect(path)
    _assert_usable(path)


def test_cli_command_can_fail_twice_on_a_new_db(tmp_path):
    """The reported case, in its own process so no test fixture stands in for the
    real schema setup."""
    path = tmp_path / "fresh.db"
    for _ in range(2):
        out = subprocess.run(
            [sys.executable, "-c", "from magic_manager.cli import app; app()", "deck", "show", "nope"],
            env={**os.environ, "MAGIC_MANAGER_DB": str(path)},
            capture_output=True, text=True, timeout=60)
        assert "deck with slug 'nope' not found" in out.stdout + out.stderr, out.stderr
        assert out.returncode != 0
    assert _stored_versions(path) == [db.CURRENT_VERSION]
