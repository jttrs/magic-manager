"""Card price history is kept forever (owner decision, 2026-12-26; CLAUDE.md core
rule 6): nothing in the repo may delete stored prices or the downloaded archives."""
from __future__ import annotations

import json
import re
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest

from magic_manager import db, price_history as ph

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / ".claude" / "hooks" / "price-history-guard.sh"
_REMOVES = re.compile(r"(delete\s+from|drop\s+table(\s+if\s+exists)?)\s+\W?(\w+\.)?\W?"
                      r"(card_price_history|price_series|price_history_days)\b", re.I)


@pytest.fixture
def prices(tmp_db):
    with db.connect() as conn:
        ph.write_prices(conn, [("n1", "nonfoil", "tcgplayer", "2024-03-05", 1.0)])
        conn.execute("INSERT INTO price_history_days (source, day, status, rows, loaded_at) "
                     "VALUES ('tcgplayer', '2024-03-05', 'loaded', 1, '2024-03-06')")


@pytest.mark.parametrize("table", sorted(db.PRICE_HISTORY_TABLES))
def test_the_apps_connection_refuses_to_delete_price_history(prices, table, capsys):
    for sql in (f"DELETE FROM {table}", f"DELETE FROM {table} WHERE 1 = 1", f"DROP TABLE {table}"):
        with pytest.raises(sqlite3.DatabaseError, match="not authorized"), db.connect() as conn:
            conn.execute(sql)
    assert "kept forever" in capsys.readouterr().err
    with db.connect() as conn:
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 1


def test_a_price_can_still_be_corrected_and_other_tables_deleted_from(prices):
    with db.connect() as conn:
        ph.write_prices(conn, [("n1", "nonfoil", "tcgplayer", "2024-03-05", 2.5)])
        conn.execute("DELETE FROM settings")
    with db.connect() as conn:
        assert [r[0] for r in conn.execute("SELECT cents FROM card_price_history")] == [250]


def test_a_day_emptied_by_the_old_rule_is_a_gap_and_loads_again(prices, monkeypatch):
    with sqlite3.connect(db.db_path()) as raw:   # what the retired thinning left: the record, no prices
        raw.execute("DELETE FROM card_price_history")
    monkeypatch.setattr(ph, "daily_from", lambda: ph.date(2024, 3, 5))
    monkeypatch.setattr(ph, "_today", lambda: ph.date(2024, 3, 5))
    assert "2024-03-05" in ph.status()["gaps"]
    monkeypatch.setattr(ph.sets, "owned_family_roots", lambda **k: {"tst"})
    monkeypatch.setattr(ph, "universe", lambda **k: {(1, "Normal"): [("n1", "nonfoil")]})
    asked = []
    monkeypatch.setattr(ph, "load_day", lambda d, **k: asked.append(d) or ph.DayResult(d.isoformat(), "loaded", 1))
    ph.capture()
    assert asked == [ph.date(2024, 3, 5)]


@pytest.mark.parametrize("error,kept", [(OSError(28, "No space left on device"), True), (ValueError("bad 7z"), False)])
def test_a_bad_file_is_set_aside_and_a_full_disk_leaves_it(tmp_db, tmp_path, monkeypatch, error, kept):
    monkeypatch.setenv("MM_PRICE_ARCHIVE", str(tmp_path / "a"))
    path = ph._archive_path("2024-03-05")
    path.parent.mkdir(parents=True)

    def boom(_p):
        raise error
    monkeypatch.setattr(ph, "read_archive", boom)
    for text in ("one", "two"):
        path.write_text(text)
        assert ph.load_day(ph.date(2024, 3, 5), uni={}, roots_hash="x").status == "failed"
    assert path.exists() is kept
    assert sorted(p.read_text() for p in path.parent.glob("*.bad")) == ([] if kept else ["one", "two"])


def test_no_code_deletes_price_history():
    files = [f for d, pat in (("src", "*.py"), ("scripts", "*"), ("deploy", "*"), (".claude/skills", "*"))
             for f in (ROOT / d).rglob(pat) if f.is_file() and f.suffix in {".py", ".sh", ".sql", ".md"}]
    assert len(files) > 100
    assert [str(f.relative_to(ROOT)) for f in files if _REMOVES.search(f.read_text(errors="replace"))] == []
    assert not hasattr(ph, "prune")
    assert "unlink" not in (ROOT / "src/magic_manager/price_history.py").read_text()


@pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")
@pytest.mark.parametrize("command,blocked", [
    ("rm -rf db/price-archive", True),
    ("cd /x && rm /x/db/price-archive/tcgcsv/prices-2026-08-10.ppmd.7z", True),
    ("find db/price-archive -name '*.7z' -delete", True),
    ("sqlite3 db/magic_manager.db 'delete from card_price_history where day < 20000'", True),
    ("python3 -c \"c.execute('DROP TABLE IF EXISTS catalog.price_series')\"", True),
    ("cd db/price-archive/tcgcsv && rm -f *.7z", True),
    ("rm -rf \\\n  db/price-archive", True),
    ("mv db/price-archive /tmp/x", True),
    ("python3 -c \"import shutil; shutil.rmtree('db/price-archive')\"", True),
    ("rm -rf db", True),
    ("rm -rf /repo/db/ && ls", True),
    ("git clean -fdx", True),
    ("sqlite3 x.db 'DELETE FROM \"catalog\".\"price_series\"'", True),
    ("gh release delete price-files-2026 --yes", True),
    ("gh release delete-asset price-files-2026 prices-2026-12-01.ppmd.7z", True),
    ("gh release upload price-files-2026 x.7z --clobber", True),
    ("gh release view price-files-2026", False),
    ("git clean -fd", False),
    ("rm db/bak/old.db /tmp/chart.db", False),
    (None, False),
    ("ls db/price-archive/tcgcsv | tail", False),
    ("rm -rf output/old && ls db/price-archive", False),
    ("sqlite3 db/magic_manager.db 'select count(*) from card_price_history'", False),
    ("git grep -n 'DROP TABLE price_series'", False),
    ("uv run mm prices capture", False),
])
def test_agents_shell_guard(command, blocked):
    out = subprocess.run(["bash", str(HOOK)], input=json.dumps({"tool_input": {"command": command}}),
                         capture_output=True, text=True, timeout=20, check=True).stdout
    assert (bool(out) and json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny") is blocked
    assert HOOK.name in (ROOT / ".claude" / "settings.json").read_text()
