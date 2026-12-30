"""Offline tests for the multi-source deck importer (decksource.py).

Covers, with no network (scryfall.collection is monkeypatched via fake_scryfall):
  - source_of / deck_id_from_url URL classification + id extraction
  - parse_moxfield / parse_archidekt / parse_mtggoldfish shape → normalized cards
    (board mapping, finish mapping, scryfall_id vs set+cn resolution keys)
  - import_deck end-to-end: resolve → create deck → write deck_cards rows
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from magic_manager import decksource


# ---------------------------------------------------------------------------
# URL parsing
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("url,src,deck_id", [
    ("https://www.moxfield.com/decks/AbC123xyz", "moxfield", "AbC123xyz"),
    ("https://moxfield.com/decks/AbC123xyz/whatever", "moxfield", "AbC123xyz"),
    ("https://archidekt.com/decks/9876543-my-cool-deck", "archidekt", "9876543"),
    ("https://www.archidekt.com/decks/12345", "archidekt", "12345"),
    ("https://www.mtggoldfish.com/deck/6543210", "mtggoldfish", "6543210"),
    # ManaBox base64url ids — must survive intact, incl. embedded '-'/'_'.
    ("https://manabox.app/decks/nkZ_o0BVT5WjZ5kSq6XlzA", "manabox", "nkZ_o0BVT5WjZ5kSq6XlzA"),
    ("https://manabox.app/decks/AZsqTaLVf-Ghvr1Fv8_OSg", "manabox", "AZsqTaLVf-Ghvr1Fv8_OSg"),
    # Scryfall — the @user segment precedes 'decks'; the uuid (with '-') survives.
    ("https://scryfall.com/@fakeality/decks/438f7793-6d9d-49c3-bcfb-92ea42e00141",
     "scryfall", "438f7793-6d9d-49c3-bcfb-92ea42e00141"),
    ("https://mythichub.com/decks/4144944c-f224-4c27-913c-597677de4fab?utm_source=spotlight_image&utm_medium=qr",
     "mythichub", "4144944c-f224-4c27-913c-597677de4fab"),
    # A uuid whose first block is all digits is not an Archidekt "<id>-<slug>".
    ("https://mythichub.com/decks/41449440-f224-4c27-913c-597677de4fab",
     "mythichub", "41449440-f224-4c27-913c-597677de4fab"),
    ("https://archidekt.com/decks/123-a-b-c-d", "archidekt", "123"),
    ("https://www.moxgate.com/d/kOJLhCU", "moxgate", "kOJLhCU"),  # case matters
    ("https://moxgate.com/d/46a38at/?ref=x", "moxgate", "46a38at"),
    ("https://mtgmaster.app/decks/squall-seed-mercenary-ec0d6e6f", "mtgmaster", "squall-seed-mercenary-ec0d6e6f"),
    ("https://www.mtgmaster.app/decks/60-islands-1a2b3c4d/?x=1", "mtgmaster", "60-islands-1a2b3c4d"),  # not Archidekt's "<id>-<slug>"
])
def test_source_and_id(url, src, deck_id):
    assert decksource.source_of(url) == src
    assert decksource.deck_id_from_url(url) == deck_id


def test_source_of_rejects_unknown():
    with pytest.raises(ValueError):
        decksource.source_of("https://example.com/decks/1")
    with pytest.raises(ValueError):
        decksource.source_of("https://notmoxfield.com/decks/1")  # a lookalike host is not the site


# ---------------------------------------------------------------------------
# Per-source parsers → normalized cards
# ---------------------------------------------------------------------------

def test_author_extractors():
    assert decksource.author_moxfield({"createdByUser": {"userName": "alice"}}) == "alice"
    assert decksource.author_archidekt({"owner": {"username": "bob"}}) == "bob"
    assert decksource.author_moxfield({}) is None
    assert decksource.author_archidekt({}) is None


def test_parse_moxfield_boards_and_finishes():
    data = {
        "name": "Mox Test",
        "createdByUser": {"userName": "alice"},
        "boards": {
            "mainboard": {"cards": {
                "e1": {"quantity": 3, "card": {"scryfall_id": "sid-main", "set": "tst", "cn": "1", "name": "Main Card"}},
            }},
            "commanders": {"cards": {
                "e2": {"quantity": 1, "card": {"scryfall_id": "sid-cmd", "set": "tst", "cn": "2", "name": "Cmdr"}},
            }},
            "sideboard": {"cards": {
                "e3": {"quantity": 2, "isFoil": True, "card": {"scryfall_id": "sid-side", "set": "tst", "cn": "3", "name": "Side"}},
            }},
            "companions": {"cards": {
                "e4": {"quantity": 1, "card": {"scryfall_id": "sid-comp", "set": "tst", "cn": "4", "name": "Comp"}},
            }},
            "maybeboard": {"cards": {
                "e5": {"quantity": 1, "card": {"finish": "etched", "scryfall_id": "sid-maybe", "set": "tst", "cn": "5", "name": "Maybe"}},
            }},
            "tokens": {"cards": {
                "e6": {"quantity": 1, "card": {"scryfall_id": "sid-tok", "set": "ttst", "cn": "1", "name": "Token"}},
            }},
            # a board name we don't map should be skipped, not guessed
            "unknownBucket": {"cards": {
                "e7": {"quantity": 9, "card": {"scryfall_id": "sid-x", "set": "tst", "cn": "9"}},
            }},
        },
    }
    cards = decksource.parse_moxfield(data)
    by_board = {c["board"]: c for c in cards}
    assert set(by_board) == {"main", "commander", "side", "companion", "maybe", "token"}
    assert by_board["main"]["qty"] == 3
    assert by_board["main"]["scryfall_id"] == "sid-main"
    assert by_board["side"]["finish"] == "foil"          # isFoil
    assert by_board["maybe"]["finish"] == "foil"          # finish=etched
    assert by_board["main"]["finish"] == "nonfoil"
    assert all(c["scryfall_id"] != "sid-x" for c in cards)  # unknown board skipped


def test_parse_archidekt_categories_and_modifier():
    data = {
        "name": "Arch Test",
        "cards": [
            {"quantity": 1, "modifier": "Normal", "categories": ["Commander"],
             "card": {"uid": "sid-cmd", "collectorNumber": "10",
                      "edition": {"editioncode": "tst"}, "oracleCard": {"name": "General"}}},
            {"quantity": 2, "modifier": "Foil", "categories": ["Sideboard"],
             "card": {"uid": "sid-side", "collectorNumber": "11",
                      "edition": {"editioncode": "tst"}, "oracleCard": {"name": "SB Card"}}},
            {"quantity": 1, "modifier": "Normal", "categories": ["Maybeboard"],
             "card": {"uid": "sid-maybe", "collectorNumber": "12",
                      "edition": {"editioncode": "tst"}, "oracleCard": {"name": "Maybe"}}},
            {"quantity": 4, "modifier": "Normal", "categories": ["Ramp"],
             "card": {"uid": "sid-ramp", "collectorNumber": "13",
                      "edition": {"editioncode": "tst"}, "oracleCard": {"name": "Ramp Card"}}},
        ],
    }
    cards = decksource.parse_archidekt(data)
    by_board = {c["board"]: c for c in cards}
    assert by_board["commander"]["scryfall_id"] == "sid-cmd"
    assert by_board["side"]["finish"] == "foil"
    assert by_board["maybe"]["board"] == "maybe"
    # A non-reserved category → mainboard, but the category string is preserved.
    assert by_board["main"]["qty"] == 4
    assert by_board["main"]["category"] == "Ramp"


def test_archidekt_tokens_category_only_holds_tokens_that_are_tokens(tmp_db, fake_scryfall, make_card):
    """Builders file token MAKERS under "Tokens": those are deck cards."""
    def item(sid, name, cats, layout):
        oracle = {"name": name} | ({"layout": layout} if layout else {})
        return {"quantity": 1, "modifier": "Normal", "categories": cats,
                "card": {"uid": sid, "collectorNumber": sid, "edition": {"editioncode": "tst"}, "oracleCard": oracle}}

    data = {"cards": [item("1", "Doubling Season", ["Tokens"], "normal"), item("2", "Saproling", ["Tokens"], "token"),
                      item("3", "Mycoloth", ["Tokens", "Maybeboard"], "normal")]}
    assert [c["board"] for c in decksource.parse_archidekt(data)] == ["main", "token", "maybe"]

    # Without layouts (the companion's payload) the resolved card settles it.
    for i in data["cards"]:
        del i["card"]["oracleCard"]["layout"]
    cards = decksource.parse_archidekt(data)
    assert [c["board"] for c in cards] == ["main", "main", "maybe"]
    fake_scryfall(collection_found=[
        make_card(id="1", set="tst", collector_number="1", name="Doubling Season"),
        make_card(id="2", set="ttst", collector_number="2", name="Saproling", layout="token"),
        make_card(id="3", set="tst", collector_number="3", name="Mycoloth"),
    ])
    decksource.import_deck(cards, slug="toks")
    from magic_manager import decks as decks_mod
    assert {r.scryfall_id: r.board for r in decks_mod.deck_show("toks")} == {"1": "main", "2": "token", "3": "maybe"}


def test_archidekt_categories_left_out_of_the_deck_are_maybes():
    def item(name, cats):
        return {"quantity": 1, "categories": cats, "card": {"uid": name, "oracleCard": {"name": name, "layout": "normal"}}}

    data = {"categories": [{"name": "Extras", "includedInDeck": False}, {"name": "Ramp", "includedInDeck": True},
                           {"name": "Commander", "includedInDeck": True}],
            "cards": [item("a", ["Extras"]), item("b", ["Ramp", "Extras"]), item("c", ["Commander"]), item("d", [])]}
    assert [c["board"] for c in decksource.parse_archidekt(data)] == ["maybe", "main", "commander", "main"]


def test_parse_mtggoldfish_delegates_to_parse_text():
    text = "\n".join([
        "1 Sol Ring (tst) 1",
        "3 Forest (tst) 2 *F*",
        "",
        "Sideboard:",
        "1 Naturalize (tst) 3",
    ])
    cards = decksource.parse_mtggoldfish(text)
    main = [c for c in cards if c["board"] == "main"]
    side = [c for c in cards if c["board"] == "side"]
    assert {c["name"] for c in main} == {"Sol Ring", "Forest"}
    assert any(c["finish"] == "foil" and c["name"] == "Forest" for c in main)
    assert side and side[0]["name"] == "Naturalize"
    # MTGGoldfish text has no scryfall_id — resolution falls back to set+cn.
    assert all(c["scryfall_id"] is None and c["set"] == "tst" for c in cards)


# ---------------------------------------------------------------------------
# import_deck: resolve → create → write deck_cards
# ---------------------------------------------------------------------------

def test_import_deck_end_to_end(tmp_db, fake_scryfall, make_card):
    found = [
        make_card(id="sid-cmd", set="tst", collector_number="10", name="General"),
        make_card(id="sid-main", set="tst", collector_number="1", name="Main Card"),
    ]
    fake_scryfall(collection_found=found)

    cards = [
        {"qty": 1, "board": "commander", "finish": "nonfoil", "scryfall_id": "sid-cmd",
         "set": "tst", "collector_number": "10", "name": "General", "category": None},
        {"qty": 3, "board": "main", "finish": "foil", "scryfall_id": "sid-main",
         "set": "tst", "collector_number": "1", "name": "Main Card", "category": None},
    ]
    res = decksource.import_deck(cards, slug="my-deck", name="My Deck", author="alice")
    assert res["created"] is True
    assert res["added"] == 2
    assert res["updated"] == 0
    assert res["not_found"] == []

    from magic_manager import decks as decks_mod
    rows = decks_mod.deck_show("my-deck")
    got = {(r.scryfall_id, r.board, r.finish, r.count) for r in rows}
    assert got == {
        ("sid-cmd", "commander", "nonfoil", 1),
        ("sid-main", "main", "foil", 3),
    }
    # author is stamped on the deck row at creation
    assert decks_mod.deck_get("my-deck").author == "alice"


def test_import_deck_appends_and_reports_unresolved(tmp_db, fake_scryfall, make_card):
    fake_scryfall(collection_found=[make_card(id="sid-main", set="tst", collector_number="1", name="Main Card")])
    base = [{"qty": 1, "board": "main", "finish": "nonfoil", "scryfall_id": "sid-main",
             "set": "tst", "collector_number": "1", "name": "Main Card", "category": None}]
    decksource.import_deck(base, slug="d", name="D", author="alice")

    # Re-import: same card sums (updated), plus one that Scryfall can't resolve.
    fake_scryfall(collection_found=[make_card(id="sid-main", set="tst", collector_number="1", name="Main Card")])
    more = base + [{"qty": 1, "board": "main", "finish": "nonfoil", "scryfall_id": "sid-missing",
                    "set": "zzz", "collector_number": "999", "name": "Ghost", "category": None}]
    res = decksource.import_deck(more, slug="d", author="someone-else")
    assert res["created"] is False
    assert res["updated"] == 1
    assert len(res["not_found"]) == 1
    assert res["not_found"][0]["name"] == "Ghost"

    from magic_manager import decks as decks_mod
    rows = decks_mod.deck_show("d")
    assert {(r.scryfall_id, r.count) for r in rows} == {("sid-main", 2)}
    # re-import must NOT overwrite the author stamped at creation
    assert decks_mod.deck_get("d").author == "alice"


def test_import_deck_resolves_name_only(tmp_db, fake_scryfall, make_card):
    """MTGGoldfish downloads are frequently name-only (no set/cn); those must
    still resolve, via the name fallback tier."""
    fake_scryfall(collection_found=[
        make_card(id="sid-bolt", set="lea", collector_number="161", name="Lightning Bolt"),
    ])
    cards = [{"qty": 4, "board": "main", "finish": "nonfoil", "scryfall_id": None,
              "set": None, "collector_number": None, "name": "Lightning Bolt", "category": None}]
    res = decksource.import_deck(cards, slug="burn", name="Burn")
    assert res["added"] == 1 and res["not_found"] == []

    from magic_manager import decks as decks_mod
    rows = decks_mod.deck_show("burn")
    assert {(r.scryfall_id, r.count) for r in rows} == {("sid-bolt", 4)}


# ---------------------------------------------------------------------------
# ManaBox — SSR page with embedded (HTML-escaped) Astro hydration payload
# ---------------------------------------------------------------------------

# Minimal fixture mirroring the real page shape: HTML-escaped (&quot;) payload
# with "key":[0,val] tuples, one card per "internalId". A deck-metadata preamble
# (deck name/format, NO internalId) precedes the cards. Covers: commander
# (boardCategory 0), a Foil main, a Normal main, and a card with a set-prefixed
# collector number (plst "The List" style "JUD-77").
_MANABOX_HTML = (
    "<html><head><title>OUT, AM I?</title></head><body>"
    '<script>{"id":[0,"abc"],"name":[0,"OUT, AM I?"],"format":[0,"Commander"],'
    '"cards":[1,['
    '[0,{"internalId":[0,0],"collectorNumber":[0,"23"],"name":[0,"Green Goblin, Nemesis"],'
    '"quantity":[0,1],"boardCategory":[0,0],"variant":[0,"Normal"],"setId":[0,"spe"]}],'
    '[0,{"internalId":[0,1],"collectorNumber":[0,"351"],"name":[0,"Anger"],'
    '"quantity":[0,2],"boardCategory":[0,3],"variant":[0,"Foil"],"setId":[0,"mh3"]}],'
    '[0,{"internalId":[0,2],"collectorNumber":[0,"JUD-77"],"name":[0,"Lightning Greaves"],'
    '"quantity":[0,1],"boardCategory":[0,3],"variant":[0,"Normal"],"setId":[0,"plst"]}]'
    "]]}</script></body></html>"
).replace('"', "&quot;").replace("&quot;<", '"<').replace(">&quot;", '">')


def test_parse_manabox_shape():
    cards = decksource.parse_manabox(_MANABOX_HTML)
    # Keyed by name for order-independent assertions.
    by_name = {c["name"]: c for c in cards}
    assert set(by_name) == {"Green Goblin, Nemesis", "Anger", "Lightning Greaves"}

    cmd = by_name["Green Goblin, Nemesis"]
    assert cmd["board"] == "commander" and cmd["qty"] == 1
    assert cmd["set"] == "spe" and cmd["collector_number"] == "23"
    assert cmd["finish"] == "nonfoil"

    foil = by_name["Anger"]
    assert foil["board"] == "main" and foil["qty"] == 2
    assert foil["set"] == "mh3" and foil["collector_number"] == "351"
    assert foil["finish"] == "foil"  # variant "Foil" → foil

    listed = by_name["Lightning Greaves"]
    assert listed["set"] == "plst" and listed["collector_number"] == "JUD-77"
    assert listed["board"] == "main" and listed["finish"] == "nonfoil"


def test_parse_manabox_etched_is_foil():
    # Swap the (escaped) Foil variant for Etched — both must map to foil.
    html_text = _MANABOX_HTML.replace(
        "&quot;variant&quot;:[0,&quot;Foil&quot;]",
        "&quot;variant&quot;:[0,&quot;Etched&quot;]",
    )
    assert "Etched" in html_text  # guard: the swap actually landed
    cards = decksource.parse_manabox(html_text)
    anger = next(c for c in cards if c["name"] == "Anger")
    assert anger["finish"] == "foil"  # Etched also maps to foil


def test_parse_manabox_maybeboard_stays_out_of_the_deck():
    text = _MANABOX_HTML.replace("boardCategory&quot;:[0,3]", "boardCategory&quot;:[0,5]")
    assert text != _MANABOX_HTML
    assert {c["board"] for c in decksource.parse_manabox(text)} == {"commander", "maybe"}


def test_deck_name_manabox():
    assert decksource.deck_name_manabox(_MANABOX_HTML) == "OUT, AM I?"
    assert decksource.deck_name_manabox("<html><body>no title</body></html>") is None


def test_import_deck_manabox_end_to_end(tmp_db, fake_scryfall, make_card):
    """ManaBox parse → set+CN resolution → deck_cards, with foil preserved."""
    fake_scryfall(collection_found=[
        make_card(id="sid-ggn", set="spe", collector_number="23", name="Green Goblin, Nemesis"),
        make_card(id="sid-anger", set="mh3", collector_number="351", name="Anger"),
        make_card(id="sid-greaves", set="plst", collector_number="JUD-77", name="Lightning Greaves"),
    ])
    cards = decksource.parse_manabox(_MANABOX_HTML)
    res = decksource.import_deck(cards, slug="mb-deck", name=decksource.deck_name_manabox(_MANABOX_HTML))
    assert res["created"] is True and res["added"] == 3 and res["not_found"] == []

    from magic_manager import decks as decks_mod
    got = {(r.scryfall_id, r.board, r.finish, r.count) for r in decks_mod.deck_show("mb-deck")}
    assert got == {
        ("sid-ggn", "commander", "nonfoil", 1),
        ("sid-anger", "main", "foil", 2),
        ("sid-greaves", "main", "nonfoil", 1),
    }
    assert decks_mod.deck_get("mb-deck").name == "OUT, AM I?"


# ---------------------------------------------------------------------------
# Scryfall — /decks/{id}/export/json payload
# ---------------------------------------------------------------------------

def _sf_entry(*, count, found, finish=None, sid=None, set_code=None, cn=None, name=None):
    """A minimal Scryfall deck_entry; card_digest is None for placeholder rows."""
    digest = None
    if found:
        digest = {"object": "card_digest", "id": sid, "name": name,
                  "set": set_code, "collector_number": cn}
    return {"object": "deck_entry", "count": count, "found": found,
            "finish": finish, "card_digest": digest}


# Mirrors a real export: commander (+ a placeholder), a land, a FOIL nonland, and
# an "outside" (considering) row that must be dropped entirely.
_SCRYFALL_DECK = {
    "object": "deck",
    "name": "Patron of the Orochi Stax EDH",
    "format": "commander",
    "entries": {
        "commanders": [
            _sf_entry(count=1, found=True, sid="sid-patron", set_code="bok",
                      cn="138", name="Patron of the Orochi"),
            _sf_entry(count=1, found=False),  # placeholder — skipped
        ],
        "lands": [
            _sf_entry(count=1, found=True, sid="sid-cradle", set_code="usg",
                      cn="321", name="Gaea's Cradle"),
        ],
        "nonlands": [
            _sf_entry(count=1, found=True, finish="foil", sid="sid-monolith",
                      set_code="ulg", cn="126", name="Grim Monolith"),
        ],
        "outside": [
            _sf_entry(count=1, found=True, sid="sid-outside", set_code="xxx",
                      cn="1", name="Considering This"),
        ],
    },
}


def test_parse_scryfall_shape():
    cards = decksource.parse_scryfall(_SCRYFALL_DECK)
    by_name = {c["name"]: c for c in cards}
    # "outside" dropped; placeholder dropped → exactly the 3 real in-deck cards.
    assert set(by_name) == {"Patron of the Orochi", "Gaea's Cradle", "Grim Monolith"}

    cmd = by_name["Patron of the Orochi"]
    assert cmd["board"] == "commander" and cmd["scryfall_id"] == "sid-patron"
    assert cmd["set"] == "bok" and cmd["collector_number"] == "138"

    assert by_name["Gaea's Cradle"]["board"] == "main"           # lands → main
    monolith = by_name["Grim Monolith"]
    assert monolith["board"] == "main"                            # nonlands → main
    assert monolith["finish"] == "foil"                          # finish "foil" → foil


def test_deck_name_scryfall():
    assert decksource.deck_name_scryfall(_SCRYFALL_DECK) == "Patron of the Orochi Stax EDH"
    assert decksource.deck_name_scryfall({}) is None


# ---------------------------------------------------------------------------
# Re-pull dedup (V25) — refuse without force, replace with force
# ---------------------------------------------------------------------------

def _one_card(sid, name, *, set_code="tst", cn="1", qty=1, board="main"):
    return {"qty": qty, "board": board, "finish": "nonfoil", "scryfall_id": sid,
            "set": set_code, "collector_number": cn, "name": name, "category": None}


def test_import_deck_dedup_refuses_second_pull(tmp_db, fake_scryfall, make_card):
    fake_scryfall(collection_found=[make_card(id="sid-a", set="tst", collector_number="1", name="Card A")])
    cards = [_one_card("sid-a", "Card A")]
    first = decksource.import_deck(cards, slug="d1", name="D1",
                                   source="moxfield", source_deck_id="ABC")
    assert first["created"] is True and first["added"] == 1

    # Second pull of the SAME (source, id) — even under a different slug — refused.
    fake_scryfall(collection_found=[make_card(id="sid-a", set="tst", collector_number="1", name="Card A")])
    dup = decksource.import_deck(cards, slug="d1-again", name="Dup",
                                 source="moxfield", source_deck_id="ABC")
    assert dup == {"duplicate": True, "existing_slug": "d1",
                   "source": "moxfield", "source_deck_id": "ABC"}

    from magic_manager import decks as decks_mod
    # Nothing written: original unchanged (count still 1), no second deck created.
    assert {(r.scryfall_id, r.count) for r in decks_mod.deck_show("d1")} == {("sid-a", 1)}
    assert decks_mod.deck_get("d1-again") is None


def test_import_deck_force_replaces_not_sums(tmp_db, fake_scryfall, make_card):
    fake_scryfall(collection_found=[
        make_card(id="sid-a", set="tst", collector_number="1", name="Card A"),
        make_card(id="sid-b", set="tst", collector_number="2", name="Card B"),
    ])
    decksource.import_deck([_one_card("sid-a", "Card A"), _one_card("sid-b", "Card B")],
                           slug="d2", name="D2", source="archidekt", source_deck_id="99")

    # Forced re-pull with a CHANGED list: A's count up to 3, B dropped, C added.
    fake_scryfall(collection_found=[
        make_card(id="sid-a", set="tst", collector_number="1", name="Card A"),
        make_card(id="sid-c", set="tst", collector_number="3", name="Card C"),
    ])
    res = decksource.import_deck(
        [_one_card("sid-a", "Card A", qty=3), _one_card("sid-c", "Card C", set_code="tst", cn="3")],
        slug="ignored-slug", name="ignored", source="archidekt", source_deck_id="99", force=True)
    assert res.get("replaced") is True and res["slug"] == "d2"  # targets the matched deck

    from magic_manager import decks as decks_mod
    got = {(r.scryfall_id, r.count) for r in decks_mod.deck_show("d2")}
    # REPLACE, not sum: A is 3 (not 1+3=4), B is gone, C present.
    assert got == {("sid-a", 3), ("sid-c", 1)}


def test_import_deck_no_source_still_appends(tmp_db, fake_scryfall, make_card):
    """A hand-fed import with no source keys keeps the create-or-append behavior."""
    fake_scryfall(collection_found=[make_card(id="sid-a", set="tst", collector_number="1", name="Card A")])
    decksource.import_deck([_one_card("sid-a", "Card A")], slug="d3", name="D3")
    fake_scryfall(collection_found=[make_card(id="sid-a", set="tst", collector_number="1", name="Card A")])
    res = decksource.import_deck([_one_card("sid-a", "Card A")], slug="d3")  # no source → append
    assert res.get("duplicate") is None and res["updated"] == 1

    from magic_manager import decks as decks_mod
    assert {(r.scryfall_id, r.count) for r in decks_mod.deck_show("d3")} == {("sid-a", 2)}


def test_import_deck_bad_identifier_does_not_sink_batch(tmp_db, monkeypatch, make_card):
    """A deck with one malformed identifier (bad set code → Scryfall HTTP 400)
    must still import the good cards — decksource inherits the 400-bisection now
    that it lives in the shared scryfall.collection seam. Patch _run so the real
    bisection runs."""
    import json as _json
    from magic_manager import scryfall
    good = make_card(id="sid-good", set="tst", collector_number="1", name="Good")

    def fake_run(args, stdin=None, **_):
        idents = _json.loads(stdin)["identifiers"]
        if any(i.get("set") == "bogus" for i in idents):
            raise scryfall.ScryfallError("HTTP 400: bad set code")  # whole-page 400
        data = [good for i in idents if i.get("set") == "tst" or i.get("id") == "sid-good"]
        return {"data": data, "not_found": [i for i in idents
                                            if i.get("set") not in ("tst", None) and not i.get("id")]}

    monkeypatch.setattr(scryfall, "_run", fake_run)
    cards = [
        _one_card("sid-good", "Good", set_code="tst", cn="1"),
        {"qty": 1, "board": "main", "finish": "nonfoil", "scryfall_id": None,
         "set": "bogus", "collector_number": "9", "name": "Bad", "category": None},
    ]
    res = decksource.import_deck(cards, slug="bad-batch", name="BB")  # must NOT raise
    assert res["added"] == 1
    assert len(res["not_found"]) == 1 and res["not_found"][0]["name"] == "Bad"


# ---------------------------------------------------------------------------
# MythicHub — the deck data embedded in the page, read from the open Chrome tab
# ---------------------------------------------------------------------------

_MH = json.loads((Path(__file__).parent / "fixtures" / "decks" / "mythichub_deck.json").read_text(encoding="utf-8"))


def test_parse_mythichub_real_deck():
    p = decksource.payload_from_mythichub(_MH["deck"])
    assert (p["source"], p["id"], p["author"]) == ("mythichub", "b4fb2a82-9a2a-471e-a10d-2253983bcecf", "kiyootie_pie")
    assert [(c["name"], c["qty"], c["board"], c["finish"], c["set"], c["collector_number"]) for c in p["cards"]] == [
        ("Kodama of the East Tree", 1, "commander", "foil", "CMR", "239"),
        ("Ishai, Ojutai Dragonspeaker", 1, "commander", "foil", "BLC", "89"),
        ("Risen Reef", 1, "side", "nonfoil", "ECC", "132"),
        ("Giver of Runes", 1, "main", "foil", "H1R", "3"),  # etched counts as foil
        ("Forest", 2, "main", "nonfoil", "NEO", "301"),
        ("Knight of the Reliquary", 1, "main", "foil", "DDG", "1"),
    ]
    assert p["cards"][0]["scryfall_id"] == "af5105ee-09e2-4344-ab39-00f0e9034c47"


def test_parse_mythichub_refuses_an_unknown_section():
    deck = {"cards": [{"amount": 1, "finish": "nonfoil", "role": "ATTIC", "multiverseCard": {"name": "Sol Ring"}}]}
    with pytest.raises(ValueError, match="'Sol Ring' in an unknown section .ATTIC"):
        decksource.parse_mythichub(deck)


@pytest.fixture()
def mythichub_tab(monkeypatch):
    """The import script with a fake Chrome: one MythicHub tab whose page reads
    return ``answers`` in turn."""
    monkeypatch.syspath_prepend(str(Path(__file__).parent.parent / "scripts"))
    import import_deck
    from magic_manager import browser_launch, storefetch, tabs
    url = f"https://mythichub.com/decks/{_MH['deck']['id']}?utm_medium=qr"
    state = {"answers": [], "wakes": [], "tabs": [("https://mythichub.com/", "Home", 1, 1), ("https://mythichub.com/decks", "Decks", 1, 2), (url, "Deck", 1, 3)]}
    monkeypatch.setattr(browser_launch, "refused", lambda: False)
    monkeypatch.setattr(tabs, "read_tabs", lambda *_a, **_k: tabs.collect(state["tabs"], browser="chrome"))
    monkeypatch.setattr(storefetch, "wake_tab", lambda u, *, gone, reload=False: state["wakes"].append((u, reload)))
    monkeypatch.setattr(storefetch, "run_in_tab", lambda u, js, *, gone: state["answers"].pop(0))
    return import_deck, state, url


def test_fetch_mythichub_reads_the_open_tab(mythichub_tab):
    script, state, url = mythichub_tab
    state["answers"] = [_MH]
    cards, name, author = script.fetch_mythichub(_MH["deck"]["id"])
    assert (len(cards), name, author) == (6, _MH["deck"]["name"], "kiyootie_pie")
    assert state["wakes"] == [(url, False)]


def test_fetch_mythichub_reloads_a_page_holding_another_decks_data(mythichub_tab):
    script, state, url = mythichub_tab
    state["answers"] = [{"title": "Deck", "state": "absent", "deck": None}, _MH]
    assert len(script.fetch_mythichub(_MH["deck"]["id"])[0]) == 6
    assert state["wakes"] == [(url, False), (url, True)]


def test_fetch_mythichub_failures_say_what_to_do(mythichub_tab, monkeypatch):
    from magic_manager import browser_launch, scraper_health
    script, state, _ = mythichub_tab
    did = _MH["deck"]["id"]
    state["answers"] = [{"title": "Just a moment...", "state": "unloaded", "deck": None}] * 2
    with pytest.raises(RuntimeError, match="finish the check in the tab") as e:
        script.fetch_mythichub(did)
    assert scraper_health.classify_error(str(e.value)) == ("unverified", "scrape.blocked")
    state["answers"] = [{"title": "Not found", "state": "absent", "deck": None}] * 2
    with pytest.raises(RuntimeError, match="private or removed") as e:
        script.fetch_mythichub(did)
    assert scraper_health.classify_error(str(e.value))[0] == "unverified"  # never flags the importer down
    state["answers"] = [{"title": "mythichub.com", "state": "unloaded", "deck": None}] * 2  # offline / error page
    with pytest.raises(RuntimeError, match="didn't load") as e:
        script.fetch_mythichub(did)
    assert scraper_health.classify_error(str(e.value))[0] == "unverified"
    state["answers"] = [{"title": "Deck", "state": "changed", "deck": None}] * 2  # changed page → "no cards parsed" → flagged
    assert script.fetch_mythichub(did)[0] == []
    state["tabs"] = []
    with pytest.raises(RuntimeError, match="Open the MythicHub deck in Chrome"):
        script.fetch_mythichub(did)
    monkeypatch.setattr(browser_launch, "refused", lambda: True)
    with pytest.raises(RuntimeError, match="paste the list"):
        script.fetch_mythichub(did)


@pytest.mark.skipif(shutil.which("node") is None, reason="runs the page script under node")
def test_mythichub_page_script_reads_the_embedded_data(mythichub_tab):
    script, _, _ = mythichub_tab
    deck = _MH["deck"]

    def read(data):
        el = "null" if data is None else json.dumps({"textContent": data if isinstance(data, str) else json.dumps(data)})
        js = f"globalThis.document = {{title: 'T', getElementById: () => ({el})}}; console.log({script._MYTHICHUB_JS % deck['id']})"
        out = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30, check=True)
        return json.loads(out.stdout)

    def page(*decks, route="/decks/[deckId]"):
        return {"page": route, "props": {"pageProps": {"trpcState": {"json": {"queries": [{"state": {"data": d}} for d in decks]}}}}}

    assert read(page(None, {**deck, "secret": 1})) == {"title": "T", "state": "deck", "deck": deck}
    assert read(page({**deck, "id": "another"}))["state"] == "absent"
    assert read({"page": "/404", "props": {}})["state"] == "absent"
    assert read({"page": "/_error", "props": {}})["state"] == "unloaded"
    assert read(None)["state"] == "unloaded"
    assert read({"page": "/decks/[deckId]", "props": {}})["state"] == "changed"
    assert read(page({**deck, "cards": {}})) == {"title": "T", "state": "changed", "deck": None}


@pytest.mark.parametrize("error, outcome", [
    (json.JSONDecodeError("Expecting value", "<html>", 0), ("fail", "scrape.shape_changed")),
    (ValueError("MythicHub put 'X' in an unknown section (NEW)"), ("fail", "scrape.shape_changed")),
    (RuntimeError("deck is empty"), ("unverified", "scrape.empty_deck")),
])
def test_import_script_failures_keep_their_health_code(mythichub_tab, monkeypatch, capsys, error, outcome):
    from magic_manager import scraper_health
    script, _, url = mythichub_tab

    def fail(_id):
        raise error
    monkeypatch.setattr(script, "fetch_mythichub", fail)
    monkeypatch.setattr("sys.argv", ["import_deck.py", url])
    assert script.main() == 1
    assert scraper_health.classify_error(capsys.readouterr().err.strip().splitlines()[-1]) == outcome


def test_wake_tab_waits_for_the_new_page_after_a_reload(monkeypatch):
    from magic_manager import storefetch
    monkeypatch.setattr(storefetch.time, "sleep", lambda _s: None)
    page = {"old": False, "after": None}
    reads = []

    def run(script):
        if "reload t" in script:
            page["after"] = 2  # two more answers from the old page, then a half-loaded one
            return "ok"
        if "__mmOld = true" in script:
            page["old"] = True
            return '{"old": true}'
        reads.append(1)
        if page["after"]:
            page["after"] -= 1
            return json.dumps({"ready": "complete", "old": page["old"]})
        if page["after"] == 0:
            page.update(after=None, old=False)
            return "missing value"
        return '{"ready": "complete", "old": false}'

    storefetch.wake_tab("https://x.test/a", gone="gone", reload=True, runner=run)
    assert len(reads) == 4
    monkeypatch.setattr(storefetch, "WAKE_LOAD_SECONDS", 0)
    with pytest.raises(storefetch.TabUnreadable, match="finish loading"):
        storefetch.wake_tab("https://x.test/a", gone="gone", reload=True, runner=run)


def test_wake_tab_reloads_only_a_tab_that_does_not_answer(monkeypatch):
    from magic_manager import storefetch
    monkeypatch.setattr(storefetch.time, "sleep", lambda _s: None)
    calls = []

    def chrome(asleep):
        def run(script):
            if "reload t" in script:
                calls.append("reload")
                asleep.clear()
                return "ok"
            calls.append("read")
            if asleep:
                raise storefetch.TabUnreadable("no answer")
            return '{"ready": "complete"}'
        return run

    storefetch.wake_tab("https://x.test/a", gone="gone", runner=chrome([]))
    assert calls == ["read"]
    calls.clear()
    storefetch.wake_tab("https://x.test/a", gone="gone", runner=chrome([1]))
    assert calls == ["read", "reload", "read"]
    with pytest.raises(storefetch.TabGone, match="gone"):
        storefetch.wake_tab("https://x.test/a", gone="gone", reload=True, runner=lambda _s: "__GONE__")


# ---------------------------------------------------------------------------
# Moxgate — a shared deck's open JSON, the decklist as text inside
# ---------------------------------------------------------------------------

_MG = json.loads((Path(__file__).parent / "fixtures" / "decks" / "moxgate_deck.json").read_text(encoding="utf-8"))


@pytest.fixture()
def import_script(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parent.parent / "scripts"))
    import import_deck
    return import_deck


def test_parse_moxgate_real_deck():
    p = decksource.payload_from_moxgate(_MG["deck"])
    assert (p["source"], p["id"], p["name"], p["author"]) == ("moxgate", "kOJLhCU", "Kastral, the Windcrested", "Storm")
    assert [(c["name"], c["qty"], c["board"], c["finish"], c["set"], c["collector_number"]) for c in p["cards"]] == [
        ("Kastral, the Windcrested", 1, "commander", "nonfoil", "blb", "335"),
        ("Sol Ring", 1, "main", "nonfoil", "slz", "114"),
        ("Shabraz, the Skyshark", 1, "main", "nonfoil", "plst", "C20-14"),
        ("Unclaimed Territory", 1, "main", "foil", "40k", "304★"),  # the ★ is part of the number
        ("Azorius Signet", 1, "main", "nonfoil", None, None),       # (MOX) = no printing chosen
        ("Cloudchaser Kestrel", 1, "main", "nonfoil", None, None),
        ("Island", 11, "main", "nonfoil", "sld", "1400"),
        ("Flying Drone", 1, "side", "nonfoil", "msc", "621"),
        ("Beast", 1, "token", "nonfoil", "tmsc", "11"),             # tokens never land in the sideboard
    ]


def test_parse_moxgate_refuses_an_unknown_section():
    from magic_manager import scraper_health
    with pytest.raises(ValueError, match="unknown section .Attic") as e:
        decksource.parse_moxgate({"deckText": "Deck\n1 Sol Ring\n\nAttic\n1 Opt"})
    assert scraper_health.classify_error(str(e.value)) == ("fail", "scrape.shape_changed")


def test_fetch_moxgate(import_script, monkeypatch):
    asked = []
    monkeypatch.setattr(import_script, "_http_get", lambda url, *, accept: asked.append(url) or json.dumps(_MG))
    cards, name, author = import_script.fetch_moxgate("kOJLhCU")
    assert (len(cards), name, author) == (9, "Kastral, the Windcrested", "Storm")
    assert asked == ["https://www.moxgate.com/api/shared-decks/kOJLhCU"]
    with pytest.raises(ValueError, match="share link"):
        import_script.fetch_moxgate("../account")

    monkeypatch.setattr(import_script, "_http_get", lambda *a, **k: json.dumps({"deck": {"deckText": ""}}))
    with pytest.raises(import_script.EmptyDeck):
        import_script.fetch_moxgate("kOJLhCU")
    monkeypatch.setattr(import_script, "_http_get", lambda *a, **k: json.dumps({"deck": {"cards": []}}))
    assert import_script.fetch_moxgate("kOJLhCU")[0] == []  # changed shape → "no cards parsed" → flagged

    def gone(*_a, **_k):
        raise import_script.urllib.error.HTTPError("u", 410, "Gone", None, None)
    monkeypatch.setattr(import_script, "_http_get", gone)
    with pytest.raises(RuntimeError, match="stopped sharing"):
        import_script.fetch_moxgate("kOJLhCU")


# ---------------------------------------------------------------------------
# MTG Master — the deck embedded in its public page
# ---------------------------------------------------------------------------

_MM = json.loads((Path(__file__).parent / "fixtures" / "decks" / "mtgmaster_deck.json").read_text(encoding="utf-8"))
_MM_ID = "ec0d6e6f-583d-4cb0-8f77-43e045dbfddf"


def _mm_page(detail) -> str:
    return ('<html><script type="application/json" id="mtg-prerender-data" data-x="1">'
            + json.dumps({"type": "deck", "deckDetail": detail}) + "</script><script>1</script></html>")


def test_parse_mtgmaster_real_deck():
    p = decksource.payload_from_mtgmaster(_MM)
    # Nobody named this deck ("New Deck"), so it takes its commander's name.
    assert (p["source"], p["id"], p["name"], p["author"]) == ("mtgmaster", _MM_ID, "Squall, SeeD Mercenary", "Kgwapiti")
    assert [(c["name"], c["qty"], c["board"], c["finish"], c["set"], c["collector_number"]) for c in p["cards"]] == [
        ("Squall, SeeD Mercenary", 1, "commander", "foil", "fin", "402"),
        ("Grave Researcher // Reanimate", 1, "main", "nonfoil", "sos", "325"),
        ("My Precious // Allure of Power", 1, "main", "foil", "hob", "271"),
        ("Plains", 8, "main", "nonfoil", "mdd", "292"),
        ("Mox Opal", 1, "main", "foil", "sld", "1072"),
        ("Arid Mesa", 1, "main", "foil", "spg", "114"),
    ]
    assert p["cards"][0]["scryfall_id"] == "883c6111-c921-4cd6-930d-4fa335ef2871"
    assert decksource.payload_from_mtgmaster({**_MM, "deck": {**_MM["deck"], "name": "Gunblade"}})["name"] == "Gunblade"


def test_parse_mtgmaster_boards():
    """The site shows ``side`` as Maybe and ``cut`` as its Cut zone: neither is in the deck."""
    from magic_manager import scraper_health
    cards = [{"name": b, "quantity": 1, "board": b} for b in ("main", "command", "companion", "side", "cut")]
    assert [c["board"] for c in decksource.parse_mtgmaster({"cards": cards})] == ["main", "commander", "companion", "maybe", "maybe"]
    # An old commander moved to the Cut zone keeps its flag: only one on "main" leads the deck.
    flagged = [{**c, "is_commander": True} for c in cards]
    assert [c["board"] for c in decksource.parse_mtgmaster({"cards": flagged})] == ["commander", "commander", "companion", "maybe", "maybe"]
    with pytest.raises(ValueError, match="unknown section .attic") as e:
        decksource.parse_mtgmaster({"cards": [{"name": "Opt", "quantity": 1, "board": "attic", "is_commander": True}]})
    assert scraper_health.classify_error(str(e.value)) == ("fail", "scrape.shape_changed")


def test_fetch_mtgmaster(import_script, monkeypatch, capsys):
    asked = []
    monkeypatch.setattr(import_script, "_http_get", lambda url, *, accept: asked.append(url) or _mm_page(_MM))
    url = "https://mtgmaster.app/decks/squall-seed-mercenary-ec0d6e6f"
    monkeypatch.setattr(import_script.sys, "argv", ["import_deck.py", url])
    assert import_script.main() == 0
    out = json.loads(capsys.readouterr().out)
    assert asked == [url]
    assert (out["source"], out["id"], len(out["cards"])) == ("mtgmaster", _MM_ID, 6)  # the lasting id, not the address
    with pytest.raises(ValueError, match="deck link"):
        import_script.fetch_mtgmaster("../account")

    from magic_manager import scraper_health
    monkeypatch.setattr(import_script, "_http_get", lambda *a, **k: _mm_page({**_MM, "deck": {"name": "No id"}}))
    with pytest.raises(RuntimeError, match="own id") as e:  # else a renamed deck would import twice
        import_script.fetch_mtgmaster("x-1")
    assert scraper_health.classify_error(str(e.value)) == ("fail", "scrape.shape_changed")
    monkeypatch.setattr(import_script, "_http_get", lambda *a, **k: _mm_page({"deck": {}, "cards": []}))
    with pytest.raises(import_script.EmptyDeck):
        import_script.fetch_mtgmaster("x-1")
    monkeypatch.setattr(import_script, "_http_get", lambda *a, **k: "<html>redesigned</html>")
    assert import_script.fetch_mtgmaster("x-1")[0] == []  # changed page → "no cards parsed" → flagged


def test_every_deck_site_has_a_fetcher_and_a_parser(import_script):
    for site in decksource.DECK_SITES:
        assert callable(getattr(import_script, f"fetch_{site.key}"))
        assert site.key in decksource.PARSERS


def test_import_deck_fits_the_finish_to_the_printing(tmp_db, fake_scryfall, make_card):
    """A text list doesn't say a foil-only printing is foil: the deck row still does."""
    fake_scryfall(collection_found=[
        make_card(id="sid-f", set="tst", collector_number="1", name="Foil Only", finishes=["foil"]),
        make_card(id="sid-e", set="tst", collector_number="2", name="Etched Only", finishes=["etched"]),
        make_card(id="sid-b", set="tst", collector_number="3", name="Both", finishes=["nonfoil", "foil"]),
    ])
    decksource.import_deck([_one_card("sid-f", "Foil Only"), _one_card("sid-e", "Etched Only"), _one_card("sid-b", "Both")],
                           slug="fit", name="Fit")
    from magic_manager import decks as decks_mod
    assert {(r.scryfall_id, r.finish) for r in decks_mod.deck_show("fit")} == {
        ("sid-f", "foil"), ("sid-e", "foil"), ("sid-b", "nonfoil")}


