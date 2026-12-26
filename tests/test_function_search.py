"""Cards by catalog function: the picker's catalog, any/all matching, and the deck search."""
from __future__ import annotations

import itertools

import pytest
from fastapi.testclient import TestClient

from magic_manager import card_function_store, db, deck_edit, decks, function_search, inventory
from magic_manager.api import jobs
from magic_manager.web.app import create_app

WIPE, OUTLET = "removal.wipe", "sacrifice.outlet"
LEGAL = {"commander": "legal"}


def _tag(*rows):
    with db.connect() as conn:
        conn.executemany("INSERT INTO card_function_tags (function_id, oracle_id, direct) VALUES (?, ?, 1)", rows)


@pytest.fixture
def cards(tmp_db, seed_cards, make_card):
    """A white commander's deck and seven cards; two are also sacrifice outlets."""
    numbers = itertools.count(1)

    def card(key, ci=("W",), legal=None):
        return make_card(id=key, oracle_id=f"o-{key}", name=key.title(), collector_number=str(next(numbers)),
                         color_identity=list(ci), legalities=legal or LEGAL)
    seed_cards([card("boss"), card("unused"), card("pledged"), card("popular"), card("alpha"),
                card("red", ("R",)), card("banned", legal={"commander": "banned"})])
    _tag(*[(WIPE, f"o-{k}") for k in ("unused", "pledged", "popular", "alpha", "red", "banned", "nowhere")],
         (OUTLET, "o-unused"), (OUTLET, "o-boss"))
    inventory.inventory_add("unused", "nonfoil", 2)
    inventory.inventory_add("pledged", "nonfoil", 1)
    decks.deck_create("other", "Other")
    decks.deck_add_card("other", "pledged", "main", "nonfoil", 1)
    decks.deck_assign_batch("other", [("pledged", "nonfoil", 1)])
    decks.deck_create("mine", "Mine", format="commander")
    return [deck_edit.DraftCard("boss", "commander", "either", 1)]


def _names(res):
    return [c["printing"]["name"] for c in res["cards"]]


def _edhrec(*rows):
    with db.connect() as conn:
        conn.executemany(
            """INSERT INTO edhrec_commander_cards (commander_oracle_id, commander_slug, commander_name, card_oracle_id,
               card_slug, card_name, list_tag, num_decks, potential_decks, inclusion_pct, fetched_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 100, ?, 'now')""",
            [(c, c, c, o, o, o, tag, n, pct) for c, o, tag, n, pct in rows])


def test_catalog_counts_all_of_magic_and_your_cards(cards):
    cat = function_search.catalog()
    fns = {f["id"]: f for fam in cat["families"] for f in fam["functions"]}
    assert cat["synced"] and set(fns) == {WIPE, OUTLET}                      # only functions some card has
    assert (fns[WIPE]["cards"], fns[WIPE]["owned"]) == (7, 2)
    assert (fns[OUTLET]["cards"], fns[OUTLET]["owned"]) == (2, 1)


def test_catalog_before_the_first_sync(tmp_db):
    assert function_search.catalog() == {"synced": False, "families": []}


def test_cards_with_any_all_and_unknown_ids(cards):
    assert len(function_search.cards_with([WIPE, OUTLET])[1]) == 8
    assert function_search.cards_with([WIPE, OUTLET, OUTLET], "all") == ([WIPE, OUTLET], {"o-unused"})
    assert function_search.cards_with(["gone.fn", OUTLET], "all")[0] == [OUTLET]
    assert function_search.cards_with(["gone.fn"]) == ([], set())


def test_deck_search_keeps_the_deck_rules_and_lists_unused_first(cards):
    _edhrec(("o-boss", "o-popular", "t", 60, 60.0), ("o-else", "o-alpha", "t", 10, 10.0), ("o-else", "o-popular", "t", 1, 1.0))
    res = function_search.for_deck("mine", cards, [WIPE])
    # red is off-colour, banned is banned, nowhere has no local printing
    assert _names(res) == ["Unused", "Pledged", "Popular", "Alpha"]
    assert [(c["owned"], c["free"]) for c in res["cards"]] == [(2, 2), (1, 0), (0, 0), (0, 0)]
    assert [c["inclusion_pct"] for c in res["cards"]] == [None, None, 60.0, None]   # only THIS commander's share
    assert res["rule"] == "Legal in Commander · within white" and res["total"] == 4


def test_popularity_counts_each_commander_page_once(cards):
    """A card EDHREC lists under two headings of one page isn't twice as popular."""
    _edhrec(("o-else", "o-popular", "top", 100, 1.0), ("o-else", "o-popular", "creatures", 100, 1.0),
            ("o-else", "o-alpha", "top", 150, 1.0))
    assert _names(function_search.for_deck("mine", cards, [WIPE]))[-2:] == ["Alpha", "Popular"]


