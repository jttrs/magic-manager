"""Find cards by catalog function, over the stored tags (V40) — offline.

What the web's *Card functions* picker reads: the catalog with how many cards do
each thing (:func:`catalog`), the cards behind a choice (:func:`cards_with`), and
the ones that fit a deck being edited (:func:`for_deck`); and for the card inspector,
the cards that do the same things as a card (:func:`similar_to`); for Explore, the
cards that suit a commander by what it does (:func:`for_commander`). Tagging lives in
``card_functions``, storage in ``card_function_store``.
"""
from __future__ import annotations

import functools
import json
import math
from typing import Iterable, Literal

from . import card_functions as cf
from . import all_printings, db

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
    return [f for f in cat.functions if f in set(cf.most_specific(direct, cat))]


def _card_of(conn, scryfall_id: str) -> str | None:
    """The oracle id behind a printing. A reversible printing ("X // X") has none of
    its own, so it goes by its front's name. Raises ``LookupError`` when unknown."""
    row = conn.execute("SELECT oracle_id, name FROM cards WHERE scryfall_id = ?", (scryfall_id,)).fetchone()
    if row is None:
        row = all_printings.shown(conn, [scryfall_id]).get(scryfall_id)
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


Own = Literal["all", "owned", "unused"]
_RELATIONS = ("same", "payoff", "enabler")


def _leaders(name: str) -> tuple[str, list[str]]:
    """A commander's name, or a partner pairing ("A // B"), as ``(name, oracle ids)``.
    Local cards only. Raises ``LookupError`` when it isn't one."""
    from . import edhrec, explore

    name = name.strip()
    row = explore.local_row(name)
    rows = [row] if row else [explore.local_row(half) for half in edhrec.partner_halves(name) or ()]
    if not rows or not all(rows):
        raise LookupError(f"{name} isn't in your card catalog yet: sync its set first")
    return row["name"] if row else name, [r["oracle_id"] for r in rows if r["oracle_id"]]


