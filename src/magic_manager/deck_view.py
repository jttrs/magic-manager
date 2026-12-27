"""Deck Manager engine: summaries of every tracked deck and one deck's cards
with exact printings and owned / pledged / free counts.

Single source of truth behind :mod:`magic_manager.api.decks`.
"""
from __future__ import annotations

import json

from . import addcards, db, decks, inventory, mtgjson, printing_policy, scryfall
from .decks import _BOARD_ORDER_SQL

# Per-deck aggregates over the CURRENT version's non-token rows, set-based.
# shown: the printing standing for each any-printing row (printing_policy.shown, as
# JSON [deck_id, stored id, board, finish, face's id, value of all its copies]) — its art
# and value replace the stored ones.
# The CASTs matter: without a type SQLite can't index the lookup and scans it per row.
# image: the commander's art if any, else the priciest card's (window function).
# playable: the copies a Build pledges (no maybeboard) — pledged_pct's denominator.
_PLAYABLE_SQL = ",".join(f"'{b}'" for b in decks.PLAYABLE_BOARDS)
_SUMMARY_SQL = """
WITH shown AS MATERIALIZED (
    SELECT CAST(json_extract(value, '$[0]') AS INTEGER) AS deck_id, CAST(json_extract(value, '$[1]') AS TEXT) AS sid,
           CAST(json_extract(value, '$[2]') AS TEXT) AS board,
           CAST(json_extract(value, '$[3]') AS TEXT) AS finish,
           CAST(json_extract(value, '$[4]') AS TEXT) AS shown_sid, json_extract(value, '$[5]') AS total
    FROM json_each(?)
), rows_ AS MATERIALIZED (
    SELECT d.deck_id, dc.board, dc.count, c.name, c.image_uri, s.shown_sid,
           COALESCE(CASE WHEN s.sid IS NOT NULL THEN s.total / dc.count
                         WHEN dc.finish = 'foil' THEN c.prices_usd_foil ELSE c.prices_usd END, 0) AS unit
    FROM decks d
    JOIN deck_cards dc ON dc.deck_version_id = d.current_version_id AND dc.board != 'token'
    JOIN cards c ON c.scryfall_id = dc.scryfall_id
    LEFT JOIN shown s ON s.deck_id = d.deck_id AND s.sid = dc.scryfall_id
                      AND s.board = dc.board AND s.finish = dc.finish
    {where}
), agg AS (
    SELECT deck_id, SUM(count) AS cards, SUM(count * unit) AS value,
           SUM(CASE WHEN board IN ({playable}) THEN count ELSE 0 END) AS playable
    FROM rows_ GROUP BY deck_id
), img AS (
    SELECT deck_id, image_uri, shown_sid FROM (
        SELECT deck_id, image_uri, shown_sid,
               ROW_NUMBER() OVER (PARTITION BY deck_id
                                  ORDER BY (board = 'commander') DESC, unit DESC) AS rn
        FROM rows_ WHERE image_uri IS NOT NULL OR shown_sid IS NOT NULL
    ) WHERE rn = 1
), cmdr AS (
    SELECT deck_id, json_group_array(DISTINCT name) AS names
    FROM rows_ WHERE board = 'commander' GROUP BY deck_id
), need AS (
    SELECT d.deck_id, {key} AS k, SUM(dc.count) AS n
    FROM decks d
    JOIN deck_cards dc ON dc.deck_version_id = d.current_version_id AND dc.board IN ({playable})
    JOIN cards c ON c.scryfall_id = dc.scryfall_id
    JOIN (SELECT DISTINCT deck_id FROM deck_assignments) held ON held.deck_id = d.deck_id
    {where}
    GROUP BY 1, 2
), pl AS (
    -- Pledged copies that fill a playable slot (maybe/token pledges don't count), capped per
    -- printing — per card in a deck that takes any printing (decks.deck_assign_batch's cap).
    SELECT a.deck_id, SUM(MIN(a.n, need.n)) AS pledged
    FROM (SELECT d.deck_id, {key} AS k, SUM(dc.count) AS n
          FROM deck_assignments dc JOIN decks d ON d.deck_id = dc.deck_id
          JOIN cards c ON c.scryfall_id = dc.scryfall_id GROUP BY 1, 2) a
    JOIN need ON need.deck_id = a.deck_id AND need.k = a.k
    GROUP BY a.deck_id
)
SELECT d.deck_id, d.slug, d.name, d.format, d.precon_state, d.source_precon_file_name,
       d.source, d.author, d.source_set_code, d.kind, {policy} AS printing_policy,
       COALESCE(agg.cards, 0) AS cards, COALESCE(agg.value, 0) AS value, COALESCE(agg.playable, 0) AS playable,
       COALESCE(pl.pledged, 0) AS pledged, COALESCE(sc.image_uri, img.image_uri) AS image_uri, cmdr.names AS commanders
FROM decks d
LEFT JOIN agg ON agg.deck_id = d.deck_id
LEFT JOIN img ON img.deck_id = d.deck_id
LEFT JOIN cards sc ON sc.scryfall_id = img.shown_sid
LEFT JOIN cmdr ON cmdr.deck_id = d.deck_id
LEFT JOIN pl ON pl.deck_id = d.deck_id
{dwhere}
"""


