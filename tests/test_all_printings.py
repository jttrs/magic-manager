"""V42 (catalog): the list of every paper printing, and a card's printings for the viewer."""
from __future__ import annotations

import json

import pytest

from magic_manager import addcards, all_printings, db, layout, scryfall


@pytest.fixture
def world(tmp_db, tmp_path, monkeypatch, make_card, seed_cards):
    card = {"oracle_id": "o1", "name": "Reprinted"}
    here = make_card(id="here", released_at="2020-01-01", **card)
    far = make_card(id="far", set="far", released_at="2024-01-01", **card)
    seed_cards([here])
    bulk = tmp_path / "default-cards-1.jsonl"
    rows = [here, far, make_card(id="arena", set="far", digital=True, **card),
            make_card(id="gold", set="wc99", border_color="gold", released_at="1999-01-01", **card),
            make_card(id="other", oracle_id="o2")]
    bulk.write_text("\n".join(json.dumps(r) for r in rows))
    monkeypatch.setattr(scryfall, "bulk_file", lambda *a, **k: bulk)
    monkeypatch.setattr(scryfall, "all_sets", lambda: [])
    asked: list[list[str]] = []

    def collection(ids):
        asked.append([i["id"] for i in ids])
        return [r for r in rows if r["id"] in asked[-1]], []
    monkeypatch.setattr(scryfall, "collection", collection)
    return asked


@pytest.fixture
def bulk(tmp_path, monkeypatch):
    """Publish a new Scryfall file."""
    def publish(name, rows):
        path = tmp_path / name
        path.write_text("\n".join(json.dumps(r) for r in rows))
        monkeypatch.setattr(scryfall, "bulk_file", lambda *a, **k: path)
    return publish


def test_refresh_lists_paper_printings_without_adding_cards(world):
    assert layout.classify("all_printings") == "catalog" and db.migration_target(42) == "catalog"
    assert all_printings.refresh() == 4
    assert all_printings.refresh() == 0   # the same file is already in
    with db.connect() as conn:
        got = all_printings.of_card(conn, "here")
        assert {sid: p["stands_in"] for sid, p in got.items()} == {"here": True, "far": True, "gold": False}
        assert conn.execute("SELECT COUNT(*) FROM cards").fetchone()[0] == 1
        with pytest.raises(LookupError):
            all_printings.of_card(conn, "nope")


def test_card_printings_lists_them_newest_first_without_a_fetch_or_a_write(world):
    all_printings.refresh()
    found = addcards.card_printings("here")
    assert [p["scryfall_id"] for p in found] == ["far", "here", "gold"]
    far = found[0]
    assert (far["name"], far["set_code"], far["price_usd"], far["image_uri"]) == (
        "Reprinted", "far", 1.0, "https://example.test/x.jpg")
    assert [p["scryfall_id"] for p in addcards.card_printings("far")] == ["far", "here", "gold"]
    assert world == []
    with db.connect() as conn:
        assert [r[0] for r in conn.execute("SELECT scryfall_id FROM cards")] == ["here"]


def test_looking_at_printings_leaves_collection_and_missing_counts_alone(world, make_card, seed_cards, bulk, monkeypatch):
    from magic_manager import collection_view, missing
    monkeypatch.setattr(scryfall, "all_sets", lambda: [{"code": "fin", "name": "Final Fantasy", "set_type": "expansion"}])
    en, ja, new = (make_card(id=i, oracle_id="o9", name="Cloud", set="fin", rarity="rare", collector_number=n, lang=lang)
                   for i, n, lang in (("en", "1", "en"), ("ja", "2", "ja"), ("new", "3", "en")))
    seed_cards([en])

    def counts():
        return ([c.scryfall_id for c in collection_view.family_cards("fin").cards],
                sorted(m.scryfall_id for m in missing.missing_printings("fin")))
    assert counts() == (["en"], ["en"])
    bulk("default-cards-2.jsonl", [en, ja, new])
    all_printings.refresh()
    assert {p["scryfall_id"] for p in addcards.card_printings("en")} == {"en", "ja", "new"}
    assert counts() == (["en"], ["en"])


