"""A failed first command never leaves a DB half set up: the schema version is committed
with the tables it describes, before the caller's own work starts."""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import threading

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


@pytest.mark.parametrize("start_version", [0, db.CURRENT_VERSION - 1], ids=["new", "upgrade"])
def test_two_first_connects_at_once_migrate_once(start_version, tmp_path, monkeypatch, _schema_template):
    """The second connect arrives while the first is mid-migration: it waits, then finds
    the work done instead of replaying it."""
    path = tmp_path / "shared.db"
    monkeypatch.setenv("MAGIC_MANAGER_DB", str(path))  # the pre-migration snapshot copies db_path()
    monkeypatch.setattr(db, "_ensure_schema", _schema_template)
    if start_version:
        with monkeypatch.context() as m:
            m.setattr(db, "CURRENT_VERSION", start_version)
            with db.connect(path):
                pass

    applied, errors = [], []
    first_is_migrating, second_has_started = threading.Event(), threading.Event()
    apply = db._apply_migration

    def slow_apply(conn, i):
        applied.append(i)
        if not first_is_migrating.is_set():
            first_is_migrating.set()
            second_has_started.wait(10)
            second.join(0.5)  # time enough for an unguarded second connect to run into this one
        apply(conn, i)

    def run(started=None):
        try:
            if started:
                started.set()
            with db.connect(path):
                pass
        except Exception as e:  # noqa: BLE001 - reported by the assertion below
            errors.append(e)

    monkeypatch.setattr(db, "_apply_migration", slow_apply)
    first = threading.Thread(target=run)
    second = threading.Thread(target=run, args=(second_has_started,))
    first.start()
    assert first_is_migrating.wait(10)
    second.start()
    first.join(30)
    second.join(30)

    assert errors == []
    assert applied == list(range(max(start_version, 1) + 1, db.CURRENT_VERSION + 1))
    assert _stored_versions(path) == [db.CURRENT_VERSION]
    assert sorted(p.name for p in tmp_path.iterdir() if p.is_file()) == ["shared.db"]


def test_processes_creating_one_db_at_once_all_succeed(tmp_path):
    path = tmp_path / "shared.db"
    procs = [subprocess.Popen(
        [sys.executable, "-c", "from magic_manager import db\nwith db.connect(): pass"],
        env={**os.environ, "MAGIC_MANAGER_DB": str(path)}, stderr=subprocess.PIPE, text=True)
        for _ in range(4)]
    errors = [p.communicate(timeout=60)[1] for p in procs]
    assert [p.returncode for p in procs] == [0] * 4, errors
    assert _stored_versions(path) == [db.CURRENT_VERSION]