def test_deck_search_narrows_by_name_unused_and_limit(cards):
    assert _names(function_search.for_deck("mine", cards, [WIPE], q=" ALPH ")) == ["Alpha"]
    assert _names(function_search.for_deck("mine", cards, [WIPE], unused_only=True)) == ["Unused"]
    res = function_search.for_deck("mine", cards, [WIPE], limit=1)
    assert _names(res) == ["Unused"] and res["total"] == 4
    assert function_search.for_deck("mine", cards, ["gone.fn"])["total"] == 0


def test_routes(cards):
    c = TestClient(create_app())
    assert c.get("/api/card-functions").json()["synced"] is True
    got = c.get("/api/card-functions/cards", params={"ids": f"{WIPE},{OUTLET}", "match": "all"}).json()
    assert got == {"functions": [WIPE, OUTLET], "oracle_ids": ["o-unused"]}
    body = {"cards": [{"scryfall_id": "boss", "board": "commander", "finish": "either", "count": 1}], "functions": [WIPE]}
    assert c.post("/api/decks/mine/by-function", json=body).json()["total"] == 4
    assert c.post("/api/decks/none/by-function", json=body).status_code == 404
    assert c.post("/api/decks/mine/by-function", json={**body, "functions": []}).status_code == 422


def test_sync_job(monkeypatch):
    seen = []
    monkeypatch.setattr(card_function_store, "sync", lambda *, refresh, progress: (
        seen.append(refresh), progress("Tagging"), card_function_store.SyncResult("f", 1200, 5000))[-1])
    spec, events = jobs.get("functions.sync"), []
    res = spec.run(spec.input_model(), events.append)
    assert spec.scope == "catalog" and seen == [False] and [e.message for e in events] == ["Tagging"]
    assert res.summary == "1,200 cards · 5,000 functions stored"


# ---------- similar cards ----------

def _similar(sid, **kw):
    res = function_search.similar_to(sid, **kw)
    return [c["printing"]["name"] for c in res["cards"]], res


def test_similar_ties_go_by_type_colour_mana_value_then_popularity(tmp_db, seed_cards, make_card):
    n = itertools.count(1)

    def card(key, type_line="Sorcery", ci=("W",), cmc=4.0, **kw):
        return make_card(id=key, oracle_id=f"o-{key}", name=key.title(), collector_number=str(next(n)),
                         type_line=type_line, color_identity=list(ci), cmc=cmc, **kw)
    seed_cards([card("wrath"), card("aaa"), card("zzz"), card("costly", cmc=7.0), card("black", ci=("B",)),
                card("creature", "Creature — Giant"), card("more"), card("other"), card("tok", layout="token")])
    keys = ("wrath", "aaa", "zzz", "costly", "black", "creature", "more", "tok", "nowhere")
    _tag(*[(WIPE, f"o-{k}") for k in keys], (OUTLET, "o-more"), (OUTLET, "o-other"))
    _edhrec(("o-else", "o-zzz", "t", 50, 1.0))
    names, res = _similar("wrath")
    assert names == ["Zzz", "Aaa", "Costly", "Black", "Creature", "More"]      # exact matches first; no token, no unprinted card
    assert [c["same"] for c in res["cards"]] == [True] * 5 + [False]
    assert res["functions"] == ["Board wipe"]
    assert res["more"] is False
    assert _similar("wrath", limit=2)[0] == ["Zzz", "Aaa"] and _similar("wrath", limit=2)[1]["more"] is True


def test_similar_owned_only_and_cards_without_functions(cards):
    names, res = _similar("alpha", owned_only=True)
    assert names == ["Pledged", "Unused"] and [(c["owned"], c["free"]) for c in res["cards"]] == [(1, 0), (2, 2)]
    with db.connect() as conn:
        conn.execute("DELETE FROM card_function_tags WHERE oracle_id = 'o-alpha'")
    assert _similar("alpha")[1] == {"synced": True, "functions": [], "more": False, "cards": []}
    with db.connect() as conn:
        conn.execute("DELETE FROM card_function_tags")
    assert _similar("alpha")[1]["synced"] is False
    with pytest.raises(LookupError):
        function_search.similar_to("no-such-printing")


def test_similar_scores_match_the_catalog_engine(tmp_db):
    """The stored-tag scoring is card_functions.similar's, on real cards."""
    from pathlib import Path

    from magic_manager import card_functions as cf
    t = cf.load_tagged(Path(__file__).parent / "fixtures" / "card_functions" / "corpus_sample.jsonl")
    with db.connect() as conn:
        conn.executemany("INSERT INTO card_function_tags (function_id, oracle_id, direct) VALUES (?, ?, ?)",
                         [(f, o, int(not e.via)) for o, found in t.tags.items() for f, e in found.items()])
        for oid in sorted(t.tags)[::60]:
            want = {s.card.oracle_id: s.score for s in cf.similar(t.by_oid[oid], t.tags, t.by_oid, t.catalog)}
            assert function_search._similar_scores(conn, oid) == pytest.approx(want, abs=0.0011), t.by_oid[oid].name