def _precon_index() -> dict[str, dict]:
    try:
        return mtgjson._decklist_by_filename()
    except Exception:
        return {}


def _sets_index() -> dict[str, dict]:
    try:
        return {s["code"].lower(): s for s in scryfall.all_sets() if s.get("code")}
    except Exception:
        return {}


# Deck type = the game format the deck is built for. Scryfall's format keys
# (legalities) plus deck-builder spellings; precons without a format fall back to
# their MTGJSON product type. Labels are what the UI filters and groups on.
_FORMAT_LABEL = {
    "commander": "Commander", "edh": "Commander", "duel": "Commander",
    "brawl": "Brawl", "standardbrawl": "Brawl", "historicbrawl": "Brawl",
    "paupercommander": "Pauper Commander", "pdh": "Pauper Commander",
    "oathbreaker": "Oathbreaker", "predh": "Commander",
    "standard": "Standard", "future": "Standard", "pioneer": "Pioneer",
    "modern": "Modern", "legacy": "Legacy", "vintage": "Vintage",
    "pauper": "Pauper", "premodern": "Premodern", "oldschool": "Old School",
    "historic": "Arena", "timeless": "Arena", "alchemy": "Arena", "explorer": "Arena", "gladiator": "Arena",
    "penny": "Penny Dreadful", "jumpstart": "Jumpstart",
    "limited": "Limited", "draft": "Limited", "sealed": "Limited", "cube": "Cube",
}
_PRODUCT_TYPE_LABEL = {
    "Commander Deck": "Commander", "Brawl Deck": "Brawl", "Jumpstart": "Jumpstart",
    "Enemy Deck": "Archenemy", "Archenemy Deck": "Archenemy", "Planechase Deck": "Planechase",
    "Secret Lair Drop": "Secret Lair", "Bundle Land Pack": "Land pack",
    "Challenger Deck": "Standard", "Game Night Deck": "Game Night", "Clash Pack": "Starter / intro",
    "Box Set": "Starter / intro", "Starter Kit": "Starter / intro", "Starter Deck": "Starter / intro",
    "Theme Deck": "Starter / intro", "Welcome Deck": "Starter / intro", "Intro Pack": "Starter / intro",
    "Planeswalker Deck": "Starter / intro", "Duel Deck": "Starter / intro", "Guild Kit": "Starter / intro",
}


