"""Shared pytest fixtures for the magic-manager suite.

The whole suite is offline + deterministic:
  - `tmp_db` points the app at a throwaway SQLite file via the MAGIC_MANAGER_DB
    env seam (db.py:34-44); schema auto-creates on first connect().
  - `fake_scryfall` / `fake_mtgjson` monkeypatch the semantic network boundaries
    (scryfall.search/collection/all_sets, mtgjson.deck) so no bash wrapper or
    HTTP is ever touched.
  - every test's default DB (`_isolated_db`, autouse) is a throwaway too, so a
    test that forgets `tmp_db` never opens the repo's db/magic_manager.db.
  - `make_card` builds raw-Scryfall-API-shaped dicts (the shape db.upsert_card /
    scryfall.search return), so seeding goes through the real projection code.
"""

from __future__ import annotations

import os
import sqlite3
import sys
import threading
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))


# ---------- CI shards ----------

def pytest_addoption(parser):
    parser.addoption("--shard", metavar="I/N", help="run only the I-th of N parts of the suite (CI)")


def shard_items(items: list, shard: str) -> tuple[list, list]:
    """``(kept, dropped)`` for ``"I/N"``: test files dealt out in turn, so a file's tests
    stay together (they share module fixtures) and every file is in exactly one part."""
    part, _, parts = shard.partition("/")
    if not (part.isdigit() and parts.isdigit() and 1 <= int(part) <= int(parts)):
        raise pytest.UsageError(f"--shard {shard!r}: expected I/N with 1 <= I <= N")
    files = {path: i for i, path in enumerate(sorted({item.path for item in items}))}
    kept, dropped = [], []
    for item in items:
        (kept if files[item.path] % int(parts) == int(part) - 1 else dropped).append(item)
    return kept, dropped


def pytest_collection_modifyitems(config, items):
    if shard := config.getoption("--shard"):
        items[:], dropped = shard_items(items, shard)
        config.hook.pytest_deselected(items=dropped)


# ---------- speed: do the two expensive, repeated setups once per worker ----------

@pytest.fixture(scope="session", autouse=True)
def _schema_template():
    """A brand-new DB is copied from a template instead of replaying every migration
    (~100 ms → ~1 ms, over a thousand times a run). The template is built by the real
    ``_ensure_schema``, one per migration list, so a test that patches ``db.MIGRATIONS``
    gets its own; a DB that already holds tables always takes the real path. As on the
    real path, the version row is committed before a first ``connect()`` yields
    (tests/test_test_setup.py). Yields the real function."""
    from magic_manager import db

    real, templates, lock = db._ensure_schema, {}, threading.Lock()

    def ensure(conn):
        key = (db.CURRENT_VERSION, tuple(db.MIGRATIONS))
        with lock:  # web tests connect from server threads; backup() replaces the whole file
            new = not (conn.in_transaction
                       or conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone())
            if new and key not in templates:
                t = sqlite3.connect(":memory:", factory=db.Connection, check_same_thread=False)
                t.row_factory = sqlite3.Row
                t.execute("PRAGMA foreign_keys = ON")
                real(t)
                t.execute("DELETE FROM schema_version")
                t.commit()
                templates[key] = t
            if new:
                templates[key].backup(conn)
                db._set_version(conn)  # under the lock: tables without a version look like a DB to migrate
                conn.commit()
        if not new:
            real(conn)

    with pytest.MonkeyPatch.context() as m:
        m.setattr(db, "_ensure_schema", ensure)
        yield real
    for t in templates.values():
        t.close()


