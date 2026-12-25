"""Find cards by catalog function, over the stored tags (V40) — offline.

What the web's *Card functions* picker reads: the catalog with how many cards do
each thing (:func:`catalog`), the cards behind a choice (:func:`cards_with`), and
the ones that fit a deck being edited (:func:`for_deck`). Tagging lives in
``card_functions``, storage in ``card_function_store``.
"""
from __future__ import annotations

import functools
from typing import Iterable, Literal

from . import card_functions as cf
from . import db

Match = Literal["any", "all"]
_CHUNK = 500


@functools.lru_cache(maxsize=1)
def _catalog() -> cf.Catalog:
    """The TOML catalog, read once per process (compiling its rules takes a moment)."""
    return cf.load_catalog()


def catalog() -> dict:
    """``{synced, families: [{id, label, functions: [{id, label, about, depth, cards,
    owned}]}]}`` in catalog order. ``depth`` = how many functions sit above it;
    ``cards`` = cards in all of Magic, ``owned`` = different cards you own.
    Functions no card has are left out; ``synced`` is False until the tags are stored."""
    with db.connect() as conn:
        counts = {fid: (n, own) for fid, n, own in conn.execute(
            """SELECT t.function_id, COUNT(*), COUNT(o.oracle_id) FROM card_function_tags t
               LEFT JOIN (SELECT DISTINCT c.oracle_id FROM inventory i JOIN cards c ON c.scryfall_id = i.scryfall_id
                          WHERE i.quantity > 0) o ON o.oracle_id = t.oracle_id
               GROUP BY t.function_id""")}
    cat = _catalog()
    families: dict[str, dict] = {f.id: {"id": f.id, "label": f.label, "functions": []} for f in cat.families.values()}
    for fn in cat.functions.values():
        if fn.id in counts:
            n, own = counts[fn.id]
            families[fn.family]["functions"].append(
                {"id": fn.id, "label": fn.label, "about": fn.about,
                 "depth": len(cat.ancestors(fn.id)), "cards": n, "owned": own})
    return {"synced": bool(counts), "families": [f for f in families.values() if f["functions"]]}


def cards_with(ids: Iterable[str], match: Match = "any") -> tuple[list[str], set[str]]:
    """The cards doing any / all of these functions → ``(ids the catalog knows,
    oracle_ids)``. Unknown ids are skipped, so an old link still works."""
    known = [i for i in dict.fromkeys(ids) if i in _catalog().functions]
    if not known:
        return [], set()
    need = len(known) if match == "all" else 1
    with db.connect() as conn:
        rows = conn.execute(
            f"SELECT oracle_id FROM card_function_tags WHERE function_id IN ({','.join('?' * len(known))}) "
            "GROUP BY oracle_id HAVING COUNT(*) >= ?", (*known, need))
        return known, {r[0] for r in rows}


def _popularity(conn, oids: list[str], leaders: set[str]) -> dict[str, tuple[float, int]]:
    """``{oracle_id: (share of the commander's decks running it, decks across every
    commander page read so far)}`` from the EDHREC pages already cached; never fetches."""
    lead = sorted(leaders)
    # EDHREC lists a card under several headings of one page: count each page once.
    share = (f"MAX(CASE WHEN commander_oracle_id IN ({','.join('?' * len(lead))}) THEN pct END)"
             if lead else "NULL")
    out: dict[str, tuple[float, int]] = {}
    for i in range(0, len(oids), _CHUNK):
        part = oids[i:i + _CHUNK]
        for oid, pct, decks in conn.execute(
                f"SELECT card_oracle_id, {share}, SUM(decks) FROM ("
                "SELECT card_oracle_id, commander_oracle_id, MAX(inclusion_pct) pct, MAX(num_decks) decks "
                f"FROM edhrec_commander_cards WHERE card_oracle_id IN ({','.join('?' * len(part))}) "
                "GROUP BY card_oracle_id, commander_oracle_id) GROUP BY card_oracle_id", (*lead, *part)):
            out[oid] = (pct or 0.0, decks or 0)
    return out


def for_deck(slug: str, draft, ids: Iterable[str], *, match: Match = "any", q: str = "",
             unused_only: bool = False, limit: int = 100) -> dict:
    """Cards doing these functions that can go in the deck being edited (``draft`` =
    its unsaved ``deck_edit.DraftCard`` rows): legal in its format and within the
    commander's colours — the Earmarked tab's rule. ``q`` narrows by name. Order:
    cards you have unused, then owned, then the rest; within each, how often this
    commander's decks run it, then popularity, then name.

    Returns ``{functions, rule, total, cards: [{printing, owned, free,
    inclusion_pct}]}`` (``total`` counts past ``limit``). Only cards with a local
    printing can be judged, so the others are left out."""
    from . import addcards, card_earmarks, deck_edit

    known, oids = cards_with(ids, match)
    rules = card_earmarks.deck_rules(slug, draft)
    needle = q.strip().lower()
    with db.connect() as conn:
        facts = card_earmarks.oracle_facts(conn, sorted(oids))
        fits = [o for o, f in facts.items() if needle in f["name"].lower()
                and not card_earmarks.blockers(rules.format or None, rules.commander_ci, f)]
        popular = _popularity(conn, fits, rules.leaders)
    pick, owned_by_oracle, free = deck_edit.usable_printings(fits)
    rows = []
    for o in fits:
        if o not in pick:      # digital-only or tokens: no printing to add
            continue
        mine = owned_by_oracle.get(o, [])
        rows.append((o, sum(n for _, n in mine), sum(free.get(s, 0) for s, _ in mine)))
    if unused_only:
        rows = [r for r in rows if r[2] > 0]

    def rank(row):
        o, own, unused = row
        pct, decks = popular.get(o, (0.0, 0))
        return (unused == 0, own == 0, -pct, -decks, facts[o]["name"])

    rows.sort(key=rank)
    page = rows[:limit]
    printings = addcards.printings_for_ids(pick[o] for o, *_ in page)
    return {"functions": known, "rule": rules.words, "total": len(rows), "cards": [
        {"printing": printings[pick[o]], "owned": own, "free": unused,
         "inclusion_pct": popular.get(o, (0.0, 0))[0] or None}
        for o, own, unused in page if pick[o] in printings]}