def test_names_resolve_by_front_face_and_flavor_name(monkeypatch, make_card):
    """Scryfall's collection lookup knows neither ``A // B`` nor a flavor name."""
    from magic_manager import scryfall
    battle = make_card(id="b", name="Invasion of X // Surge")
    path = {**make_card(id="p", name="Homeward Path"), "flavor_name": "Pelican Town"}
    sent = []

    def collection(idents):
        sent.extend(i["name"] for i in idents)
        return [battle], [{"name": "Pelican Town"}, {"name": "Nope"}]
    monkeypatch.setattr(scryfall, "collection", collection)
    monkeypatch.setattr(scryfall, "search", lambda q, **_: iter([path]))
    _, _, by_name, warnings = scryfall.resolve_identifiers(
        [], [], [{"name": "Invasion of X // Surge"}, {"name": "Pelican Town"}, {"name": "Nope"}])
    assert sent == ["Invasion of X", "Pelican Town", "Nope"]
    assert (by_name["invasion of x // surge"]["id"], by_name["pelican town"]["id"]) == ("b", "p")
    assert "nope" not in by_name and len(warnings) == 1  # a near hit is never taken


def test_import_deck_retired_scryfall_id_falls_back(tmp_db, monkeypatch, make_card):
    """A source can hold an id Scryfall dropped: set + number, then the name, still find the card."""
    from magic_manager import decks as decks_mod, scryfall
    known = [make_card(id="new-a", set="tst", collector_number="1", name="Card A"),
             make_card(id="new-b", set="oth", collector_number="7", name="Card B")]

    def collection(idents):
        def hit(i, c):
            return (i.get("id") == c["id"] or i.get("name") == c["name"]
                    or (i.get("set"), i.get("collector_number")) == (c["set"], c["collector_number"]))
        return ([c for c in known if any(hit(i, c) for i in idents)],
                [i for i in idents if not any(hit(i, c) for c in known)])
    monkeypatch.setattr(scryfall, "collection", collection)
    monkeypatch.setattr(scryfall, "search", lambda *_a, **_k: iter([]))
    res = decksource.import_deck([
        _one_card("gone-1", "Card A", set_code="tst", cn="1"),
        _one_card("gone-2", "Card B", set_code="tst", cn="99"),
        _one_card("gone-3", "Card C", set_code="tst", cn="98"),
    ], slug="ret", name="Ret")
    assert {r.scryfall_id for r in decks_mod.deck_show("ret")} == {"new-a", "new-b"}
    assert [n["name"] for n in res["not_found"]] == ["Card C"]  # still reported, never guessed
    assert any("Card B" in w and "OTH 7" in w for w in res["warnings"])