@pytest.fixture(scope="session", autouse=True)
def _card_function_cache():
    """``card_functions``' three slow pure steps (``tag``, ``explain``, ``overlaps``) remember
    their answer per (card, catalog rules), and a regex is compiled once: many tests run the
    same fixture corpus through the same catalog (seconds each time). The key holds the rules
    themselves, so a catalog with any rule changed is worked out afresh. Yields the real
    functions (tests/test_test_setup.py)."""
    from magic_manager import card_functions as cf

    real = {name: getattr(cf, name) for name in ("tag", "explain", "overlaps", "_compile")}
    answers, by_id, patterns = {}, {}, {}

    def known(catalog):
        if id(catalog) not in by_id:  # keeps the catalog alive, so its id is never reused
            key = (tuple((f.id, f.family, f.role, f.match, f.exclude, f.implies)
                         for f in catalog.functions.values()),
                   tuple((f.id, f.probe, f.ignore) for f in catalog.families.values()))
            by_id[id(catalog)] = (catalog, answers.setdefault(key, {}))
        return by_id[id(catalog)][1]

    def tag(card, catalog, *, text=None):
        if text is not None:
            return real["tag"](card, catalog, text=text)
        memo, key = known(catalog), ("tag", card)
        if key not in memo:
            memo[key] = real["tag"](card, catalog)
        return dict(memo[key])

    def explain(card, catalog, family, *, text=None):
        if text is not None:
            return real["explain"](card, catalog, family, text=text)
        memo, key = known(catalog), ("explain", family, card)
        if key not in memo:
            memo[key] = real["explain"](card, catalog, family)
        return list(memo[key])

    def overlaps(card, catalog, *, text=None, tags=None):
        if text is not None:
            return real["overlaps"](card, catalog, text=text, tags=tags)
        given = None if tags is None else tuple((f, e.via) for f, e in tags.items())
        memo, key = known(catalog), ("overlaps", given, card)
        if key not in memo:
            memo[key] = real["overlaps"](card, catalog, tags=tags)
        return list(memo[key])

    def _compile(pattern, where):
        if pattern not in patterns:
            patterns[pattern] = real["_compile"](pattern, where)
        return patterns[pattern]

    with pytest.MonkeyPatch.context() as m:
        for f in (tag, explain, overlaps, _compile):
            m.setattr(cf, f.__name__, f)
        yield real


# ---------- throwaway DB ----------

@pytest.fixture
def tmp_db(tmp_path, monkeypatch):
    """Redirect the entire app DB to a temp file for one test.

    Mirrors scripts/rehearse_migration.py: set MAGIC_MANAGER_DB, let the schema
    build itself on first connect(). Any module reading db_path()/db_dir() at
    call time (not import time) picks this up.
    """
    db_file = tmp_path / "test.db"
    monkeypatch.setenv("MAGIC_MANAGER_DB", str(db_file))
    # Import after env is set so nothing caches the old path.
    from magic_manager import db
    with db.connect():  # force schema creation
        pass
    return db_file


@pytest.fixture
def copy_real_config():
    """Return ``copy(tmp_path)``: copy the real config/*.toml into a tmp config dir.

    Point-at-tmp tests write their own features.toml; this copies the rest so a route
    reading another config file works whether or not an earlier test cached it. Skips
    every ``features*.toml`` so a git-ignored features.local.toml can't leak flags in."""
    import shutil

    def copy(tmp_path):
        for f in (ROOT / "config").glob("*.toml"):
            if not f.name.startswith("features") and not (tmp_path / f.name).exists():
                shutil.copy(f, tmp_path / f.name)
    return copy


# ---------- card fixtures (raw Scryfall API shape) ----------

def _make_card(**overrides) -> dict:
    """A raw-Scryfall-API-shaped card dict (what scryfall.search yields and
    db.upsert_card consumes). Override any field per test."""
    card = {
        "id": overrides.pop("id", "00000000-0000-0000-0000-000000000001"),
        "oracle_id": "aaaaaaaa-0000-0000-0000-000000000001",
        "name": "Test Card",
        "set": "tst",
        "collector_number": "1",
        "rarity": "rare",
        "mana_cost": "{1}{G}",
        "cmc": 2.0,
        "type_line": "Creature — Test",
        "colors": ["G"],
        "color_identity": ["G"],
        "prices": {"usd": "1.00", "usd_foil": "2.00"},
        "released_at": "2025-01-01",
        "image_uris": {"normal": "https://example.test/x.jpg"},
        "scryfall_uri": "https://scryfall.com/card/tst/1/test-card",
        "promo": False,
        "layout": "normal",
        "frame_effects": [],
        "finishes": ["nonfoil", "foil"],
        "oracle_text": "",
        "flavor_name": None,
        "promo_types": [],
        "border_color": "black",
        "full_art": False,
        "security_stamp": None,
        # V16 — deck-legality + Commander-bracket source fields.
        "legalities": {},
        "keywords": [],
        "game_changer": False,
    }
    # A different name is a different card, as in the real catalog.
    if overrides.get("name", card["name"]) != card["name"]:
        card["oracle_id"] = str(uuid.uuid5(uuid.NAMESPACE_OID, overrides["name"]))
    card.update(overrides)
    return card


@pytest.fixture
def make_card():
    """Factory fixture: `make_card(name=..., set=..., promo_types=[...])`."""
    return _make_card


