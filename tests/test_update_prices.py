"""scripts/update_prices.py — finds the real database, never migrates it, reports what it added."""
from __future__ import annotations

import importlib.util
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from magic_manager import db, price_history as ph, price_store as ps

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def up(tmp_db, monkeypatch):
    spec = importlib.util.spec_from_file_location("update_prices", ROOT / "scripts" / "update_prices.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    with db.connect():
        pass
    monkeypatch.setattr(ph, "_today", lambda: date(2026, 1, 4))
    monkeypatch.setattr(ph, "daily_from", lambda: date(2026, 1, 1))
    monkeypatch.setattr(ph, "FIRST_ARCHIVE_DAY", "2026-01-01")
    monkeypatch.setattr(ps, "pull", lambda progress=None: (["2026-01-02"], []))
    return mod


def _load(day, note=None):
    def capture(progress=None):
        with db.connect() as conn:
            ph.write_prices(conn, [("n1", "nonfoil", "tcgplayer", day, 1.0)])
            conn.execute("INSERT INTO price_history_days (source, day, status, rows, loaded_at) "
                         "VALUES ('tcgplayer', ?, 'loaded', 1, '2026-01-03')", (day,))
        return ph.BackfillResult(days_loaded=1, rows=1, note=note)
    return capture


def test_reports_what_was_added_and_only_overdue_gaps(up, monkeypatch, capsys):
    monkeypatch.setattr(ph, "capture", _load("2026-01-02"))
    assert up.main([]) == 0
    out = capsys.readouterr().out
    assert "| Prices up to | 2026-01-02 (was none) |" in out and "| Prices added | 1 |" in out
    assert "Files copied from GitHub | 0 |" in out and "| Days loaded | 1 |" in out
    assert "Still missing: 2026-01-01\n" in out          # 01-03 and 01-04 may not be published yet


def test_github_being_unreachable_falls_back_to_the_price_site(up, monkeypatch, capsys):
    def boom(progress=None):
        raise ps.StoreError("no access")
    monkeypatch.setattr(ps, "pull", boom)
    monkeypatch.setattr(ph, "capture", _load("2026-01-02"))
    assert up.main([]) == 0
    assert "asking the price site instead" in capsys.readouterr().err


def test_stopping_early_exits_1(up, monkeypatch, capsys):
    monkeypatch.setattr(ph, "capture", _load("2026-01-02", note="rate limiting"))
    assert up.main([]) == 1 and "Stopped early: rate limiting" in capsys.readouterr().out


def test_a_day_the_site_has_no_file_for_is_not_reported(up, monkeypatch, capsys):
    with db.connect() as conn:
        conn.execute("INSERT INTO price_history_days (source, day, status, rows, loaded_at) "
                     "VALUES ('tcgplayer', '2026-01-01', 'missing', 0, '2026-02-01')")
    monkeypatch.setattr(ph, "capture", _load("2026-01-02"))
    assert up.main([]) == 0 and "Still missing" not in capsys.readouterr().out


def test_failed_days_are_named(up, monkeypatch, capsys):
    monkeypatch.setattr(ph, "capture", lambda progress=None: ph.BackfillResult(
        days_failed=1, failures=[("2026-01-03", "HTTP 503")]))
    assert up.main([]) == 1 and "Failed: 2026-01-03 (HTTP 503)" in capsys.readouterr().out


def test_a_bad_github_copy_only_fails_while_its_day_is_missing(up, monkeypatch, capsys):
    monkeypatch.setattr(ps, "pull", lambda progress=None: ([], ["2026-01-02"]))
    monkeypatch.setattr(ph, "capture", _load("2026-01-02"))
    assert up.main([]) == 0 and "can't be read for: 2026-01-02" in capsys.readouterr().out
    monkeypatch.setattr(ps, "pull", lambda progress=None: ([], ["2026-01-01"]))
    monkeypatch.setattr(ph, "capture", lambda progress=None: ph.BackfillResult())
    assert up.main([]) == 1


def test_files_copied_before_github_failed_are_counted(up, monkeypatch, capsys):
    def partly(progress=None):
        ph.archive_dir().mkdir(parents=True, exist_ok=True)
        (ph.archive_dir() / "prices-2026-01-01.ppmd.7z").write_bytes(b"x")
        raise ps.StoreError("cut off")
    monkeypatch.setattr(ps, "pull", partly)
    monkeypatch.setattr(ph, "capture", _load("2026-01-02"))
    up.main([])
    assert "Files copied from GitHub | 1 |" in capsys.readouterr().out


def test_split_and_unreadable_databases_are_refused(up, tmp_path, monkeypatch, capsys):
    other = tmp_path / "other.db"
    other.write_bytes(b"")
    monkeypatch.setenv("MAGIC_MANAGER_DB", str(other))
    assert up.main([]) == 2 and "can't read" in capsys.readouterr().err
    monkeypatch.delenv("MAGIC_MANAGER_DB")
    monkeypatch.setenv("MM_LAYOUT", "split")
    monkeypatch.setattr(up, "real_db", lambda: other)
    assert up.main([]) == 2 and "split" in capsys.readouterr().err


@pytest.mark.parametrize("step,text", [(-1, "db-upgrade"), (1, "update this checkout")])
def test_a_version_mismatch_is_refused_and_nothing_changes(up, tmp_db, monkeypatch, capsys, step, text):
    with sqlite3.connect(tmp_db) as raw:
        raw.execute("UPDATE schema_version SET version = version + ?", (step,))
    monkeypatch.setattr(ph, "capture", lambda **k: pytest.fail("must not run"))
    before = tmp_db.read_bytes()
    assert up.main([]) == 2 and text in capsys.readouterr().err
    assert tmp_db.read_bytes() == before


def test_a_worktree_resolves_to_the_main_checkout(up, monkeypatch):
    import subprocess
    monkeypatch.delenv("MAGIC_MANAGER_DB")
    monkeypatch.setattr(up.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 0, "/home/me/magic-manager/.git\n", ""))
    assert up.real_db() == Path("/home/me/magic-manager/db/magic_manager.db")