def _scryfall_with(monkeypatch, known):
    """A stub Scryfall holding exactly ``known``, asked by id, set + number or name."""
    from magic_manager import scryfall

    def hit(i, c):
        if "id" in i:
            return i["id"] == c["id"]
        if "set" in i:
            return (i["set"], i["collector_number"]) == (c["set"], c["collector_number"])
        return i["name"] == c["name"] and c.get("layout") != "token"  # a name lookup returns the card
    monkeypatch.setattr(scryfall, "collection", lambda idents: (
        [c for c in known if any(hit(i, c) for i in idents)],
        [i for i in idents if not any(hit(i, c) for c in known)]))
    monkeypatch.setattr(scryfall, "search", lambda *_a, **_k: iter([]))


def _boards(slug):
    from magic_manager import decks as decks_mod
    return {(r.board, r.scryfall_id) for r in decks_mod.deck_show(slug)}


@pytest.mark.parametrize("listed", [
    {"sid": None, "set_code": None, "cn": None},   # Moxgate: no printing chosen
    {"sid": "gone", "set_code": "blb", "cn": "99"},  # retired id, wrong number
])
def test_a_card_never_comes_in_as_its_same_named_token(tmp_db, monkeypatch, make_card, listed):
    _scryfall_with(monkeypatch, [
        make_card(id="tok", set="tblb", collector_number="4", name="Swordmaster", layout="token"),
        make_card(id="real", set="blb", collector_number="14", name="Swordmaster")])
    decksource.import_deck([
        _one_card(listed["sid"], "Swordmaster", set_code=listed["set_code"], cn=listed["cn"]),
        _one_card(None, "Swordmaster", set_code="tblb", cn="4", board="token"),
    ], slug="tok", name="Tok")
    assert _boards("tok") == {("main", "real"), ("token", "tok")}