def deck_type(fmt: str | None, product_type: str | None, *, has_commander: bool = False) -> str:
    """One label for what kind of deck this is (see ``_FORMAT_LABEL``). A deck with no
    format or known product type (deck sites often don't say) is Commander when it has one."""
    key = (fmt or "").strip().lower().replace(" ", "").replace("_", "").replace("-", "")
    if key:
        return _FORMAT_LABEL.get(key, (fmt or "").strip().title())
    return _PRODUCT_TYPE_LABEL.get(product_type or "", "Commander" if has_commander else "Other")


def _summaries(where: str = "", params: tuple = ()) -> list[dict]:
    """One summary per deck ROW matching ``where`` (a SQL predicate on ``d``)."""
    clause = f"WHERE {where}" if where else ""
    policy = printing_policy.EFFECTIVE_SQL
    sql = _SUMMARY_SQL.format(
        where=clause, dwhere=clause, playable=_PLAYABLE_SQL, policy=policy,
        key=f"CASE WHEN {policy} = 'exact' THEN dc.scryfall_id ELSE COALESCE(c.oracle_id, dc.scryfall_id) END")
    with db.connect() as conn:
        ids = [r[0] for r in conn.execute(f"SELECT d.deck_id FROM decks d {clause}", params)] if where else None
        shown = [[*key, parts[0][0].scryfall_id, float(sum((p.usd or 0) * n for p, n in parts))]
                 for key, parts in printing_policy.shown(conn, ids).items()]
        rows = conn.execute(sql, (json.dumps(shown), *params * 3)).fetchall()
    precons, sets = _precon_index(), _sets_index()
    out = []
    for r in rows:
        fn = r["source_precon_file_name"]
        entry = precons.get(fn) if fn else None
        if fn:
            origin, source = "precon", (entry or {}).get("type")
            code = ((entry or {}).get("code") or "").lower() or None
            released = (entry or {}).get("releaseDate")
        else:
            origin = "import" if r["source"] else "custom"
            source = r["source"] or None
            code = (r["source_set_code"] or "").lower() or None
            released = None
        sset = sets.get(code) if code else None
        released = released or (sset or {}).get("released_at")
        commanders = sorted(json.loads(r["commanders"])) if r["commanders"] else []
        cards, playable = int(r["cards"]), int(r["playable"])
        out.append({
            "slug": r["slug"], "name": r["name"], "format": r["format"],
            "deck_type": deck_type(r["format"], source if origin == "precon" else None, has_commander=bool(commanders)),
            "commanders": commanders,
            "state": r["precon_state"], "origin": origin, "source": source,
            "author": r["author"], "set_code": code,
            "set_name": (sset or {}).get("name"), "released": released,
            "cards": cards, "value_usd": round(float(r["value"]), 2),
            "pledged_pct": round(100.0 * min(1, r["pledged"] / playable), 1) if playable else 0.0,
            "image_uri": r["image_uri"], "file_name": fn, "printing_policy": r["printing_policy"],
            "_kind": r["kind"], "_recipe": fn or r["slug"],
        })
    return out


def _group(rows: list[dict]) -> list[dict]:
    """Collapse deck rows into recipes: precon copies of one fileName become one
    summary (built/loose counts, every copy's slug); the representative is the
    first copy, built ones first then by slug. Recipe facts are identical across
    copies, so every other field comes from the representative."""
    groups: dict[str, list[dict]] = {}
    for r in sorted(rows, key=lambda r: (r["state"] != "built", r["slug"])):
        groups.setdefault(r["_recipe"], []).append(r)
    out = []
    for copies in groups.values():
        built = sum(1 for c in copies if c["state"] == "built")
        rep = {k: v for k, v in copies[0].items() if not k.startswith("_")}
        rep.update(built=built, loose=len(copies) - built, slugs=[c["slug"] for c in copies],
                   state="built" if built else "deconstructed")
        out.append(rep)
    return out