def for_commander(name: str, *, skip: Iterable[str] = (), only: Iterable[str] = (), own: Own = "all",
                  q: str = "", limit: int = 24) -> dict:
    """Cards that suit a commander by what its text does: the engine of ``mm functions
    commander`` over the stored tags, for a page. One section per function the commander
    has (``same``) or that ``pairs_with`` links to one of those (``payoff`` / ``enabler``),
    narrowest first; a linked group covers its members, so they get no section of their
    own. Cards are Commander-legal and within its colours, ordered by how often its decks
    run them, then popularity, then name (both from EDHREC pages already read).

    ``best`` = cards doing two or more of these things, rarer functions counting more
    (flying says little about a card, proliferate a lot). ``skip`` = functions of the
    commander to ignore; ``only`` = the sections to return (then without ``best``; ids that
    aren't this commander's are ignored);
    ``own`` and ``q`` narrow the cards; ``limit`` = cards per section.

    Returns ``{synced, name, rule, functions: [{id, label, on}], best: {total, cards},
    sections: [{id, label, about, relation, because: [label], total, cards}], cards:
    {oracle_id: {printing, owned, free, inclusion_pct, does: [label]}}}`` where each
    ``cards`` list holds oracle ids. Raises ``LookupError`` for an unknown card."""
    from . import addcards, card_earmarks, deck_edit

    cat = _catalog()
    title, leaders = _leaders(name)
    skip, only, needle = set(skip), set(only), q.strip().lower()
    with db.connect() as conn:
        synced = conn.execute("SELECT 1 FROM card_function_tags LIMIT 1").fetchone() is not None
        mine = cf.most_specific(dict.fromkeys(f for o in leaders for f in _main_functions(conn, o)), cat)
        off = {cat.functions[f].label for f in skip if f in cat.functions}
        used = [f for f in mine if cat.functions[f].label not in off]
        links = cf.commander_links(used, cat)
        # What the commander does is listed as itself, never again as a link to one of its other functions.
        linked = [g for g in links if g not in mine]
        wanted = used + [g for g in linked if not set(cat.implied(g)) & set(linked)]
        members: dict[str, set[str]] = {g: set() for g in wanted}
        for fid, oid in conn.execute(
                f"SELECT function_id, oracle_id FROM card_function_tags WHERE function_id IN ({','.join('?' * len(wanted))})",
                wanted):
            members[fid].add(oid)
        # Two families can have a function by the same name (extra land drops): one section, counted once.
        first: dict[str, str] = {}
        for g in list(wanted):
            keep = first.setdefault(cat.functions[g].label, g)
            if keep != g:
                members[keep] |= members.pop(g)
                links[keep] += [f for f in links[g] if f not in links[keep]]
                wanted.remove(g)
        only &= set(wanted)
        facts = card_earmarks.oracle_facts(conn, sorted(set().union(*members.values(), leaders)))
        colours = {c for o in leaders if o in facts for c in facts[o]["ci"]}
        fits = {o for o, f in facts.items()
                if o not in leaders and not card_earmarks.blockers("commander", colours, f)}
        # How telling a function is, over every card that fits, so the filters below don't move the ranking.
        telling = {g: math.log(len(fits) / n) for g, os in members.items() if (n := len(os & fits))}
        shown = {o for o in fits if needle in facts[o]["name"].lower()}
        if own != "all":
            mine_owned = {r[0] for r in conn.execute(
                "SELECT DISTINCT c.oracle_id FROM inventory i JOIN cards c ON c.scryfall_id = i.scryfall_id "
                "WHERE i.quantity > 0")}
            shown &= mine_owned
        if own == "unused":
            _, owned_by, free = deck_edit.usable_printings(sorted(shown))
            shown = {o for o in shown if any(free.get(s, 0) for s, _ in owned_by.get(o, []))}
        popular = _popularity(conn, sorted(shown), set(leaders))

    def rank(o: str):
        pct, decks = popular.get(o, (0.0, 0))
        return (-pct, -decks, facts[o]["name"])

    does: dict[str, list[str]] = {}
    for g in wanted:
        for o in members[g] & shown:
            does.setdefault(o, []).append(g)
    does = {o: cf.most_specific(gs, cat) for o, gs in does.items()}
    best = sorted((o for o, gs in does.items() if len(gs) > 1),
                  key=lambda o: (-round(sum(telling[g] for g in does[o])), *rank(o)))

    sections = []
    for g in wanted:
        hits = sorted(members[g] & shown, key=rank)
        if members[g] & fits and (not only or g in only):     # listed even when a filter empties it
            sections.append((g, cf.commander_relation(g, mine, cat), len(members[g] & fits), hits))
    sections.sort(key=lambda s: (_RELATIONS.index(s[1]), s[2]))
    listed = dict.fromkeys(o for *_, hits in sections for o in hits[:limit])
    if not only:
        listed |= dict.fromkeys(best[:limit])
    pick, owned_by, free = deck_edit.usable_printings(listed)
    printings = addcards.printings_for_ids(pick.values())

    def label(g: str) -> str:
        return cat.functions[g].label

    cards = {o: {"printing": printings[pick[o]], "owned": sum(n for _, n in owned_by.get(o, [])),
                 "free": sum(free.get(s, 0) for s, _ in owned_by.get(o, [])),
                 "inclusion_pct": popular.get(o, (0.0, 0))[0] or None,
                 "does": list(dict.fromkeys(label(g) for g in does[o]))}
             for o in listed if pick.get(o) in printings}

    def page(oids: list[str]) -> dict:
        return {"total": len(oids), "cards": [o for o in oids[:limit] if o in cards]}

    return {"synced": synced, "name": title, "rule": card_earmarks.rule_words("commander", colours),
            "functions": [{"id": f, "label": name_, "on": name_ not in off}
                          for name_, f in {label(f): f for f in reversed(mine)}.items()][::-1],
            "best": page([] if only else best),
            "sections": [{"id": g, "label": label(g), "about": cat.functions[g].about, "relation": rel,
                          "because": list(dict.fromkeys(label(f) for f in links[g] if label(f) != label(g))), **page(hits)}
                         for g, rel, _, hits in sections],
            "cards": cards}