@pytest.fixture
def seed_cards(tmp_db):
    """Insert given raw-API card dicts into the tmp DB's cards table.

    Usage: `seed_cards([make_card(id="x", set="ncc", collector_number="5")])`.
    Returns the count inserted.
    """
    from magic_manager import db

    def _seed(cards: list[dict]) -> int:
        with db.connect() as conn:
            return db.upsert_cards(conn, cards)

    return _seed


# ---------- network fakes ----------

@pytest.fixture
def fake_scryfall(monkeypatch):
    """Stub scryfall.search/collection/all_sets with in-memory data.

    Call the returned `configure(...)` to set what the fakes return:
      configure(search=[card,...], collection_found=[card,...], all_sets=[set,...])
    search() is what sets.sync() iterates, so this drives sync in tests.
    """
    from magic_manager import scryfall

    state = {"search": [], "collection_found": [], "collection_not_found": [], "all_sets": []}

    def configure(*, search=None, collection_found=None, collection_not_found=None, all_sets=None):
        if search is not None:
            state["search"] = search
        if collection_found is not None:
            state["collection_found"] = collection_found
        if collection_not_found is not None:
            state["collection_not_found"] = collection_not_found
        if all_sets is not None:
            state["all_sets"] = all_sets

    monkeypatch.setattr(scryfall, "search", lambda *a, **k: iter(list(state["search"])))
    monkeypatch.setattr(
        scryfall, "collection",
        lambda ids: (list(state["collection_found"]), list(state["collection_not_found"])),
    )
    monkeypatch.setattr(scryfall, "all_sets", lambda: list(state["all_sets"]))
    return configure


@pytest.fixture
def fake_mtgjson(monkeypatch):
    """Stub mtgjson.deck to return a canned precon deck dict.

    Call configure(deck={...}) with an MTGJSON-shaped deck (commander/mainBoard
    lists of entries carrying identifiers.scryfallId).
    """
    from magic_manager import mtgjson

    state = {"deck": {}}

    def configure(*, deck=None):
        if deck is not None:
            state["deck"] = deck

    monkeypatch.setattr(mtgjson, "deck", lambda file_name: dict(state["deck"]))
    return configure


@pytest.fixture
def fake_spellbook(monkeypatch):
    """Stub commander_spellbook.find_my_combos/estimate_bracket with canned
    dicts, mirroring ``fake_mtgjson``.

    Call configure(find_my_combos={...}, estimate_bracket={...}) with the
    canned response each wrapper call should return. Either may also be
    configured to raise by passing a callable/exception instance instead of
    a dict; ``brackets.suggest`` degrades gracefully on any exception.
    """
    from magic_manager import commander_spellbook

    state = {"find_my_combos": {}, "estimate_bracket": {}, "variants": {}, "calls": []}

    def configure(*, find_my_combos=None, estimate_bracket=None, variants=None):
        if find_my_combos is not None:
            state["find_my_combos"] = find_my_combos
        if estimate_bracket is not None:
            state["estimate_bracket"] = estimate_bracket
        if variants is not None:
            state["variants"] = variants
        return state

    def _find_my_combos(*, commander=None, main=None):
        state["calls"].append(("find_my_combos", commander, main))
        result = state["find_my_combos"]
        if isinstance(result, BaseException):
            raise result
        if callable(result) and not isinstance(result, dict):
            return result(commander=commander, main=main)
        return result

    def _estimate_bracket(*, commander=None, main=None):
        result = state["estimate_bracket"]
        if isinstance(result, BaseException):
            raise result
        if callable(result) and not isinstance(result, dict):
            return result(commander=commander, main=main)
        return result

    def _variants(query, *, limit=50):
        state["calls"].append(("variants", query, limit))
        result = state["variants"]
        if isinstance(result, BaseException):
            raise result
        return result

    monkeypatch.setattr(commander_spellbook, "find_my_combos", _find_my_combos)
    monkeypatch.setattr(commander_spellbook, "variants", _variants)
    monkeypatch.setattr(commander_spellbook, "estimate_bracket", _estimate_bracket)
    return configure


def _make_precon_deck(name: str, deck_type: str, entries: list[dict]) -> dict:
    """Build an MTGJSON-shaped deck dict. Each entry: {sid, name, count, board, foil}."""
    boards: dict[str, list] = {}
    for e in entries:
        board_key = e.get("board", "mainBoard")
        boards.setdefault(board_key, []).append({
            "name": e.get("name", "Card"),
            "count": e.get("count", 1),
            "isFoil": e.get("foil", False),
            "setCode": e.get("set", "TST"),
            "number": e.get("cn", "1"),
            "identifiers": {"scryfallId": e["sid"]},
        })
    return {"name": name, "type": deck_type, **boards}


