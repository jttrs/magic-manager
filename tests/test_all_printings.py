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


def test_card_printings_reads_the_missing_ones_once_newest_first(world):
    all_printings.refresh()
    found, unread = addcards.card_printings("here")
    assert [p["scryfall_id"] for p in found] == ["far", "here", "gold"] and unread == 0
    assert [sorted(a) for a in world] == [["far", "gold"]]
    assert [p["scryfall_id"] for p in addcards.card_printings("far")[0]] == ["far", "here", "gold"]
    assert len(world) == 1


def test_card_printings_says_how_many_it_could_not_read(world, monkeypatch):
    all_printings.refresh()

    def down(_ids):
        raise scryfall.ScryfallError("offline")
    monkeypatch.setattr(scryfall, "collection", down)
    found, unread = addcards.card_printings("here")
    assert [p["scryfall_id"] for p in found] == ["here"] and unread == 2


def test_printings_route(world):
    from fastapi.testclient import TestClient

    from magic_manager.web.app import create_app
    all_printings.refresh()
    with TestClient(create_app()) as c:
        body = c.get("/api/cards/here/printings").json()
        assert [p["set_code"] for p in body["printings"]] == ["far", "tst", "wc99"] and body["unread"] == 0
        assert c.get("/api/cards/nope/printings").status_code == 404
