"""V39 (catalog target): cards.layout / back_image_uri, projection on upsert,
the bulk-file backfill, and the faces adapter."""
from __future__ import annotations

import gzip
import json

import pytest
from fastapi.testclient import TestClient

from magic_manager import db, scryfall, sets
from magic_manager.api import cards as cards_api
from magic_manager.web.app import create_app

FRONT = "https://img/front.jpg"
BACK = "https://img/back.jpg"


def _transform(**kw):
    c = {"layout": "transform", "image_uris": None, "name": "Delver of Secrets // Insectile Aberration",
         "card_faces": [{"name": "Delver of Secrets", "image_uris": {"normal": FRONT}},
                        {"name": "Insectile Aberration", "image_uris": {"normal": BACK}}]}
    c.update(kw)
    return c


def test_schema_and_target(tmp_db):
    with db.connect() as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(cards)")}
    assert {"layout", "back_image_uri"} <= cols
    assert db.MIGRATION_TARGETS[39] == "catalog"


def test_card_row_projection(make_card):
    dfc = db._card_row(make_card(id="a", **_transform()))
    assert dfc["layout"] == "transform" and dfc["back_image_uri"] == BACK
    split = db._card_row(make_card(
        id="b", layout="adventure", image_uris={"normal": FRONT},
        card_faces=[{"name": "A", "image_uris": {"normal": FRONT}}, {"name": "B"}]))
    assert split["layout"] == "adventure" and split["back_image_uri"] is None


def test_upsert_keeps_layout_when_later_json_lacks_it(tmp_db, make_card):
    with db.connect() as conn:
        db.upsert_card(conn, make_card(id="a", **_transform()))
        later = make_card(id="a")
        later.pop("layout", None)
        later.pop("card_faces", None)
        db.upsert_card(conn, later)
        got = tuple(conn.execute("SELECT layout, back_image_uri FROM cards").fetchone())
    assert got == ("transform", BACK)


def test_upsert_takes_a_new_back_when_the_layout_is_named(tmp_db, make_card):
    """A full Scryfall payload (it names its layout) replaces face 2's image, or
    clears it — the COALESCE rule would have kept a stale back forever."""
    new_back = "https://img/back-v2.jpg"
    with db.connect() as conn:
        db.upsert_card(conn, make_card(id="a", **_transform()))
        moved = _transform()
        moved["card_faces"][1]["image_uris"] = {"normal": new_back}
        db.upsert_card(conn, make_card(id="a", **moved))
        assert conn.execute("SELECT back_image_uri FROM cards").fetchone()[0] == new_back
        db.upsert_card(conn, make_card(id="a", layout="normal", image_uris={"normal": FRONT}))
        got = tuple(conn.execute("SELECT layout, back_image_uri FROM cards").fetchone())
    assert got == ("normal", None)


def test_backfill_layouts(tmp_db, make_card, seed_cards, monkeypatch, tmp_path):
    seed_cards([make_card(id="a"), make_card(id="b", collector_number="2")])
    with db.connect() as conn:
        conn.execute("UPDATE cards SET layout = NULL, back_image_uri = NULL")
    bulk = tmp_path / "default_cards.jsonl.gz"
    rows = [dict(_transform(), id="a"), {"id": "b", "layout": "normal"}, {"id": "zzz", "layout": "normal"}, {"id": "c"}]
    with gzip.open(bulk, "wt", encoding="utf-8") as f:
        f.write("\n".join(json.dumps(r) for r in rows))
    monkeypatch.setattr(scryfall, "bulk_file", lambda t, *, refresh=False: bulk)
    assert not sets.layouts_backfilled()
    assert sets.backfill_layouts() == 2
    with db.connect() as conn:
        got = {r[0]: tuple(r)[1:] for r in conn.execute("SELECT scryfall_id, layout, back_image_uri FROM cards")}
    assert got == {"a": ("transform", BACK), "b": ("normal", None)}
    assert sets.layouts_backfilled()
    assert sets.backfill_layouts() == 0


def test_faces(tmp_db, make_card, seed_cards):
    seed_cards([make_card(id="a", **_transform()), make_card(id="b", collector_number="2")])
    d = cards_api.faces("a")
    assert d.layout == "transform"
    assert [(f.name, f.image) for f in d.faces] == [
        ("Delver of Secrets", FRONT), ("Insectile Aberration", BACK)]
    assert len(cards_api.faces("b").faces) == 1
    with pytest.raises(LookupError):
        cards_api.faces("nope")


def test_faces_back_without_split_name(tmp_db, make_card, seed_cards):
    # a two-image card whose name has no " // " (e.g. some reversible cards): both faces carry the name
    seed_cards([make_card(id="r", **_transform(name="Zndrsplt"))])
    assert [f.name for f in cards_api.faces("r").faces] == ["Zndrsplt", "Zndrsplt"]


def test_faces_route(tmp_db, make_card, seed_cards):
    seed_cards([make_card(id="a", **_transform())])
    client = TestClient(create_app(serve_frontend=False))
    r = client.get("/api/cards/a/faces")
    assert r.status_code == 200 and len(r.json()["faces"]) == 2
    assert client.get("/api/cards/nope/faces").status_code == 404