def test_retired_id_keeps_its_printing_beside_a_same_named_card(tmp_db, monkeypatch, make_card):
    _scryfall_with(monkeypatch, [make_card(id="a", set="aaa", collector_number="5", name="Island"),
                                 make_card(id="b", set="bbb", collector_number="9", name="Island")])
    res = decksource.import_deck([_one_card("gone", "Island", set_code="aaa", cn="5"),
                                  _one_card("b", "Island", set_code="bbb", cn="9")], slug="isl", name="Isl")
    assert _boards("isl") == {("main", "a"), ("main", "b")}
    assert res["swapped"] == 0 and not any("came in as" in w for w in res["warnings"])


def test_retry_goes_by_name_when_the_number_is_wrong(tmp_db, monkeypatch, make_card):
    """A wrong number without an id, and a retired id whose number is another card's now."""
    _scryfall_with(monkeypatch, [make_card(id="right", set="ccc", collector_number="2", name="Right Card"),
                                 make_card(id="wrong", set="ccc", collector_number="1", name="Wrong Card"),
                                 make_card(id="other", set="ddd", collector_number="3", name="Other Card")])
    res = decksource.import_deck([_one_card("gone", "Right Card", set_code="ccc", cn="1"),
                                  _one_card(None, "Other Card", set_code="ddd", cn="404")], slug="num", name="Num")
    assert _boards("num") == {("main", "right"), ("main", "other")}
    assert res["swapped"] == 2 and res["not_found"] == []


def test_web_import_says_when_a_printing_was_swapped(tmp_db, monkeypatch, make_card):
    from magic_manager.api import decks as api_decks
    _scryfall_with(monkeypatch, [make_card(id="new", set="oth", collector_number="7", name="Card B")])
    out = api_decks.import_deck(api_decks.ImportIn.model_validate({"deck": {
        "source": "archidekt", "id": "1", "name": "Swap", "author": None,
        "cards": [_one_card("gone", "Card B", set_code="tst", cn="99")]}}))
    assert out.summary == "Decklist saved · 1 card came in as another printing"
