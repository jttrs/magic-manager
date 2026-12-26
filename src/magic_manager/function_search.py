"""Find cards by catalog function, over the stored tags (V40) — offline.

What the web's *Card functions* picker reads: the catalog with how many cards do
each thing (:func:`catalog`), the cards behind a choice (:func:`cards_with`), and
the ones that fit a deck being edited (:func:`for_deck`); and for the card inspector,
the cards that do the same things as a card (:func:`similar_to`). Tagging lives in
``card_functions``, storage in ``card_function_store``.
"""
from __future__ import annotations

import functools
import json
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


SIMILAR_MIN = 0.3        # below this two cards share little more than a broad parent function
_TYPES = ("Creature", "Instant", "Sorcery", "Artifact", "Enchantment", "Planeswalker", "Land", "Battle")


def _similar_scores(conn, oracle_id: str) -> dict[str, float]:
    """``{oracle_id: score}`` over the stored tags: the weighted Jaccard of
    ``card_functions.similar`` (a test holds the two together)."""
    w = f"CASE WHEN direct THEN {cf.DIRECT_WEIGHT} ELSE {cf.INHERITED_WEIGHT} END"
    mine = dict(conn.execute(f"SELECT function_id, {w} FROM card_function_tags WHERE oracle_id = ?", (oracle_id,)))
    if not mine:
        return {}
    inter: dict[str, float] = {}
    for oid, fid, weight in conn.execute(
            f"SELECT oracle_id, function_id, {w} FROM card_function_tags "
            f"WHERE function_id IN ({','.join('?' * len(mine))}) AND oracle_id <> ?", (*mine, oracle_id)):
        inter[oid] = inter.get(oid, 0.0) + min(mine[fid], weight)
    total = dict(conn.execute(f"SELECT oracle_id, SUM({w}) FROM card_function_tags GROUP BY oracle_id"))
    own = sum(mine.values())
    return {o: round(i / (own + total[o] - i), 3) for o, i in inter.items()}      # max(a,b) = a + b - min(a,b)


def _traits(conn, oids: list[str]) -> dict[str, dict]:
    """Name, card types, colours and mana value per card with a local printing."""
    out: dict[str, dict] = {}
    for i in range(0, len(oids), _CHUNK):
        part = oids[i:i + _CHUNK]
        for r in conn.execute(
                "SELECT oracle_id, name, type_line, cmc, color_identity FROM cards "
                f"WHERE oracle_id IN ({','.join('?' * len(part))}) AND is_token = 0 GROUP BY oracle_id", part):
            types = (r["type_line"] or "").split(" // ")[0]
            out[r["oracle_id"]] = {"name": r["name"], "types": {t for t in _TYPES if t in types},
                                   "ci": set(json.loads(r["color_identity"] or "[]")), "cmc": r["cmc"] or 0.0}
    return out


def _main_functions(conn, oracle_id: str) -> list[str]:
    """What a card's own text does, without the broader functions those already mean."""
    cat = _catalog()
    direct = [f for f, in conn.execute(
        "SELECT function_id FROM card_function_tags WHERE oracle_id = ? AND direct = 1", (oracle_id,))
        if f in cat.functions]
    implied = {i for f in direct for i in cat.implied(f)}
    return [f for f in cat.functions if f in direct and f not in implied]


def _card_of(conn, scryfall_id: str) -> str | None:
    """The oracle id behind a printing. A reversible printing ("X // X") has none of
    its own, so it goes by its front's name. Raises ``LookupError`` when unknown."""
    row = conn.execute("SELECT oracle_id, name FROM cards WHERE scryfall_id = ?", (scryfall_id,)).fetchone()
    if row is None:
        raise LookupError(f"unknown printing {scryfall_id!r}")
    if row["oracle_id"]:
        return row["oracle_id"]
    other = conn.execute("SELECT oracle_id FROM cards WHERE name = ? AND oracle_id IS NOT NULL AND is_token = 0 LIMIT 1",
                         (row["name"].split(" // ")[0],)).fetchone()
    return other["oracle_id"] if other else None


def similar_to(scryfall_id: str, *, owned_only: bool = False, limit: int = 6) -> dict:
    """Cards that do the same things as this printing's card, closest first. Cards
    tied on functions (many share one) go by card type, then colours, mana value and
    popularity. Only cards with a local printing are listed.

    Returns ``{synced, functions: [label], more, cards: [{printing, owned, free,
    same, shared: [label]}]}``: ``functions`` = what the card does (empty when the
    catalog has none for it), ``same`` = that card does exactly this, ``shared`` =
    which of ``functions`` it does. Raises ``LookupError`` for an unknown printing."""
    from . import addcards, deck_edit

    cat = _catalog()
    with db.connect() as conn:
        target = _card_of(conn, scryfall_id)
        synced = conn.execute("SELECT 1 FROM card_function_tags LIMIT 1").fetchone() is not None
        mine = _main_functions(conn, target) if target else []
        scores = {o: s for o, s in _similar_scores(conn, target).items() if s >= SIMILAR_MIN} if mine else {}
        if owned_only and scores:
            have = {r[0] for r in conn.execute(
                "SELECT DISTINCT c.oracle_id FROM inventory i JOIN cards c ON c.scryfall_id = i.scryfall_id "
                "WHERE i.quantity > 0")}
            scores = {o: s for o, s in scores.items() if o in have}
        me = _traits(conn, [target]).get(target) if target else None
        tiers: dict[float, list[str]] = {}
        for o, s in scores.items():
            tiers.setdefault(s, []).append(o)

        ranked: list[str] = []
        pick: dict[str, str] = {}
        owned_by: dict[str, list[tuple[str, int]]] = {}
        free: dict[str, int] = {}
        for s in sorted(tiers, reverse=True):          # best tier first: details are read only as far as needed
            traits = _traits(conn, tiers[s])
            popular = _popularity(conn, list(traits), set())

            def closeness(o: str):
                t = traits[o]
                if me is None:
                    return (0.0, 0, 0.0, -popular.get(o, (0, 0))[1], t["name"])
                types = len(me["types"] & t["types"]) / (len(me["types"] | t["types"]) or 1)
                return (-types, len(me["ci"] ^ t["ci"]), abs(me["cmc"] - t["cmc"]),
                        -popular.get(o, (0, 0))[1], t["name"])

            order = sorted(traits, key=closeness)
            for i in range(0, len(order), limit + 1):  # a card with no printing to show is skipped
                p, own, fr = deck_edit.usable_printings(order[i:i + limit + 1])
                pick |= p
                owned_by |= own
                free |= fr
                ranked += [o for o in order[i:i + limit + 1] if o in p]
                if len(ranked) > limit:
                    break
            if len(ranked) > limit:
                break
        page = ranked[:limit]
        does: dict[str, set[str]] = {o: set() for o in (*page, target)}
        for o, f in conn.execute(
                f"SELECT oracle_id, function_id FROM card_function_tags WHERE oracle_id IN ({','.join('?' * len(does))})",
                tuple(does)):
            does[o].add(f)
    printings = addcards.printings_for_ids(pick[o] for o in page)

    def labels(fids) -> list[str]:      # two families can name a function alike
        return list(dict.fromkeys(cat.functions[f].label for f in fids))

    return {"synced": synced, "functions": labels(mine), "more": len(ranked) > limit, "cards": [
        {"printing": printings[pick[o]], "owned": sum(n for _, n in owned_by.get(o, [])),
         "free": sum(free.get(s, 0) for s, _ in owned_by.get(o, [])), "same": does[o] == does[target],
         "shared": labels(f for f in mine if f in does[o])}
        for o in page if pick[o] in printings]}
