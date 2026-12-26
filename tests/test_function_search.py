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