def test_similar_route(cards):
    c = TestClient(create_app())
    got = c.get("/api/cards/alpha/similar", params={"owned": True, "limit": 1}).json()
    assert [x["printing"]["name"] for x in got["cards"]] == ["Pledged"] and got["more"] is True
    assert c.get("/api/cards/none/similar").status_code == 404
    assert c.get("/api/cards/alpha/similar", params={"limit": 61}).status_code == 422


def test_similar_reversible_printing_goes_by_its_front(cards, seed_cards, make_card):
    """A reversible printing has no oracle id of its own (Scryfall puts it on the faces)."""
    seed_cards([make_card(id="rev", oracle_id=None, name="Alpha // Alpha", collector_number="90"),
                make_card(id="odd", oracle_id=None, name="Unknown // Unknown", collector_number="91")])
    names, res = _similar("rev")
    assert res["functions"] == ["Board wipe"] and "Pledged" in names and "Alpha" not in names
    assert _similar("odd")[1]["functions"] == []


def test_similar_same_ignores_how_a_function_is_earned(cards):
    """Two cards with the same functions do the same, even if one only inherits a parent."""
    with db.connect() as conn:
        conn.execute("INSERT INTO card_function_tags VALUES (?, 'o-alpha', 0)", (OUTLET,))
    res = _similar("alpha")[1]
    assert {c["printing"]["name"]: c["same"] for c in res["cards"]}["Unused"] is True


def test_similar_names_a_function_once(cards):
    """Two families can label a function alike (extra land drops: lands and ramp)."""
    labels = {}
    for f in function_search._catalog().functions.values():
        labels.setdefault(f.label, []).append(f.id)
    twin = next(ids for ids in labels.values() if len({i.split(".")[0] for i in ids}) > 1)
    with db.connect() as conn:
        conn.execute("DELETE FROM card_function_tags WHERE oracle_id = 'o-alpha'")
    _tag(*[(i, "o-alpha") for i in twin])
    got = _similar("alpha")[1]["functions"]
    assert got and len(got) == len(set(got))


# ---------- cards for a commander ----------

EDICT, DIES, TREASURE = "sacrifice.forces", "dies.trigger.yours", "tokens.create.creature"


@pytest.fixture
def leader(tmp_db, seed_cards, make_card):
    """A white commander that makes creature tokens and flies, and cards around it."""
    n = itertools.count(1)

    def card(key, ci=("W",), legal=None, **kw):
        return make_card(id=key, oracle_id=f"o-{key}", name=kw.pop("name", key.title()), collector_number=str(next(n)),
                         color_identity=list(ci), legalities=legal or LEGAL, **kw)
    seed_cards([card("boss"), card("maker"), card("both"), card("outlet"), card("bird"), card("dies"),
                card("red", ("R",)), card("banned", legal={"commander": "banned"}), card("plain")])
    _tag((TREASURE, "o-boss"), ("evasion.self.flying", "o-boss"), (TREASURE, "o-maker"), (TREASURE, "o-both"),
         (OUTLET, "o-both"), ("sacrifice.outlet.activated", "o-both"), (OUTLET, "o-outlet"), (DIES, "o-dies"),
         ("evasion.self.flying", "o-bird"), (TREASURE, "o-red"), (TREASURE, "o-banned"), (TREASURE, "o-nowhere"))
    inventory.inventory_add("maker", "nonfoil", 1)
    inventory.inventory_add("both", "nonfoil", 1)
    decks.deck_create("other", "Other")
    decks.deck_add_card("other", "both", "main", "nonfoil", 1)
    decks.deck_assign_batch("other", [("both", "nonfoil", 1)])


def _sections(res):
    return {s["id"]: [res["cards"][o]["printing"]["name"] for o in s["cards"]] for s in res["sections"] if s["cards"]}