def deck_summaries() -> list[dict]:
    """Playable recipes only (kind='deck'), precon copies grouped."""
    if decks.unclassified_precon_count():
        decks.backfill_kinds()  # lazy one-off: rows predating V29 have no kind yet
    out = _group([r for r in _summaries("d.kind = 'deck'")])
    out.sort(key=lambda d: d["name"])
    out.sort(key=lambda d: d["released"] or "", reverse=True)
    # released desc with nulls last (stable: name order kept within ties)
    out.sort(key=lambda d: d["released"] is None)
    return out


def deck_detail(slug: str) -> dict:
    with db.connect() as conn:
        row = conn.execute("SELECT source_precon_file_name FROM decks WHERE slug = ?", (slug,)).fetchone()
    if row is None:
        raise LookupError(f"deck with slug {slug!r} not found")
    fn = row["source_precon_file_name"]
    # The whole recipe group (any copy, pool or deck), so the inspector shows ×built/×loose.
    found = _group(_summaries("d.source_precon_file_name = ?", (fn,)) if fn
                   else _summaries("d.slug = ?", (slug,)))
    with db.connect() as conn:
        deck_id = conn.execute("SELECT deck_id FROM decks WHERE slug = ?", (slug,)).fetchone()[0]
        rows = conn.execute(
            f"""
            SELECT dc.scryfall_id, dc.board, dc.finish, dc.count, dc.keep_exact, c.type_line, c.cmc,
                   c.color_identity, c.name, c.oracle_id,
                   (SELECT COALESCE(SUM(a.count), 0) FROM deck_assignments a
                     WHERE a.deck_id = d.deck_id AND a.scryfall_id = dc.scryfall_id) AS pledged_here
            FROM decks d
            JOIN deck_cards dc ON dc.deck_version_id = d.current_version_id
            JOIN cards c ON c.scryfall_id = dc.scryfall_id
            WHERE d.deck_id = ?
            ORDER BY {_BOARD_ORDER_SQL.replace('board', 'dc.board')}, c.cmc, c.name
            """,
            (deck_id,),
        ).fetchall()
        shown = printing_policy.shown(conn, [deck_id])
        quantities = inventory.card_quantities((r["oracle_id"] for r in rows), conn=conn)
        pledged_card = dict(conn.execute(
            "SELECT c.oracle_id, SUM(a.count) FROM deck_assignments a JOIN cards c ON c.scryfall_id = a.scryfall_id "
            "WHERE a.deck_id = ? GROUP BY c.oracle_id", (deck_id,)).fetchall())
    sids = [r["scryfall_id"] for r in rows]
    printings = addcards.printings_for_ids([*sids, *(parts[0][0].scryfall_id for parts in shown.values())])
    free = inventory.free_quantities(sids)
    cards = []
    for r in rows:
        sid = r["scryfall_id"]
        if sid not in printings:
            continue
        # Any printing fills this row: it shows its stand-in, and counts every copy of the card.
        parts = shown.get((deck_id, sid, r["board"], r["finish"]))
        pick = parts[0][0] if parts else None
        own, free_card = quantities.get(r["oracle_id"], (0, 0))
        cards.append({
            "keep_exact": bool(r["keep_exact"]),
            "shown": printings.get(pick.scryfall_id) if pick else None,
            "shown_finish": pick.finish if pick else None,
            "owned": own if pick else sum((printings[sid].get("owned") or {}).values()),
            "printing": printings[sid], "board": r["board"], "finish": r["finish"],
            "count": r["count"], "type_line": r["type_line"], "cmc": r["cmc"],
            "color_identity": json.loads(r["color_identity"]) if r["color_identity"] else [],
            "pledged_here": pledged_card.get(r["oracle_id"], 0) if pick else r["pledged_here"],
            "free": free_card if pick else free.get(sid, 0),
        })
    with db.connect() as conn:
        vid = conn.execute("SELECT current_version_id FROM decks WHERE slug = ?", (slug,)).fetchone()[0]
    return {"deck": found[0], "cards": cards, "version_id": vid, "editable": not fn}