def test_a_reversible_printing_belongs_to_its_card(world, make_card, bulk, seed_cards):
    rev = make_card(id="rev", name="Reprinted // Reprinted", set="sld", layout="reversible_card", released_at="2025-01-01",
                    card_faces=[{"oracle_id": "o1"}, {"oracle_id": "o1"}])
    rev["oracle_id"] = None
    seed_cards([rev])
    bulk("default-cards-2.jsonl", [make_card(id="here", oracle_id="o1", name="Reprinted"), rev])
    all_printings.refresh()
    for asked in ("here", "rev"):
        assert {"here", "rev"} <= {p["scryfall_id"] for p in addcards.card_printings(asked)}


def test_a_newer_file_adds_and_updates_and_keeps_what_left_it(world, make_card, bulk):
    all_printings.refresh()
    card = {"oracle_id": "o1", "name": "Reprinted"}
    bulk("default-cards-2.jsonl", [make_card(id="far", set="far", tcgplayer_id=7, **card), make_card(id="new", set="nw", **card)])
    assert all_printings.refresh() == 2
    bulk("default-cards-3.jsonl", [make_card(id="far", set="far", prices={"usd": "9.00"}, **card)])   # its TCGplayer id left out
    assert all_printings.refresh() == 1
    with db.connect() as conn:
        assert set(all_printings.of_card(conn, "far")) == {"here", "far", "gold", "new"}
        assert conn.execute("SELECT tcgplayer_id FROM all_printings WHERE scryfall_id = 'far'").fetchone()[0] == 7
        assert all_printings.shown(conn, ["far"])["far"]["prices_usd"] == 9.0


def test_the_viewer_works_on_a_printing_the_catalog_lacks(world):
    from magic_manager import card_floor, function_search, inventory, provenance
    from magic_manager.api import cards as cards_api
    all_printings.refresh()
    inventory.inventory_add("here", "nonfoil", 2)
    assert cards_api.faces("far").faces[0].name == "Reprinted"
    assert provenance.card_holdings("far").other_printings_owned == 2
    assert card_floor.printing_floors(["far"])["far"].nonfoil.scryfall_id == "here"
    assert function_search.similar_to("far")["cards"] == []   # known, though nothing is tagged here
    for ask in (cards_api.faces, function_search.similar_to):
        with pytest.raises(LookupError):
            ask("nope")


def test_earmarking_any_printing_marks_its_card_without_adding_the_printing(world, make_card, seed_cards, bulk):
    from magic_manager import card_earmarks
    far, rev = "00000000-0000-0000-0000-00000000000a", "00000000-0000-0000-0000-00000000000b"
    reversible = make_card(id=rev, name="Reprinted // Reprinted", layout="reversible_card", collector_number="9",
                           card_faces=[{"oracle_id": "o1"}, {"oracle_id": "o1"}])
    reversible["oracle_id"] = None
    bulk("default-cards-2.jsonl", [make_card(id=far, oracle_id="o1", name="Reprinted", set="far"), reversible])
    all_printings.refresh()
    assert [(e.oracle_id, e.name) for e in map(card_earmarks.save, (far, rev))] == [("o1", "Reprinted")] * 2
    with db.connect() as conn:
        assert [r[0] for r in conn.execute("SELECT scryfall_id FROM cards")] == ["here"]
    assert world == []
    seed_cards([reversible])   # in the catalog, where its row has no card id
    assert card_earmarks.save(rev, printing=rev).scryfall_id == rev


def test_printings_route(world):
    from fastapi.testclient import TestClient

    from magic_manager.web.app import create_app
    all_printings.refresh()
    with TestClient(create_app()) as c:
        body = c.get("/api/cards/here/printings").json()
        assert [p["set_code"] for p in body["printings"]] == ["far", "tst", "wc99"]
        assert c.get("/api/cards/nope/printings").status_code == 404
