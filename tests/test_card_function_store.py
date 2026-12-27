"""V40 (catalog target): the stored card-function tags and their sync."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner

from magic_manager import card_function_store as store
from magic_manager import card_functions as cf
from magic_manager import cli, config, db, layout, scryfall, scryfall_tags, split

FIXTURE = Path(__file__).parent / "fixtures" / "card_functions" / "corpus_sample.jsonl"


@pytest.fixture
def bulk(tmp_db, tmp_path, monkeypatch):
    """A small oracle_cards file; ``bulk(name, n)`` publishes another."""
    state = {}

    def publish(name: str, n: int = 40) -> Path:
        path = tmp_path / name
        path.write_text("".join(FIXTURE.read_text().splitlines(keepends=True)[:n]))
        state["path"] = path
        return path

    def fake(kind, *, refresh=False):
        assert kind == "oracle_cards"
        return state["path"]

    monkeypatch.setattr(scryfall, "bulk_file", fake)
    publish("oracle-1.jsonl")
    return publish


def _stored() -> set[tuple[str, str, int]]:
    with db.connect() as conn:
        return {tuple(r) for r in conn.execute(
            "SELECT oracle_id, function_id, direct FROM card_function_tags")}


def _tagged(path: Path) -> set[tuple[str, str, int]]:
    return {(oid, fn, int(not e.via))
            for oid, found in cf.load_tagged(path).tags.items() for fn, e in found.items()}


def test_migration_target():
    assert db.MIGRATION_TARGETS[40] == "catalog"


def test_sync_stores_exactly_what_the_tagger_finds(bulk):
    path = bulk("oracle-1.jsonl")
    res = store.sync()
    stored = _stored()
    assert stored == _tagged(path) and stored
    assert {d for *_, d in stored} == {0, 1}                 # inherited functions are rows too
    assert (res.tags, res.cards, res.skipped) == (len(stored), len({o for o, *_ in stored}), False)
    assert store.status() == store.Status(path.name, res.cards, res.tags, True)


def test_sync_skips_when_current_and_refresh_rebuilds(bulk, monkeypatch):
    first = store.sync()
    calls = []
    real = cf.load_tagged
    monkeypatch.setattr(cf, "load_tagged", lambda *a, **k: calls.append(1) or real(*a, **k))
    again = store.sync()
    assert again.skipped and (again.cards, again.tags) == (first.cards, first.tags) and not calls
    assert not store.sync(refresh=True).skipped and calls


def test_a_new_card_file_replaces_every_row(bulk):
    store.sync()
    path = bulk("oracle-2.jsonl", 15)
    assert not store.sync().skipped
    assert _stored() == _tagged(path)


def test_changed_rules_are_reported_and_rebuilt(bulk, monkeypatch):
    store.sync()
    monkeypatch.setattr(store, "rules_fingerprint", lambda catalog=None: "edited")
    assert not store.status().rules_current
    assert not store.sync().skipped
    assert store.status().rules_current


def test_an_empty_card_file_keeps_the_stored_tags(bulk):
    store.sync()
    before = _stored()
    bulk("oracle-empty.jsonl", 0)
    with pytest.raises(scryfall.ScryfallError, match="kept the stored tags"):
        store.sync()
    assert _stored() == before and store.status().source == "oracle-1.jsonl"


def test_cli_sync_and_status(bulk, monkeypatch):
    monkeypatch.setattr(scryfall_tags, "sync", lambda **_kw: scryfall_tags.SyncResult("t", 1, 1))   # its own tests
    run = CliRunner().invoke
    assert "No card functions stored" in run(cli.app, ["functions", "status"]).output
    synced = run(cli.app, ["functions", "sync", "--json"])
    assert synced.exit_code == 0
    assert json.loads(synced.stdout.splitlines()[-1])["functions"]["skipped"] is False
    assert "already current" in run(cli.app, ["functions", "sync"]).output
    assert json.loads(run(cli.app, ["functions", "status", "--json"]).stdout)["rules_current"] is True

    def down(kind, *, refresh=False):
        raise scryfall.ScryfallError("offline")
    monkeypatch.setattr(scryfall, "bulk_file", down)
    failed = run(cli.app, ["functions", "sync"])
    assert failed.exit_code == cf.EXIT_SOURCE and "offline" in failed.output


@pytest.mark.parametrize("value", ["{bad", "[]"])
def test_an_unreadable_source_marker_is_rebuilt(bulk, value):
    store.sync()
    with db.connect() as conn:
        db.set_catalog_setting(conn, store.SOURCE_KEY, value)
    assert store.status().source is None
    assert not store.sync().skipped and store.status().rules_current


def test_an_emptied_table_is_rebuilt(bulk):
    store.sync()
    with db.connect() as conn:
        conn.execute("DELETE FROM card_function_tags")
    assert not store.sync().skipped and _stored()


def test_every_tag_changing_edit_changes_the_fingerprint():
    catalog = cf.load_catalog()
    fn = next(f for f in catalog.functions.values() if f.role == "outlet" and f.match)
    rule = fn.match[0]
    edits = [replace(fn, role="payoff"), replace(fn, implies=(*fn.implies, "x.y")),
             replace(fn, match=(replace(rule, type=rule.pattern), *fn.match[1:])),
             replace(fn, match=fn.match[1:]), replace(fn, exclude=(*fn.exclude, rule))]
    prints = [store.rules_fingerprint(replace(catalog, functions={**catalog.functions, fn.id: e}))
              for e in (fn, *edits)]
    assert len(set(prints)) == len(prints)


@pytest.mark.parametrize("error, code", [
    (cf.CatalogError("bad rule"), 2), (config.ConfigError("bad toml"), 2),
    (layout.LayoutError("no user file"), 2), (sqlite3.OperationalError("database is locked"), 1)])
@pytest.mark.parametrize("command", ["sync", "status"])
def test_cli_failures_are_plain_messages(monkeypatch, command, error, code):
    def fail(**_k):
        raise error
    monkeypatch.setattr(store, command, fail)
    got = CliRunner().invoke(cli.app, ["functions", command])
    assert got.exit_code == code and str(error) in got.output and "card data" not in got.output


def test_split_layout_upgrades_and_writes_only_the_catalog(bulk, tmp_path, monkeypatch):
    with db.connect() as conn:
        source = Path(conn.execute("PRAGMA database_list").fetchone()[2])
    data = tmp_path / "data"
    split.split(source, data)
    catalog, user = data / "catalog.db", data / "users" / "owner.db"
    for path in (catalog, user):                                   # rewind both files to V39
        with sqlite3.connect(path) as c:
            c.execute("DROP TABLE IF EXISTS card_function_tags")
            if path == user:                                       # V41 would re-run on the rewound file
                c.execute("ALTER TABLE decks DROP COLUMN printing_policy")
                c.execute("ALTER TABLE deck_cards DROP COLUMN keep_exact")
            c.execute("UPDATE schema_version SET version = 39")
    assert 40 in db.migrate_split_file(catalog, "catalog")
    assert 40 not in db.migrate_split_file(user, "user")
    monkeypatch.delenv("MAGIC_MANAGER_DB")
    monkeypatch.setenv("MM_LAYOUT", "split")
    monkeypatch.setenv("MM_DATA_DIR", str(data))
    before = user.read_bytes()
    assert store.sync().tags == len(_stored()) > 0
    assert user.read_bytes() == before
    with sqlite3.connect(user) as c:
        assert not c.execute("SELECT 1 FROM sqlite_master WHERE name = 'card_function_tags'").fetchone()
