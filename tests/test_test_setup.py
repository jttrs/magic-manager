"""The test setup itself: conftest's fast path builds the DB the real one builds, and CI's
e2e jobs run every Playwright project."""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import yaml

from magic_manager import db

ROOT = Path(__file__).resolve().parent.parent


def _first_connect(path, ensure) -> tuple:
    conn = sqlite3.connect(path, factory=db.Connection)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    ensure(conn)
    state = (conn.in_transaction, conn.execute("PRAGMA foreign_keys").fetchone()[0],
             conn.execute("SELECT version FROM schema_version").fetchone()[0])
    dump = list(conn.iterdump())
    conn.rollback()
    return state, dump, conn.execute("SELECT count(*) FROM schema_version").fetchone()[0]


def test_template_db_equals_a_migrated_one(_schema_template, tmp_path):
    """Same schema, rows and transaction state, before and after a rollback."""
    assert db._ensure_schema is not _schema_template
    fast = _first_connect(tmp_path / "fast.db", db._ensure_schema)
    assert fast == _first_connect(tmp_path / "real.db", _schema_template)


def test_ci_runs_every_playwright_project():
    """The e2e matrix names its projects, so one it doesn't name would never run."""
    config = (ROOT / "web" / "playwright.config.ts").read_text()
    projects = set(re.findall(r"\bname: '([^']+)'", config))
    ci = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())
    runs = [m["args"] for m in ci["jobs"]["e2e-shard"]["strategy"]["matrix"]["include"]]
    assert projects == {re.search(r"--project=(\S+)", a)[1] for a in runs}
    for project in projects:
        shards = [re.search(r"--shard=(\d+)/(\d+)", a) for a in runs if f"--project={project}" in a]
        if shards == [None]:
            continue  # one job runs the whole project
        assert sorted(int(s[1]) for s in shards) == list(range(1, int(shards[0][2]) + 1))
        assert {s[2] for s in shards} == {shards[0][2]}
