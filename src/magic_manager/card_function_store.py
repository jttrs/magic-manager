"""The stored card-function tags (V40, catalog table ``card_function_tags``).

A rebuildable cache of :func:`card_functions.tag_all` over Scryfall's daily
``oracle_cards`` file: one row per card (oracle id) and function, the parent and
implied functions included (``direct = 0``), so "every card with ``sacrifice``"
is one indexed lookup. ``config/card_functions.toml`` stays the source of the
functions themselves (labels, roles, hierarchy).

:func:`sync` re-derives the whole table when the card file, the catalog or the
tagging code changed since it was built (``catalog_settings['card_functions.source']``).
"""
from __future__ import annotations

import json
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import card_functions as cf
from . import db, scryfall

SOURCE_KEY = "card_functions.source"


@dataclass(frozen=True)
class SyncResult:
    source: str              # the oracle_cards file the tags were read from
    cards: int               # cards with at least one function
    tags: int                # rows, inherited functions included
    skipped: bool = False    # already current: nothing was rewritten


@dataclass(frozen=True)
class Status:
    source: str | None       # None: never built
    cards: int
    tags: int
    rules_current: bool      # built by today's catalog and tagging code


def rules_fingerprint(catalog: cf.Catalog | None = None) -> str:
    """Changes with the catalog's rules or the tagging code (a normalizer edit
    retags cards without touching the catalog). ``scryfall.iter_bulk``, which only
    reads the file, is not covered: rebuild with ``refresh`` after changing it."""
    code = zlib.crc32(Path(cf.__file__).read_bytes())
    return f"{cf.catalog_fingerprint(catalog or cf.load_catalog())}-{code:08x}"


def _built_from(conn) -> dict:
    """What built the table; ``{}`` when never built or unreadable (→ rebuild)."""
    try:
        built = json.loads(db.catalog_setting(conn, SOURCE_KEY) or "{}")
    except json.JSONDecodeError:
        return {}
    return built if isinstance(built, dict) else {}


def _counts(conn) -> tuple[int, int]:
    return tuple(conn.execute(
        "SELECT COUNT(DISTINCT oracle_id), COUNT(*) FROM card_function_tags").fetchone())


def status() -> Status:
    """What the table holds and whether today's rules built it (offline)."""
    with db.connect() as conn:
        built, (cards, tags) = _built_from(conn), _counts(conn)
    return Status(built.get("file"), cards, tags, built.get("rules") == rules_fingerprint())


def sync(*, refresh: bool = False, progress: Callable[[str], None] | None = None) -> SyncResult:
    """Tag every card and replace the table in one transaction (~1 min; the
    tagging runs before the transaction opens). Skipped when the same card file
    and rules already built it; ``refresh`` re-reads Scryfall's file listing and
    always rebuilds."""
    say = progress or (lambda _m: None)
    say("Resolving Scryfall oracle_cards bulk file…")
    path = scryfall.bulk_file("oracle_cards", refresh=refresh)
    catalog = cf.load_catalog()
    built = {"file": path.name, "rules": rules_fingerprint(catalog)}
    if not refresh:
        with db.connect() as conn:
            cards, tags = _counts(conn)
            if tags and _built_from(conn) == built:
                return SyncResult(path.name, cards, tags, skipped=True)
    say("Tagging every card (about a minute)…")
    rows = [(fn, oid, int(not e.via))
            for oid, found in cf.load_tagged(path, catalog=catalog).tags.items()
            for fn, e in found.items()]
    if not rows:
        raise scryfall.ScryfallError(f"no card in {path.name} has a function — kept the stored tags")
    say(f"Writing {len(rows)} tags…")
    with db.transaction() as conn:
        conn.execute("DELETE FROM card_function_tags")
        conn.executemany(
            "INSERT INTO card_function_tags (function_id, oracle_id, direct) VALUES (?, ?, ?)", rows)
        db.set_catalog_setting(conn, SOURCE_KEY, json.dumps(built))
    return SyncResult(path.name, len({oid for _, oid, _ in rows}), len(rows))
