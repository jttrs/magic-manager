#!/usr/bin/env python3
"""Bring the REAL database's card price history up to date, from any checkout.

Copies the daily price files GitHub has stored and this computer lacks
(``price_store.pull``), then loads the missing days since ``daily_from``
(``price_history.capture``; older gaps, or the past of a newly owned set family,
need ``mm prices backfill``).
A worktree has its own throwaway database, so this always targets the main
checkout's ``db/magic_manager.db`` (or ``MAGIC_MANAGER_DB`` when set), and never
migrates it: refused (exit 2) unless this code and that database are at the same
version. Adds prices only; the collection is not touched. Single-file layout only
(split is refused).

Exit 0 = done · 1 = stopped or a day failed (what loaded is kept) · 2 = refused.
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

from magic_manager import db, price_history, price_store

ROOT = Path(__file__).resolve().parent.parent


def real_db() -> Path:
    """``MAGIC_MANAGER_DB``, else the main checkout's database (a worktree shares its .git)."""
    if os.environ.get("MAGIC_MANAGER_DB"):
        return Path(os.environ["MAGIC_MANAGER_DB"])
    git_dir = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=ROOT,
                             capture_output=True, text=True, timeout=30, check=True).stdout.strip()
    return Path(git_dir).parent / "db" / "magic_manager.db"


def refusal(path: Path) -> str | None:
    """Why this code must not open ``path``, or None."""
    if db.layout_kind() == "split":
        return "this updates the single-file database only, and MM_LAYOUT is split"
    if not path.is_file():
        return f"no database at {path}"
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        version = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
    except sqlite3.Error as e:
        return f"can't read {path} ({e})"
    finally:
        conn.close()
    if version is None:
        return f"{path} isn't a magic-manager database"
    if version < db.CURRENT_VERSION:
        return (f"this code needs database V{db.CURRENT_VERSION} and {path} is V{version} — upgrade it with the "
                f"db-upgrade skill, or run this from an up-to-date main")
    if version > db.CURRENT_VERSION:
        return f"{path} is V{version}, newer than this code (V{db.CURRENT_VERSION}) — update this checkout first"
    return None


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args(argv)
    path = real_db()
    if why := refusal(path):
        print(f"error: {why}", file=sys.stderr)
        return 2
    os.environ["MAGIC_MANAGER_DB"] = str(path)

    def say(line: str) -> None:
        print(line, file=sys.stderr)
    before = price_history.status()
    bad: list[str] = []
    try:
        _, bad = price_store.pull(progress=say)
    except price_store.StoreError as e:   # the price site can still fill the gap
        say(f"warning: couldn't copy from GitHub ({e}); asking the price site instead")
    copied = len(list(price_history.archive_dir().glob("prices-*.7z"))) - before["archive_files"]   # right even if pull stopped
    res = price_history.capture(progress=say)
    after = price_history.status()

    print("**Price history updated**\n")
    print("| | |\n|---|---|")
    print(f"| Prices up to | {after['last_day'] or 'none'} (was {before['last_day'] or 'none'}) |")
    print(f"| Days loaded | {res.days_loaded} |")
    print(f"| Prices added | {after['rows']['tcgplayer'] - before['rows']['tcgplayer']:,} |")
    print(f"| Files copied from GitHub | {copied} |")
    print(f"| Database | `{path}` |")
    # tcgcsv publishes a day's file late that day (UTC): the last two aren't overdue yet
    settled = (price_history._today() - timedelta(days=1)).isoformat()
    since = price_history.daily_from().isoformat()   # older gaps are backfill's
    if overdue := [d for d in after["gaps"] if since <= d < settled]:
        print(f"\nStill missing: {', '.join(overdue[:10])}{' …' if len(overdue) > 10 else ''}")
    if res.failures:
        print("\nFailed: " + "; ".join(f"{day} ({why})" for day, why in res.failures))
    if bad:   # harmless when the price site supplied the day
        print(f"\nGitHub's copy can't be read for: {', '.join(bad)}")
    if res.note:
        print(f"\nStopped early: {res.note}")
    return 1 if res.note or res.days_failed or set(bad) & set(after["gaps"]) else 0


if __name__ == "__main__":
    sys.exit(main())
