"""V41 (user target): decks.printing_policy + deck_cards.keep_exact. Existing decks
keep their cards untouched and take the default policy."""
from __future__ import annotations

import sqlite3

import pytest

from magic_manager import db, decks, printing_policy


def test_v40_file_upgrades_with_defaults_and_keeps_rows(tmp_path, monkeypatch, make_card):
    path = tmp_path / "db" / "old.db"
    monkeypatch.setenv("MAGIC_MANAGER_DB", str(path))
    with db.connect() as conn:
        db.upsert_card(conn, make_card(id="a"))
    decks.deck_create("mine", "Mine")
    decks.deck_create("pre", "Pre", source_precon_file_name="pre.json")
    for slug in ("mine", "pre"):
        decks.deck_add_card(slug, "a", "main", "foil", 2)
    with sqlite3.connect(path) as c:      # rewind to V40
        c.execute("ALTER TABLE decks DROP COLUMN printing_policy")
        c.execute("ALTER TABLE deck_cards DROP COLUMN keep_exact")
        c.execute("UPDATE schema_version SET version = 40")
        before = c.execute("SELECT * FROM deck_cards ORDER BY rowid").fetchall()
    with db.connect() as conn:
        assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == db.CURRENT_VERSION
        assert [tuple(r) for r in conn.execute("SELECT * FROM deck_cards ORDER BY rowid")] == [(*r, 0) for r in before]
        got = {r["slug"]: printing_policy.deck_policy(conn, r["deck_id"]) for r in conn.execute("SELECT * FROM decks")}
    assert got == {"mine": "cheapest", "pre": "exact"}
    assert db.MIGRATION_TARGETS[41] == "user"


def test_columns_refuse_unknown_values(tmp_db):
    decks.deck_create("d", "D")
    with db.connect() as conn, pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE decks SET printing_policy = 'fancy'")


def test_cli_shows_and_sets_the_policy(tmp_db):
    from typer.testing import CliRunner

    from magic_manager.cli import app
    decks.deck_create("d", "D")
    decks.deck_create("pre", "Pre", source_precon_file_name="pre.json")
    run = lambda *a: CliRunner().invoke(app, ["deck", "printings", *a])  # noqa: E731
    assert run("d").stdout.strip() == "d: cheapest"
    assert run("d", "exact", "--json").stdout.strip() == (
        '{"slug": "d", "printing_policy": "exact", "swap": {"pull": [], "sleeve": [], "short": []}}')
    assert run("d", "fancy").exit_code == 2
    assert run("pre", "cheapest").exit_code == 2      # a precon is always exact
    assert run("nope").exit_code == 2
