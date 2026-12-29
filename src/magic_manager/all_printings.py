"""Every paper printing Scryfall lists, whether or not its card is in the local
``cards`` table (V42 ``all_printings``, catalog).

What needs to know a card's other printings reads it here: price history (any card
has one, and "any printing" follows them all) and the card viewer's Printings tab.
It is kept apart from ``cards`` so that knowing every printing doesn't add sets to
Collection. A rebuildable cache over Scryfall's daily ``default_cards`` file.
"""
from __future__ import annotations

import json
from typing import Callable

from . import db, printing_policy, scryfall

_SOURCE_KEY = "all_printings.source"

_UPSERT = (
    "INSERT INTO all_printings (scryfall_id, oracle_id, set_code, finishes, released_at, tcgplayer_id, "
    "tcgplayer_etched_id, stands_in) VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(scryfall_id) DO UPDATE SET "
    "oracle_id = excluded.oracle_id, set_code = excluded.set_code, finishes = excluded.finishes, "
    "released_at = excluded.released_at, tcgplayer_id = COALESCE(excluded.tcgplayer_id, tcgplayer_id), "
    "tcgplayer_etched_id = COALESCE(excluded.tcgplayer_etched_id, tcgplayer_etched_id), "
    "stands_in = excluded.stands_in")


def _row(card: dict) -> tuple | None:
    if not card.get("id") or card.get("digital"):
        return None
    # Prices are for English copies; the file has another language only where no English printing exists.
    stands_in = card.get("lang", "en") == "en" and printing_policy.is_play_copy(card)
    return (card["id"], card.get("oracle_id"), (card.get("set") or "").lower(),
            json.dumps(card.get("finishes") or []), card.get("released_at"),
            card.get("tcgplayer_id"), card.get("tcgplayer_etched_id"), int(stands_in))


def refresh(*, progress: Callable[[str], None] | None = None) -> int:
    """Bring the list up to Scryfall's current file. Returns rows written; 0 when that
    file is already in. A printing that leaves the file is kept (its prices are).
    Raises ``ScryfallError`` when the file can't be had."""
    path = scryfall.bulk_file("default_cards")
    with db.transaction() as c:
        if db.catalog_setting(c, _SOURCE_KEY) == path.name:
            return 0
    n = scryfall.backfill_from_bulk(_UPSERT, _row, progress=progress, path=path)
    with db.transaction() as c:
        db.set_catalog_setting(c, _SOURCE_KEY, path.name)
    return n


def of_card(conn, scryfall_id: str) -> dict[str, dict]:
    """``{scryfall_id: {oracle_id, released_at, stands_in}}`` for every printing of
    the card behind a printing, that one included (alone when it has no card id).
    ``stands_in`` = an English play copy, so its price can stand for the card's.
    ``LookupError`` for a printing neither Scryfall's list nor ``cards`` has."""
    not_play = printing_policy.NOT_PLAY_SQL.format(a="")
    known = (f"SELECT scryfall_id, oracle_id, released_at, stands_in FROM all_printings WHERE {{0}} "
             f"UNION ALL SELECT scryfall_id, oracle_id, released_at, NOT {not_play} FROM cards WHERE {{0}} "
             f"AND scryfall_id NOT IN (SELECT scryfall_id FROM all_printings WHERE {{0}})")
    rows = conn.execute(known.format("scryfall_id = ?1"), (scryfall_id,)).fetchall()
    if not rows:
        raise LookupError(f"unknown printing {scryfall_id!r}")
    if oracle_id := rows[0]["oracle_id"]:
        rows = conn.execute(known.format("oracle_id = ?1"), (oracle_id,)).fetchall()
    return {r["scryfall_id"]: {"oracle_id": r["oracle_id"], "released_at": r["released_at"],
                               "stands_in": bool(r["stands_in"])} for r in rows}
