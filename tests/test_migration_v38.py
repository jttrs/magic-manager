"""V38 (catalog target): cards.tcgplayer_id / tcgplayer_etched_id + the price
history tables; projection on upsert and the bulk-file backfill."""
from __future__ import annotations

import gzip
import json

from magic_manager import db, layout, scryfall, sets


def test_schema_has_columns_and_tables(tmp_db):
    with db.connect() as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(cards)")}
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        idx = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"tcgplayer_id", "tcgplayer_etched_id"} <= cols
    assert {"card_price_history", "price_history_days", "price_series"} <= tables
    assert {"cards_tcgplayer_idx", "cards_tcgplayer_etched_idx"} <= idx
    assert db.MIGRATION_TARGETS[38] == "catalog"
    assert all(layout.classify(t) == "catalog" for t in ("card_price_history", "price_history_days", "price_series"))


def test_upsert_projects_tcgplayer_ids_and_keeps_them(tmp_db, make_card):
    with db.connect() as conn:
        db.upsert_card(conn, make_card(id="a", tcgplayer_id=111, tcgplayer_etched_id=222))
        assert tuple(conn.execute("SELECT tcgplayer_id, tcgplayer_etched_id FROM cards").fetchone()) == (111, 222)
        db.upsert_card(conn, make_card(id="a"))  # re-sync without the fields
        assert tuple(conn.execute("SELECT tcgplayer_id, tcgplayer_etched_id FROM cards").fetchone()) == (111, 222)


def test_backfill_fills_from_bulk_and_is_idempotent(tmp_db, make_card, seed_cards, monkeypatch, tmp_path):
    seed_cards([make_card(id="a"), make_card(id="b", collector_number="2"),
                make_card(id="c", collector_number="3", tcgplayer_id=9, tcgplayer_etched_id=8)])
    bulk = tmp_path / "default_cards.jsonl.gz"
    rows = [{"id": "a", "tcgplayer_id": 1, "tcgplayer_etched_id": 2}, {"id": "b"},
            {"id": "c", "tcgplayer_id": 77}, {"id": "zzz", "tcgplayer_id": 5}]
    with gzip.open(bulk, "wt", encoding="utf-8") as f:
        f.write("\n".join(json.dumps(r) for r in rows))
    monkeypatch.setattr(scryfall, "bulk_file", lambda t, *, refresh=False: bulk)
    assert sets.unfilled_tcgplayer_count() == 2
    assert not sets.tcgplayer_ids_backfilled()
    assert sets.backfill_tcgplayer_ids() == 1
    with db.connect() as conn:
        got = {r[0]: tuple(r)[1:] for r in conn.execute("SELECT scryfall_id, tcgplayer_id, tcgplayer_etched_id FROM cards")}
    assert got == {"a": (1, 2), "b": (None, None), "c": (9, 8)}  # never overwrites a stored id
    assert sets.unfilled_tcgplayer_count() == 1
    assert sets.tcgplayer_ids_backfilled()  # marker set even though "b" has no id in the bulk file
    with db.connect() as conn:
        assert db.catalog_setting(conn, "tcgplayer_ids.backfilled") == "default_cards.jsonl.gz"
    assert sets.backfill_tcgplayer_ids() == 0