@pytest.fixture
def make_precon_deck():
    """Factory fixture: build an MTGJSON-shaped deck dict for fake_mtgjson."""
    return _make_precon_deck


@pytest.fixture(autouse=True)
def _reset_all_sets_memo():
    """`scryfall.all_sets()` memoizes in-process; never let one test's set list
    leak into another."""
    from magic_manager import scryfall
    scryfall._all_sets_memo = None
    yield
    scryfall._all_sets_memo = None


@pytest.fixture(autouse=True)
def _reset_deck_list_memo():
    """`mtgjson.deck_list()` memoizes in-process too — same rule."""
    from magic_manager import mtgjson
    mtgjson._deck_list_memo = None
    yield
    mtgjson._deck_list_memo = None


@pytest.fixture(autouse=True)
def _isolated_db(tmp_path, monkeypatch):
    """No test ever opens the repo's db/magic_manager.db (absent in a fresh
    worktree, the owner's REAL collection in the main checkout): the default
    DB is a per-test throwaway. ``tmp_db`` and tests that set their own
    MAGIC_MANAGER_DB still win."""
    monkeypatch.setenv("MAGIC_MANAGER_DB", str(tmp_path / "default-db" / "magic_manager.db"))


@pytest.fixture(autouse=True)
def _isolated_scraper_health(tmp_path, monkeypatch):
    """Scraper health (docs/scraper-health.md) never touches a real status file:
    real-use reads in any test (deals, deck fetch, EDHREC) write to a temp one."""
    monkeypatch.setenv("MM_SCRAPER_HEALTH", str(tmp_path / "scraper_health-test.json"))


@pytest.fixture(autouse=True)
def _single_layout(monkeypatch):
    """Tests run in the single-file layout unless one opts into split
    (tests/test_layout.py), whatever the developer's shell exports. The hosted
    strict flag (set by a hosted ``create_app``) never leaks into the next test."""
    for var in ("MM_LAYOUT", "MM_DATA_DIR", "MM_USER"):
        monkeypatch.delenv(var, raising=False)
    from magic_manager import layout
    layout.set_strict(False)
    yield
    layout.set_strict(False)


@pytest.fixture
def split_dir(tmp_db, tmp_path, monkeypatch):
    """A split data dir (``catalog.db`` + ``users/owner.db``) made by the real
    splitter from this test's ``tmp_db`` (seed it first), and the process pointed at
    it: ``MM_LAYOUT=split``, ``MM_DATA_DIR``, no ``MAGIC_MANAGER_DB``."""
    from magic_manager import split
    data = tmp_path / "data"
    split.split(tmp_db, data)
    monkeypatch.delenv("MAGIC_MANAGER_DB")
    monkeypatch.setenv("MM_LAYOUT", "split")
    monkeypatch.setenv("MM_DATA_DIR", str(data))
    return data


@pytest.fixture(autouse=True)
def _isolated_analytics(tmp_path, monkeypatch):
    """Analytics never touches a real store or secret: each test gets its own
    analytics file and a fixed HMAC secret, the consent cache starts empty, and
    recording is OFF unless a test opts in (tests/test_analytics.py)."""
    monkeypatch.setenv("MM_ANALYTICS_DB", str(tmp_path / "analytics-test.db"))
    monkeypatch.setenv("MM_ANALYTICS_SECRET", "test-secret")
    monkeypatch.setenv("MM_ANALYTICS", "off")
    monkeypatch.delenv("MM_MODE", raising=False)
    from magic_manager.analytics import consent
    consent.clear_cache()
    yield
    consent.clear_cache()


@pytest.fixture(autouse=True)
def _isolated_auth(tmp_path, monkeypatch):
    """Sign-in never touches a real auth.db, public origin or OAuth secret: each test
    gets its own auth file; hosted tests set their own origin and providers."""
    monkeypatch.setenv("MM_AUTH_DB", str(tmp_path / "auth-test.db"))
    monkeypatch.delenv("MM_PUBLIC_ORIGIN", raising=False)
    for var in ("MM_OAUTH_DISCORD_CLIENT_ID", "MM_OAUTH_DISCORD_CLIENT_SECRET",
                "MM_OAUTH_GOOGLE_CLIENT_ID", "MM_OAUTH_GOOGLE_CLIENT_SECRET"):
        monkeypatch.delenv(var, raising=False)