def test_commander_sections_follow_its_functions_and_the_deck_rules(leader):
    res = function_search.for_commander("boss")
    assert res["name"] == "Boss" and res["rule"] == "Legal in Commander · within white"
    got = _sections(res)
    assert got[TREASURE] == ["Both", "Maker"] and got["evasion.self.flying"] == ["Bird"]     # no red, banned or unprinted card, nor itself
    assert got[DIES] == ["Dies"] and got[OUTLET] == ["Both", "Outlet"]
    assert "sacrifice.outlet.activated" not in got                                           # its group covers it
    rel = {s["id"]: (s["relation"], s["because"]) for s in res["sections"]}
    assert rel[TREASURE] == ("same", []) and rel[DIES][0] == "payoff" and rel[OUTLET][0] == "enabler"
    assert rel[OUTLET][1] == [function_search._catalog().functions[TREASURE].label]
    assert [s["relation"] for s in res["sections"]] == ["same", "same", "payoff", "enabler"]
    assert [res["cards"][o]["printing"]["name"] for o in res["best"]["cards"]] == ["Both"]
    assert (res["cards"]["o-both"]["owned"], res["cards"]["o-both"]["free"]) == (1, 0)


def test_commander_filters(leader):
    find = function_search.for_commander
    assert set(_sections(find("Boss", skip=[TREASURE]))) == {"evasion.self.flying"}
    assert [f["on"] for f in find("Boss", skip=[TREASURE])["functions"]].count(False) == 1
    only = find("Boss", only=[OUTLET])
    assert set(_sections(only)) == {OUTLET} and only["best"] == {"total": 0, "cards": []}
    assert _sections(find("Boss", own="owned"))[TREASURE] == ["Both", "Maker"]
    assert _sections(find("Boss", own="unused")) == {TREASURE: ["Maker"]}
    assert _sections(find("Boss", q="mak")) == {TREASURE: ["Maker"]}
    emptied = {s["id"]: s["total"] for s in find("Boss", q="mak")["sections"]}
    assert emptied[OUTLET] == 0                                      # still on offer, so a pick can be named and undone
    assert _sections(find("Boss", only=["land.landfall.yours"])) == _sections(find("Boss"))      # not this commander's
    one = next(s for s in find("Boss", limit=1)["sections"] if s["id"] == TREASURE)
    assert one["total"] == 2 and len(one["cards"]) == 1
    _edhrec(("o-boss", "o-maker", "t", 50, 40.0))
    res = find("Boss")
    assert _sections(res)[TREASURE] == ["Maker", "Both"] and res["cards"]["o-maker"]["inclusion_pct"] == 40.0


def test_commander_partners_unknown_cards_and_cards_without_functions(leader):
    assert {f["id"] for f in function_search.for_commander("Boss // Dies")["functions"]} == {TREASURE, DIES, "evasion.self.flying"}
    plain = function_search.for_commander("Plain")
    assert plain["synced"] and not plain["functions"] and not plain["sections"] and not plain["cards"]
    with pytest.raises(LookupError):
        function_search.for_commander("Nobody")


def test_commander_counts_same_named_functions_once(leader):
    """Extra land drops exist in two families (land.play.extra, ramp.land.extra)."""
    with db.connect() as conn:
        conn.execute("DELETE FROM card_function_tags WHERE oracle_id IN ('o-boss', 'o-maker', 'o-bird')")
    _tag(("land.play.extra", "o-boss"), ("ramp.land.extra", "o-boss"), ("land.play.extra", "o-maker"),
         ("ramp.land.extra", "o-maker"), ("ramp.land.extra", "o-bird"))
    res = function_search.for_commander("Boss")
    labels = [s["label"] for s in res["sections"]]
    assert len(res["functions"]) == 1 and len(labels) == len(set(labels))
    assert next(iter(_sections(res).values())) == ["Bird", "Maker"] and res["best"]["total"] == 0


def test_commander_route(leader):
    c = TestClient(create_app())
    got = c.get("/api/card-functions/commander", params={"name": "Boss", "only": OUTLET, "own": "owned"}).json()
    assert [s["id"] for s in got["sections"]] == [OUTLET] and set(got["cards"]) == {"o-both"}
    assert c.get("/api/card-functions/commander", params={"name": "Nobody"}).status_code == 404
    assert c.get("/api/card-functions/commander", params={"name": "Boss", "limit": 301}).status_code == 422


def test_commander_name_is_never_read_as_a_token_or_art_card(tmp_db, seed_cards, make_card):
    """Embalm tokens and art cards share their card's name."""
    from magic_manager import explore
    seed_cards([make_card(id="tok", oracle_id="o-tok", name="Temmet", collector_number="1", layout="token", released_at="2000-01-01"),
                make_card(id="art", oracle_id="o-art", name="Temmet // Temmet", collector_number="2", layout="art_series",
                          type_line="Card // Card", released_at="2000-01-01"),
                make_card(id="real", oracle_id="o-real", name="Temmet", collector_number="3", color_identity=["W"],
                          legalities=LEGAL, released_at="2020-01-01")])
    _tag((TREASURE, "o-real"))
    assert [f["id"] for f in function_search.for_commander("  temmet ")["functions"]] == [TREASURE]
    assert explore.local_row("Temmet")["oracle_id"] == "o-real"
