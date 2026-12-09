"""sets.apply_counts — the web checklist write (modify-mode semantics, one
ledger event) and its POST /api/collection/checklist adapter."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import sqlite3

from magic_manager import count_edit, db, ingest, inventory, sets
from magic_manager.sets import CountChange


@pytest.fixture
def two(seed_cards, make_card):
    seed_cards([make_card(id="a", name="Alpha", collector_number="1"),
                make_card(id="b", name="Beta", collector_number="2"),
                make_card(id="c", name="Gamma", collector_number="3")])
    inventory.inventory_add("a", "nonfoil", 3)
    inventory.inventory_add("c", "foil", 1)


def _qty(sid, fin):
    with db.connect() as c:
        r = c.execute("SELECT quantity FROM inventory WHERE scryfall_id=? AND finish=?", (sid, fin)).fetchone()
        return r["quantity"] if r else 0


def _events(method="checklist"):
    with db.connect() as c:
        return c.execute("SELECT * FROM ingest_events WHERE method=?", (method,)).fetchall()


def test_sets_each_row_and_never_touches_untouched(two):
    res = sets.apply_counts([
        CountChange("a", "nonfoil", 5, expected=3),   # +2
        CountChange("b", "foil", 2, expected=0),      # new
        CountChange("a", "foil", 0, expected=0),      # no-op
    ], label="web:checklist · Test")
    assert (res["added"], res["updated"], res["zeroed"]) == (1, 1, 0)
    assert (res["copies_added"], res["copies_removed"]) == (4, 0)
    assert _qty("a", "nonfoil") == 5 and _qty("b", "foil") == 2
    assert _qty("c", "foil") == 1     # untouched row survives
    ev = _events()
    assert len(ev) == 1 and ev[0]["label"] == "web:checklist · Test" and ev[0]["ingest_id"] == res["ingest_id"]
    with db.connect() as c:
        assert ingest.reconcile_inventory_ledger(c) == []


def test_zero_removes_and_records_negative_delta(two):
    res = sets.apply_counts([CountChange("a", "nonfoil", 0)], label="x")
    assert res["zeroed"] == 1 and res["copies_removed"] == 3
    assert _qty("a", "nonfoil") == 0
    with db.connect() as c:
        d = c.execute("SELECT delta FROM inventory_events WHERE ingest_id=?", (res["ingest_id"],)).fetchone()
    assert d["delta"] == -3


def _ledger():
    with db.connect() as c:
        return (c.execute("SELECT COUNT(*) FROM inventory_events").fetchone()[0],
                c.execute("SELECT COUNT(*) FROM ingest_events").fetchone()[0],
                c.execute("SELECT scryfall_id, finish, quantity FROM inventory ORDER BY 1, 2").fetchall())


def test_plan_writes_nothing_and_matches_the_save(two):
    changes = [CountChange("a", "nonfoil", 1, expected=3), CountChange("b", "foil", add=2),
               CountChange("c", "foil", 1, expected=1)]   # no-op
    before = [tuple(r) for r in _ledger()[2]], _ledger()[:2]
    plan = sets.plan_counts(changes)
    assert ([tuple(r) for r in _ledger()[2]], _ledger()[:2]) == before
    assert plan["ok"] and plan["mode"] == "replace"
    assert [(r["scryfall_id"], r["kind"], r["old"], r["new"]) for r in plan["rows"]] == [
        ("a", "set", 3, 1), ("b", "add", 0, 2)]
    assert (plan["copies_added"], plan["copies_removed"]) == (2, 2)
    res = sets.apply_counts(changes, label="web:checklist · Test")
    assert [(r["scryfall_id"], r["old_qty"], r["new_qty"]) for r in res["rows"]] == [
        (r["scryfall_id"], r["old"], r["new"]) for r in plan["rows"]]


def test_plan_values_the_change_at_each_finish_price(seed_cards, make_card):
    seed_cards([make_card(id="p", name="Priced", collector_number="7",
                          prices={"usd": "1.50", "usd_foil": "4.00"}),
                make_card(id="n", name="Nonfoil only", collector_number="8",
                          prices={"usd": "2.00", "usd_foil": None}),
                make_card(id="u", name="Unpriced", collector_number="9",
                          prices={"usd": None, "usd_foil": None})])
    inventory.inventory_add("p", "nonfoil", 2)
    plan = sets.plan_counts([CountChange("p", "nonfoil", 0, expected=2),   # -2 x 1.50
                             CountChange("p", "foil", add=1),              # +1 x 4.00
                             CountChange("n", "foil", add=2),              # foil falls back: +2 x 2.00
                             CountChange("u", "nonfoil", add=3)])          # unpriced
    units = {(r["scryfall_id"], r["finish"]): r["unit_usd"] for r in plan["rows"]}
    assert units == {("p", "nonfoil"): 1.5, ("p", "foil"): 4.0, ("n", "foil"): 2.0, ("u", "nonfoil"): None}
    assert plan["value_change"] == 5.0
    assert plan["unpriced"] == 3


def test_add_row_resolves_against_the_live_count_and_is_never_stale(two):
    plan = sets.plan_counts([CountChange("a", "nonfoil", add=2)])
    inventory.inventory_add("a", "nonfoil", 1)          # someone else wrote since the review
    res = sets.apply_counts([CountChange("a", "nonfoil", add=2)], label="web:checklist · Test")
    assert plan["rows"][0]["new"] == 5 and _qty("a", "nonfoil") == 6
    assert res["rows"] == [{"scryfall_id": "a", "finish": "nonfoil", "old_qty": 4, "new_qty": 6}]


def test_all_adds_is_additive_and_revertible_mixed_is_not(two):
    res = sets.apply_counts([CountChange("a", "nonfoil", add=1), CountChange("b", "foil", 2, expected=0)],
                            label="web:checklist · Test")
    ev = _events()[-1]
    assert ev["mode"] == "additive"
    assert ingest.not_revertible_reason("checklist", ev["mode"], ev["label"], ev["status"]) is None
    sets.apply_counts([CountChange("a", "nonfoil", add=1), CountChange("c", "foil", 0, expected=1)],
                      label="web:checklist · Test")
    ev = _events()[-1]
    assert ev["mode"] == "replace"
    assert ingest.not_revertible_reason("checklist", ev["mode"], ev["label"], ev["status"]) is not None
    assert res["ingest_id"] is not None


def test_plan_lists_every_problem_instead_of_raising(two):
    with db.connect() as c:
        c.execute("INSERT INTO decks (slug, name, created_at, updated_at) VALUES ('d', 'Deck', '2025-01-01', '2025-01-01')")
        did = c.execute("SELECT deck_id FROM decks WHERE slug='d'").fetchone()[0]
        c.execute("INSERT INTO deck_assignments VALUES (?, 'a', 'nonfoil', 2, '2025-01-01')", (did,))
    plan = sets.plan_counts([CountChange("a", "nonfoil", 1, expected=3), CountChange("c", "foil", 3, expected=0),
                             CountChange("zz", "foil", add=1)])
    assert not plan["ok"] and plan["unknown"] == ["zz"]
    assert plan["stale"] == [{"scryfall_id": "c", "finish": "foil", "name": "Gamma", "set_code": "tst", "collector_number": "3", "expected": 0, "current": 1}]
    assert plan["below_pledged"][0]["decks"] == ["Deck"] and plan["below_pledged"][0]["pledged"] == 2
    with pytest.raises(sets.BelowPledged) as e:
        sets.apply_counts([CountChange("a", "nonfoil", 1)], label="x")
    assert e.value.rows[0]["decks"] == ["Deck"]


def test_request_shape_errors_raise(two):
    for bad in (CountChange("a", "nonfoil"), CountChange("a", "nonfoil", 1, add=1), CountChange("a", "nonfoil", add=0)):
        with pytest.raises(ValueError):
            sets.plan_counts([bad])


def test_noop_leaves_no_event(two):
    res = sets.apply_counts([CountChange("a", "nonfoil", 3)], label="x")
    assert res["ingest_id"] is None and res["rows"] == []
    assert _events() == []


def test_stale_expected_refuses_everything(two):
    with pytest.raises(sets.StaleCounts) as e:
        sets.apply_counts([CountChange("b", "nonfoil", 1, expected=0),
                           CountChange("a", "nonfoil", 4, expected=2)], label="x")
    # Every stale cell is reported with its current count, so the editor can rebase it.
    assert e.value.rows == [{"scryfall_id": "a", "finish": "nonfoil", "name": "Alpha", "set_code": "tst", "collector_number": "1", "expected": 2, "current": 3}]
    assert _qty("b", "nonfoil") == 0 and _events() == []


def test_below_pledged_refused(two):
    with db.connect() as c:
        c.execute("INSERT INTO decks (slug, name, created_at, updated_at) VALUES ('d', 'D', '2025-01-01', '2025-01-01')")
        did = c.execute("SELECT deck_id FROM decks WHERE slug='d'").fetchone()[0]
        c.execute("INSERT INTO deck_assignments VALUES (?, 'a', 'nonfoil', 2, '2025-01-01')", (did,))
    with pytest.raises(sets.BelowPledged):
        sets.apply_counts([CountChange("a", "nonfoil", 1)], label="x")
    assert sets.apply_counts([CountChange("a", "nonfoil", 2)], label="x")["copies_removed"] == 1


@pytest.mark.parametrize("bad", [
    [CountChange("zzz", "nonfoil", 1)],
    [CountChange("a", "etched", 1)],
    [CountChange("a", "nonfoil", -1)],
    [CountChange("a", "nonfoil", 1), CountChange("a", "nonfoil", 2)],
])
def test_invalid_changes_refused(two, bad):
    with pytest.raises((ValueError, LookupError)):
        sets.apply_counts(bad, label="x")
    assert _qty("a", "nonfoil") == 3


def test_route(two, monkeypatch):
    from magic_manager.web.app import create_app
    with TestClient(create_app(serve_frontend=False)) as client:
        assert client.get("/api/undo").json() is None
        r = client.post("/api/collection/checklist", json={
            "family": "Test", "changes": [{"scryfall_id": "a", "finish": "nonfoil", "qty": 4, "expected": 3}]})
        assert r.status_code == 200, r.text
        assert r.json()["copies_added"] == 1
        # The write guard took the restore point before the first write.
        assert client.get("/api/undo").json()["reason"] == "before saving a checklist"
        r = client.post("/api/collection/checklist", json={
            "family": "Test", "changes": [{"scryfall_id": "a", "finish": "nonfoil", "qty": 9, "expected": 3}]})
        assert r.status_code == 409
        assert r.json()["detail"]["stale"] == [{"scryfall_id": "a", "finish": "nonfoil", "name": "Alpha", "set_code": "tst", "collector_number": "1", "expected": 3, "current": 4}]
        with db.connect() as c:
            c.execute("INSERT INTO decks (slug, name, created_at, updated_at) VALUES ('d', 'D', '2025-01-01', '2025-01-01')")
            did = c.execute("SELECT deck_id FROM decks WHERE slug='d'").fetchone()[0]
            c.execute("INSERT INTO deck_assignments VALUES (?, 'a', 'nonfoil', 2, '2025-01-01')", (did,))
        r = client.post("/api/collection/checklist", json={
            "family": "Test", "changes": [{"scryfall_id": "a", "finish": "nonfoil", "qty": 1}]})
        assert r.status_code == 409 and "built decks" in r.json()["detail"]["message"]
        assert r.json()["detail"]["below"] == [{"scryfall_id": "a", "finish": "nonfoil", "name": r.json()["detail"]["below"][0]["name"],
                                                "qty": 1, "pledged": 2, "decks": ["D"]}]
        # The preview reports the same problem without writing (and without the write guard).
        r = client.post("/api/collection/checklist/preview", json={
            "family": "Test", "changes": [{"scryfall_id": "a", "finish": "nonfoil", "qty": 1},
                                          {"scryfall_id": "a", "finish": "foil", "add": 2}]})
        assert r.status_code == 200, r.text
        p = r.json()
        assert not p["ok"] and p["below_pledged"][0]["decks"] == ["D"]
        assert [(x["finish"], x["kind"], x["old"], x["new"]) for x in p["rows"]] == [
            ("nonfoil", "set", 4, 1), ("foil", "add", 0, 2)]
        assert p["mode"] == "replace"
        r = client.post("/api/collection/checklist", json={
            "family": "Test", "changes": [{"scryfall_id": "a", "finish": "nonfoil", "qty": 1, "add": 1}]})
        assert r.status_code == 422
        r = client.post("/api/collection/checklist", json={
            "family": "Test", "changes": [{"scryfall_id": "a", "finish": "nonfoil", "qty": 5},
                                          {"scryfall_id": "a", "finish": "nonfoil", "qty": 6}]})
        assert r.status_code == 422
        r = client.post("/api/collection/checklist", json={
            "family": "Test", "changes": [{"scryfall_id": "nope", "finish": "nonfoil", "qty": 1}]})
        assert r.status_code == 404


# ---------- the XLSX/MD modify path shares the per-row writer ----------

def _md(path, rows):
    """Markdown master-list rows: (cn, nonfoil, foil)."""
    path.write_text("\n".join(f"- (TST) {cn} [N:{n} F:{f}] — card {cn}" for cn, n, f in rows) + "\n",
                    encoding="utf-8")
    return path


@pytest.fixture
def four(seed_cards, make_card, fake_scryfall):
    cards = [make_card(id=sid, name=name, collector_number=cn)
             for sid, name, cn in (("a", "Alpha", "1"), ("b", "Beta", "2"), ("c", "Gamma", "3"), ("d", "Delta", "4"))]
    seed_cards(cards)
    fake_scryfall(collection_found=cards)
    inventory.inventory_add("a", "nonfoil", 3)
    inventory.inventory_add("c", "foil", 1)
    inventory.inventory_add("d", "nonfoil", 4)


def test_xlsx_modify_sets_rows_and_leaves_absent_rows(four, tmp_path):
    md = _md(tmp_path / "tst-modify-checklist.md", [("1", 5, 0), ("2", 2, 0), ("4", 1, 0)])
    res = sets.ingest_inventory_from_xlsx(md, mode="replace", label="set:tst")
    assert (res["added"], res["updated"], res["zeroed"]) == (1, 2, 0)
    assert (_qty("a", "nonfoil"), _qty("b", "nonfoil"), _qty("d", "nonfoil")) == (5, 2, 1)
    assert _qty("c", "foil") == 1             # absent from the file → untouched
    with db.connect() as c:
        assert ingest.reconcile_inventory_ledger(c) == []
    assert len(_events()) == 1


def test_xlsx_modify_zero_untouched_zeroes_absent_rows(four, tmp_path):
    md = _md(tmp_path / "tst-modify-checklist.md", [("1", 1, 0)])
    res = sets.ingest_inventory_from_xlsx(md, mode="replace", zero_untouched=True, label="set:tst")
    assert (res["updated"], res["zeroed"]) == (1, 2)
    assert (_qty("a", "nonfoil"), _qty("c", "foil"), _qty("d", "nonfoil")) == (1, 0, 0)
    with db.connect() as c:
        assert ingest.reconcile_inventory_ledger(c) == []
        deltas = sorted(r["delta"] for r in c.execute(
            "SELECT delta FROM inventory_events WHERE ingest_id=?", (res["ingest_id"],)))
    assert deltas == [-4, -2, -1]


def test_adds_only_save_is_additive_and_revertible(two):
    res = sets.apply_counts([CountChange("a", "nonfoil", 5, expected=3),
                             CountChange("b", "foil", 2, expected=0)], label="web:checklist · Test")
    (ev,) = _events()
    assert ev["mode"] == "additive"
    assert ingest.not_revertible_reason(ev["method"], ev["mode"], ev["label"], ev["status"]) is None
    ingest.revert_event(res["ingest_id"], dry_run=False)
    assert _qty("a", "nonfoil") == 3 and _qty("b", "foil") == 0 and _qty("c", "foil") == 1


def test_mixed_save_is_replace_and_not_revertible(two):
    sets.apply_counts([CountChange("a", "nonfoil", 1), CountChange("b", "foil", 2)], label="web:checklist · Test")
    (ev,) = _events()
    assert ev["mode"] == "replace"
    assert ingest.not_revertible_reason(ev["method"], ev["mode"], ev["label"], ev["status"])


def test_stale_still_raises_on_adds_only(two):
    with pytest.raises(sets.StaleCounts):
        sets.apply_counts([CountChange("a", "nonfoil", 5, expected=1)], label="web:checklist · Test")


def test_stale_rows_name_the_card(two):
    plan = sets.plan_counts([CountChange("a", "nonfoil", 1, expected=2)])
    assert plan["stale"] == [{"scryfall_id": "a", "finish": "nonfoil", "name": "Alpha", "set_code": "tst",
                              "collector_number": "1", "expected": 2, "current": 3}]
    with pytest.raises(sets.StaleCounts, match="Alpha"):
        sets.apply_counts([CountChange("a", "nonfoil", 1, expected=2)], label="web:checklist · Test")


def test_save_holds_the_write_lock_while_it_plans(two, monkeypatch):
    """No other write can land between the plan and the write (BEGIN IMMEDIATE)."""
    real = count_edit.plan_counts
    seen: list[str] = []

    def plan_and_probe(items, *, conn=None):
        other = sqlite3.connect(str(db.db_path()), timeout=0)
        try:
            other.execute("BEGIN IMMEDIATE")
            seen.append("free")
            other.rollback()
        except sqlite3.OperationalError as e:
            seen.append(str(e))
        finally:
            other.close()
        return real(items, conn=conn)

    monkeypatch.setattr(count_edit, "plan_counts", plan_and_probe)
    count_edit.apply_counts([CountChange("b", "nonfoil", add=1)], label="web:checklist · Test")
    assert len(seen) == 1 and "locked" in seen[0]
    assert _qty("b", "nonfoil") == 1


def test_totals_fixture_matches_the_server(seed_cards, make_card):
    """The golden totals cases (tests/fixtures/checklist/totals.json) — the same file pins the
    client's `summarize` and the e2e mock, so the three copies of the rule can't drift."""
    import json
    from pathlib import Path
    fx = json.loads((Path(__file__).parent / "fixtures" / "checklist" / "totals.json").read_text())
    price = lambda v: None if v is None else f"{v:.2f}"  # noqa: E731
    seed_cards([make_card(id=c["scryfall_id"], name=c["name"], set=c["set_code"], collector_number=c["collector_number"],
                          prices={"usd": price(c["price_usd"]), "usd_foil": price(c["price_usd_foil"])})
                for c in fx["cards"]])
    with db.connect() as conn:
        conn.execute("INSERT INTO decks (slug, name, created_at, updated_at) VALUES ('d', 'D', '2025-01-01', '2025-01-01')")
        did = conn.execute("SELECT deck_id FROM decks WHERE slug='d'").fetchone()[0]
    for c in fx["cards"]:
        for fin, n in c["owned"].items():
            inventory.inventory_add(c["scryfall_id"], fin, n)
        for fin, n in c["pledged"].items():
            with db.connect() as conn:
                conn.execute("INSERT INTO deck_assignments VALUES (?, ?, ?, ?, '2025-01-01')", (did, c["scryfall_id"], fin, n))
    plan = count_edit.plan_counts([CountChange(**ch) for ch in fx["changes"]])
    want = fx["expected"]
    assert plan["copies_added"] == want["copies_added"]
    assert plan["copies_removed"] == want["copies_removed"]
    assert plan["value_change"] == pytest.approx(want["value_change"])
    assert plan["unpriced"] == want["unpriced"]
    assert plan["mode"] == want["mode"]
    assert sorted((r["scryfall_id"], r["finish"]) for r in plan["below_pledged"]) == sorted(
        (r["scryfall_id"], r["finish"]) for r in want["below_pledged"])
