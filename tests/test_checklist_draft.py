"""checklist_draft — the Edit counts draft kept per user (settings row), its routes,
and how a save, undo and the split layout treat it."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from magic_manager import checklist_draft as cd
from magic_manager import db, inventory, layout, undo, userfiles
from magic_manager.count_edit import CountChange


def cell(sid="a", finish="nonfoil", qty=2, was=0, **kw):
    return {"id": sid, "finish": finish, "qty": qty, "was": was, "min": 0, "unit": 1.5,
            "name": sid.upper(), "family": "Test", **kw}


def key(sid="a", finish="nonfoil"):
    return f"{sid}|{finish}"


def test_empty_draft(tmp_db):
    assert cd.get() == {"rev": 0, "updated_at": None, "cells": {}, "at": {}, "dropped": {}}


def test_patch_sets_drops_and_bumps_rev(tmp_db):
    d = cd.patch(0, {key(): cell(), key("b"): cell("b")})
    assert d["rev"] == 1 and set(d["cells"]) == {key(), key("b")} and not d["conflict"]
    d = cd.patch(1, {key(): cell(qty=5)}, drop=[key("b")])
    assert d["rev"] == 2 and d["cells"] == {key(): cell(qty=5)}
    assert cd.get()["cells"] == {key(): cell(qty=5)}


def test_two_writers_merge_per_cell_and_last_edit_wins(tmp_db):
    cd.patch(0, {key(): cell(qty=1)})
    # Both tabs start from rev 1.
    a = cd.patch(1, {key(): cell(qty=3), key("b"): cell("b")})
    b = cd.patch(1, {key(): cell(qty=7), key("c"): cell("c")})
    assert not a["conflict"] and b["conflict"]
    assert {k: v["qty"] for k, v in b["cells"].items()} == {key(): 7, key("b"): 2, key("c"): 2}


def test_flags_are_kept_only_when_true(tmp_db):
    d = cd.patch(0, {key(): cell(moved=True, adds=False)})
    assert d["cells"][key()].get("moved") is True and "adds" not in d["cells"][key()]


@pytest.mark.parametrize("k,entry", [
    ("a|nonfoil", cell(qty=-1)),
    ("a|nonfoil", cell(finish="etched")),
    ("b|nonfoil", cell()),                     # key ≠ id|finish
    ("a|nonfoil", cell(was=1.5)),
    ("a|nonfoil", cell(qty=True)),
])
def test_bad_cells_are_refused(tmp_db, k, entry):
    with pytest.raises(ValueError):
        cd.patch(0, {k: entry})
    assert cd.get()["rev"] == 0


def test_cell_cap(tmp_db, monkeypatch):
    monkeypatch.setattr(cd, "MAX_CELLS", 2)
    cd.patch(0, {key("a"): cell("a"), key("b"): cell("b")})
    with pytest.raises(ValueError, match="at most"):
        cd.patch(1, {key("c"): cell("c")})
    assert set(cd.get()["cells"]) == {key("a"), key("b")}


def test_clear(tmp_db):
    cd.patch(0, {key(): cell()})
    d = cd.clear()
    assert d["cells"] == {} and d["rev"] == 2


def test_drop_saved_removes_what_was_saved_and_keeps_re_edits(tmp_db):
    cd.patch(0, {
        key("a"): cell("a", qty=3, was=1),               # saved as qty 3
        key("b"): cell("b", qty=4, was=1, adds=True),    # saved as add 3
        key("c"): cell("c", qty=9, was=1),               # re-edited to 9 after a save of 5
        key("d"): cell("d", qty=1, was=0),               # not in this save
    })
    cd.drop_saved([CountChange("a", "nonfoil", 3, expected=1), CountChange("b", "nonfoil", add=3),
                   CountChange("c", "nonfoil", 5, expected=1)])
    assert set(cd.get()["cells"]) == {key("c"), key("d")}


def test_drop_saved_keeps_an_add_re_edited_or_a_cell_that_isnt_an_add(tmp_db):
    cd.patch(0, {
        key("a"): cell("a", qty=6, was=1, adds=True),   # saved as add 3, then re-edited to add 5
        key("b"): cell("b", qty=4, was=1),              # a set-to cell; the save was an add of 3
    })
    cd.drop_saved([CountChange("a", "nonfoil", add=3), CountChange("b", "nonfoil", add=3)])
    assert set(cd.get()["cells"]) == {key("a"), key("b")}


def test_drop_saved_never_raises(tmp_db, monkeypatch):
    def boom(*a, **k):
        raise sqlite3.OperationalError("locked")
    monkeypatch.setattr(cd.db, "begin_user_write", boom)
    cd.drop_saved([CountChange("a", "nonfoil", 1, expected=0)])   # logged, not raised


def test_empty_patch_writes_nothing(tmp_db):
    cd.patch(0, {key(): cell()})
    d = cd.patch(0)
    assert d["rev"] == 1 and d["conflict"]
    assert cd.get()["rev"] == 1


def test_one_cell_rule_matches_the_browser():
    """tests/fixtures/checklist/draft_cells.json — readDraft (checklist.test.ts) pins the same file."""
    fx = json.loads((Path(__file__).parent / "fixtures" / "checklist" / "draft_cells.json").read_text())
    for k, c in fx["valid"].items():
        cd.normalize(k, c)
    for case in fx["invalid"]:
        with pytest.raises(ValueError):
            cd.normalize(case["key"], case["cell"])


def test_unreadable_stored_draft_reads_empty(tmp_db):
    with db.connect() as c:
        c.execute("INSERT INTO settings (key, value) VALUES (?, 'not json')", (cd.SETTING_KEY,))
    assert cd.get()["cells"] == {}
    assert cd.patch(0, {key(): cell()})["cells"] == {key(): cell()}


def test_undo_restore_keeps_the_draft(tmp_db, seed_cards, make_card):
    seed_cards([make_card(id="a")])
    inventory.inventory_add("a", "nonfoil", 1)
    undo.take("before test")
    cd.patch(0, {key(): cell()})
    inventory.inventory_add("a", "nonfoil", 1)
    undo.restore()
    assert set(cd.get()["cells"]) == {key()}


def test_draft_alone_is_not_profile_data(tmp_db):
    cd.patch(0, {key(): cell()})
    assert not userfiles.has_user_data(db.db_path())


def test_split_layout_draft_is_per_user_and_leaves_the_catalog_free(tmp_db, split_dir, monkeypatch):
    other = "bbbbbbbbbbbbbbbb"
    userfiles.create(split_dir, other)
    cd.patch(0, {key(): cell()})
    with layout.as_user(other):
        assert cd.get()["cells"] == {}

    seen = []
    real = cd._read

    def read_and_probe(conn):
        if conn.in_transaction:
            probe = sqlite3.connect(str(split_dir / "catalog.db"), timeout=0)
            try:
                probe.execute("BEGIN IMMEDIATE")
                probe.rollback()
                seen.append("free")
            except sqlite3.OperationalError:
                seen.append("locked")
            finally:
                probe.close()
        return real(conn)

    monkeypatch.setattr(cd, "_read", read_and_probe)
    cd.patch(1, {key("b"): cell("b")})
    assert seen == ["free"]


def test_routes_and_save_drops_saved_cells(tmp_db, seed_cards, make_card):
    from magic_manager.web.app import create_app
    seed_cards([make_card(id="a"), make_card(id="b", collector_number="2")])
    with TestClient(create_app(serve_frontend=False)) as client:
        assert client.get("/api/collection/checklist/draft").json()["rev"] == 0
        r = client.patch("/api/collection/checklist/draft", json={
            "base_rev": 0, "set": {key("a"): cell("a", qty=2), key("b"): cell("b", qty=1)}})
        assert r.status_code == 200 and r.json()["rev"] == 1
        # A draft write never opens an undo session.
        assert client.get("/api/undo").json() is None
        bad = client.patch("/api/collection/checklist/draft", json={"base_rev": 1, "set": {key("a"): cell("b")}})
        assert bad.status_code == 422
        r = client.post("/api/collection/checklist", json={
            "family": "Test", "changes": [{"scryfall_id": "a", "finish": "nonfoil", "qty": 2, "expected": 0}]})
        assert r.status_code == 200
        assert set(client.get("/api/collection/checklist/draft").json()["cells"]) == {key("b")}
        r = client.delete("/api/collection/checklist/draft")
        assert r.status_code == 200 and r.json()["cells"] == {}


def test_a_late_older_edit_never_overwrites_a_newer_one(tmp_db):
    # A timed-out PATCH (edit made at t=100) that the server still receives after the
    # newer one (t=200) is ignored, set or drop; a re-send of the same edit applies.
    cd.patch(0, {key(): cell(qty=6)}, at={key(): 200})
    d = cd.patch(0, {key(): cell(qty=5)}, at={key(): 100})
    assert d["cells"][key()]["qty"] == 6 and d["rev"] == 1   # nothing written
    cd.patch(1, {}, [key()], at={key(): 150})
    assert cd.get()["cells"][key()]["qty"] == 6
    assert cd.patch(1, {key(): cell(qty=6)}, at={key(): 200})["rev"] == 2   # same edit again: applies
    # A drop is remembered: an older late set can't bring the cell back, a newer one can.
    cd.patch(2, {}, [key()], at={key(): 300})
    assert cd.patch(3, {key(): cell(qty=9)}, at={key(): 250})["cells"] == {}
    assert cd.patch(3, {key(): cell(qty=9)}, at={key(): 400})["cells"][key()]["qty"] == 9
    # No time: always applies (an older client).
    assert cd.patch(4, {key(): cell(qty=1)})["cells"][key()]["qty"] == 1
    with pytest.raises(ValueError):
        cd.patch(5, {key(): cell()}, at={key(): -1})


def test_saved_and_discarded_cells_refuse_a_late_resend(tmp_db):
    cd.patch(0, {key(): cell(qty=3), key("b"): cell("b", qty=1)}, at={key(): 100, key("b"): 100})
    cd.drop_saved([CountChange(scryfall_id="a", finish="nonfoil", qty=3, expected=0)])
    assert set(cd.get()["cells"]) == {key("b")}
    assert key() not in cd.patch(0, {key(): cell(qty=3)}, at={key(): 100})["cells"]   # the saved edit, late
    assert cd.patch(0, {key(): cell(qty=4)}, at={key(): 101})["cells"][key()]["qty"] == 4   # a new one
    cd.clear()
    assert cd.patch(0, {key("b"): cell("b", qty=1)}, at={key("b"): 100})["cells"] == {}
    # Old drops are forgotten after a week of newer edits.
    week = cd.DROPPED_KEEP_MS
    cd.patch(0, {key("c"): cell("c")}, at={key("c"): 100 + week + 10})
    assert key("b") not in cd.get()["dropped"]


def test_draft_responses_carry_the_server_clock(tmp_db):
    import time

    from magic_manager.web.app import create_app
    with TestClient(create_app(serve_frontend=False)) as client:
        before = time.time_ns() // 1_000_000
        t = client.get("/api/collection/checklist/draft").json()["server_time"]
        assert before <= t <= time.time_ns() // 1_000_000
        r = client.patch("/api/collection/checklist/draft", json={"base_rev": 0, "set": {key(): cell()}})
        assert r.json()["server_time"] >= t


def test_times_after_now_count_as_now(tmp_db, monkeypatch):
    # A device clock running fast (stored before edits used the server's clock, or an
    # old page still open) can't make the cell's newer edits lose.
    monkeypatch.setattr(cd, "now_ms", lambda: 1_000)
    cd.patch(0, {key(): cell(qty=6)}, at={key(): 50_000})          # a fast device
    assert cd.get()["at"][key()] == 1_000
    assert cd.patch(1, {key(): cell(qty=7)}, at={key(): 1_000})["cells"][key()]["qty"] == 7
    # Already stored far ahead (before the clamp): clamped on the next write.
    with db.connect() as conn:
        d = cd._read(conn)
        cd._write(conn, d["rev"] + 1, d["cells"], {key(): 90_000}, {key("b"): 90_000})
        conn.commit()
    monkeypatch.setattr(cd, "now_ms", lambda: 2_000)
    assert cd.patch(3, {key(): cell(qty=8)}, at={key(): 2_000})["cells"][key()]["qty"] == 8
    assert key("b") in cd.patch(4, {key("b"): cell("b")}, at={key("b"): 2_000})["cells"]
