"""Price trends: window parsing, basket weights, tolerance lookups, source
fallback, group math, breakdowns, movers, constant-basket checkpoints,
card_selector, the ``ids:`` selector term, markdown and the CLI. Offline."""
from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta

import pytest
from typer.testing import CliRunner

from magic_manager import db, price_history as ph, price_trends as pt, selectors

TODAY = date(2025, 6, 30)


def _hist(rows):
    with db.connect() as conn:
        ph.write_prices(conn, rows)


@pytest.fixture
def env(tmp_db, make_card, seed_cards):
    both = ["nonfoil", "foil"]
    seed_cards([
        make_card(id="a1", name="Alpha Card", collector_number="1", rarity="rare", finishes=both),
        make_card(id="a1b", name="Alpha Card", collector_number="9", rarity="rare", finishes=["nonfoil"]),
        make_card(id="a2", name="Beta Card", collector_number="2", rarity="mythic", finishes=["nonfoil"]),
        make_card(id="a3", name="Dfc Front // Dfc Back", collector_number="3", rarity="uncommon",
                  finishes=["nonfoil"]),
        make_card(id="a4", name="Gamma Card", collector_number="4", rarity="common", finishes=["nonfoil"]),
    ])
    with db.connect() as conn:
        conn.execute("INSERT INTO inventory (scryfall_id, finish, quantity) VALUES ('a1', 'nonfoil', 3)")
        conn.execute("INSERT INTO inventory (scryfall_id, finish, quantity) VALUES ('a2', 'nonfoil', 1)")
        for d in ("2025-04-01", "2025-06-30"):
            ph._record_day(conn, d, "loaded", 0, None, None)
    T = "tcgplayer"
    _hist([
        ("a1", "nonfoil", T, "2025-04-01", 10.0), ("a1", "nonfoil", T, "2025-05-31", 11.0),
        ("a1", "nonfoil", T, "2025-06-30", 12.0),
        ("a1", "foil", T, "2025-04-01", 20.0), ("a1", "foil", T, "2025-06-30", 10.0),
        ("a2", "nonfoil", T, "2025-03-25", 100.0), ("a2", "nonfoil", T, "2025-06-30", 100.0),
        ("a3", "nonfoil", "scryfall", "2025-04-01", 5.0), ("a3", "nonfoil", "scryfall", "2025-06-30", 6.0),
        ("a4", "nonfoil", T, "2025-06-30", 3.0),  # no start price -> unpriced
    ])
    return None


def test_parse_since():
    first = date(2024, 2, 8)
    p = lambda s: pt.parse_since(s, today=TODAY, first_day=first)  # noqa: E731
    assert p("7d") == date(2025, 6, 23)
    assert p("2w") == date(2025, 6, 16)
    assert p("6m") == date(2025, 1, 1)
    assert p("1y") == date(2024, 6, 30)
    assert p("2025-03-01") == date(2025, 3, 1)
    assert p("all") == first
    assert pt.parse_since("all", today=TODAY, first_day=None) == TODAY
    for bad in ("", "abc", "5x", "2025-13-40", "-3d"):
        with pytest.raises(ValueError):
            p(bad)


def test_basket_weights(env):
    owned = {(i.scryfall_id, i.finish): i.weight for i in pt.basket("inventory", owned=True)}
    assert owned == {("a1", "nonfoil"): 3, ("a2", "nonfoil"): 1}
    # a universe term + owned: only held printings, weighted
    held = {(i.scryfall_id, i.finish): i.weight for i in pt.basket("ids:a1,a2,a3", owned=True)}
    assert held == owned
    allp = pt.basket("ids:a1,a2,a3", owned=False)
    assert {(i.scryfall_id, i.finish) for i in allp} == {
        ("a1", "nonfoil"), ("a1", "foil"), ("a2", "nonfoil"), ("a3", "nonfoil")}
    assert all(i.weight == 1 for i in allp)
    it = next(i for i in allp if i.scryfall_id == "a2")
    assert (it.name, it.rarity, it.treatment) == ("Beta Card", "mythic", "regular")


def test_prices_at_tolerance_and_fallback(env):
    keys = [("a2", "nonfoil")]
    assert pt.prices_at(keys, date(2025, 3, 25), source="tcgplayer") == {("a2", "nonfoil"): 100.0}   # exact
    assert pt.prices_at(keys, date(2025, 4, 1), source="tcgplayer") == {("a2", "nonfoil"): 100.0}    # 7 days back
    assert pt.prices_at(keys, date(2025, 4, 4), source="tcgplayer") == {("a2", "nonfoil"): 100.0}    # 10 days
    assert pt.prices_at(keys, date(2025, 4, 5), source="tcgplayer") == {}                            # 11 days
    assert pt.prices_at([], date(2025, 4, 1), source="tcgplayer") == {}
    # scryfall fills a tcgplayer gap, never the reverse
    a3 = [("a3", "nonfoil")]
    assert pt.prices_at(a3, date(2025, 6, 30), source="tcgplayer") == {("a3", "nonfoil"): 6.0}
    a1 = [("a1", "nonfoil")]
    assert pt.prices_at(a1, date(2025, 6, 30), source="scryfall") == {}
    # a tcgplayer row beats a scryfall row for the same key
    _hist([("a1", "nonfoil", "scryfall", "2025-06-30", 99.0)])
    assert pt.prices_at(a1, date(2025, 6, 30), source="tcgplayer") == {("a1", "nonfoil"): 12.0}


def test_trend_catalog_totals_and_movers(env):
    r = pt.trend("ids:a1,a2,a3,a4", since="2025-04-01", top=5, today=TODAY)
    t = r.total
    assert (r.start_day, r.end_day) == ("2025-04-01", "2025-06-30")
    assert (t.items, t.priced) == (5, 4)
    assert t.start_value == pytest.approx(135.0) and t.end_value == pytest.approx(128.0)
    assert t.change_usd == pytest.approx(-7.0)
    assert t.change_pct == pytest.approx(128 / 135 - 1)
    assert t.median_pct == pytest.approx(0.1)          # [-50%, 0, +20%, +20%]
    assert (t.up, t.down, t.flat) == (2, 1, 1)
    assert [i.scryfall_id for i in r.unpriced] == ["a4"]
    assert [(m.item.scryfall_id, m.item.finish) for m in r.risers] == [("a1", "nonfoil"), ("a3", "nonfoil")]
    assert [(m.item.scryfall_id, m.item.finish) for m in r.fallers] == [("a1", "foil")]
    assert r.fallers[0].delta_usd == pytest.approx(-10.0)
    assert r.breakdown == [] and r.history_since == "2025-04-01"


def test_trend_owned_weights(env):
    r = pt.trend("inventory", owned=True, since="2025-04-01", today=TODAY)
    assert r.total.start_value == pytest.approx(130.0) and r.total.end_value == pytest.approx(136.0)
    assert r.risers[0].delta_usd == pytest.approx(6.0)     # weight 3 x $2
    assert "×3" in pt.render_markdown(r)


def _cover(day, prices=None):
    """History for every priced position of the a1..a3 basket on ``day``."""
    p = prices or {}
    _hist([("a1", "nonfoil", "tcgplayer", day, p.get("a1", 11.0)), ("a1", "foil", "tcgplayer", day, 20.0),
           ("a2", "nonfoil", "tcgplayer", day, 100.0), ("a3", "nonfoil", "scryfall", day, 5.0)])


def test_checkpoints_omitted_without_history(env):
    r = pt.trend("ids:a1,a2,a3,a4", since="2025-04-01", today=TODAY)
    assert [label for label, _ in r.total.checkpoints] == ["start", "end"]   # 05-31 covers 1 of 3 items
    assert "no history near 30d ago" in r.notes and "no history near 7d ago" in r.notes
    assert [d for d, _ in r.weekly] == ["2025-06-30"]       # only the end-day Monday is covered
    assert "| Checkpoints |" not in pt.render_markdown(r)


def test_checkpoints_constant_basket(env):
    _cover("2025-05-31")
    _cover("2025-06-23", {"a1": 11.5})
    r = pt.trend("ids:a1,a2,a3,a4", since="2025-04-01", today=TODAY)
    cps = dict(r.total.checkpoints)
    assert list(cps) == ["start", "30d", "7d", "end"]      # 90d anchor == start day: not inside the window
    assert cps["start"] == pytest.approx(135.0) and cps["end"] == pytest.approx(128.0)
    assert cps["30d"] == pytest.approx(11 + 20 + 100 + 5)
    assert cps["7d"] == pytest.approx(11.5 + 20 + 100 + 5)
    assert not any("no history near" in n for n in r.notes)
    weekly = dict(r.weekly)
    assert weekly["2025-06-23"] == pytest.approx(11.5 + 20 + 100 + 5) and "2025-06-30" in weekly


def test_breakdowns(env):
    r = pt.trend("ids:a1,a2,a3", since="2025-04-01", by="rarity", today=TODAY)
    assert [g.key for g in r.breakdown] == ["mythic", "rare", "uncommon"]       # end value desc
    assert r.breakdown[1].end_value == pytest.approx(22.0)
    r = pt.trend("ids:a1,a2,a3", since="2025-04-01", by="finish", today=TODAY)
    assert {g.key: g.end_value for g in r.breakdown} == {"nonfoil": pytest.approx(118.0), "foil": pytest.approx(10.0)}
    assert pt.trend("ids:a1", since="2025-04-01", by="set", today=TODAY).breakdown[0].key == "tst"
    assert pt.trend("ids:a1", since="2025-04-01", by="treatment", today=TODAY).breakdown
    with pytest.raises(ValueError):
        pt.trend("ids:a1", by="color", today=TODAY)


def test_trend_errors_and_empty_history(env, tmp_path, monkeypatch):
    with pytest.raises(ValueError):
        pt.trend("ids:a1", since="2025-07-01", until="2025-06-01", today=TODAY)
    with pytest.raises(ValueError):
        pt.trend("ids:a1", until="soon", today=TODAY)
    with pytest.raises(selectors.SelectorInputError):
        pt.trend("bogus:thing", today=TODAY)
    with sqlite3.connect(db.db_path()) as raw:   # the app's own connection refuses this
        raw.execute("DELETE FROM card_price_history")
        raw.execute("DELETE FROM price_history_days")
    r = pt.trend("inventory", owned=True, today=TODAY)
    assert r.total.priced == 0 and any("no history loaded" in n for n in r.notes)
    assert "Price trend" in pt.render_markdown(r)


def test_card_selector_and_ids_term(env):
    sel = pt.card_selector("alpha card")
    assert sel == "ids:a1,a1b"
    assert {r.scryfall_id for r in selectors.materialize(sel)} == {"a1", "a1b"}
    assert pt.card_selector("DFC FRONT") == "ids:a3"                 # front face
    assert pt.card_selector("Dfc Front // Dfc Back") == "ids:a3"
    with pytest.raises(LookupError):
        pt.card_selector("Nope")
    with pytest.raises(selectors.SelectorParseError):
        selectors.parse("ids:")
    assert selectors.materialize("ids:a2,zzz")[0].scryfall_id == "a2"   # unknown ids dropped
    assert {r.finish for r in selectors.materialize("ids:a1 finish=foil")} == {"foil"}


def test_render_markdown(env):
    _cover("2025-05-31")
    _cover("2025-06-23")
    r = pt.trend("ids:a1,a2,a3,a4", since="2025-04-01", by="rarity", today=TODAY)
    md = pt.render_markdown(r)
    assert md.startswith("### Price trend — ids:a1,a2,a3,a4 (every printing) · 2025-04-01 → 2025-06-30 · TCGplayer market")
    for frag in ("| Metric | Value |", "| Value | $135.00 → $128.00 (-$7.00, -5.2%) |", "| Priced | 4 of 5 (1 unpriced) |",
                 "| Checkpoints | 30d ago", "| Rarity | Items |", "**Biggest fallers**", "**Biggest risers**",
                 "Alpha Card (TST 1) foil", "Prices through: 2025-06-30 (history since 2025-04-01)."):
        assert frag in md, frag
    d = pt.as_dict(r)
    assert d["risers"][0]["delta_usd"] == pytest.approx(2.0)
    json.dumps(d)


def test_cli_trend(env):
    from magic_manager.cli import app
    runner = CliRunner()
    ok = runner.invoke(app, ["prices", "trend", "inventory", "--owned", "--since", "all"])
    assert ok.exit_code == 0, ok.output
    assert "Price trend" in ok.output and "owned copies" in ok.output
    j = runner.invoke(app, ["prices", "trend", "--card", "Alpha Card", "--since", "all", "--json"])
    assert j.exit_code == 0, j.output
    assert json.loads(j.stdout)["total"]["priced"] == 2
    for args in (["bogus:x"], ["inventory", "--since", "nope"], ["--card", "Nope"], [],
                 ["inventory", "--card", "Alpha Card"], ["inventory", "--by", "color"]):
        res = runner.invoke(app, ["prices", "trend", *args])
        assert res.exit_code == 2, (args, res.output)


def test_owned_wishlist_weights_by_copies_held(env):
    from magic_manager import wishlist
    wishlist.wishlist_add("a1", "nonfoil", "want", 4)   # 3 held, 4 wanted
    wishlist.wishlist_add("a4", "nonfoil", "want", 2)   # not held
    items = pt.basket("wishlist", owned=True)
    assert {(i.scryfall_id, i.finish): i.weight for i in items} == {("a1", "nonfoil"): 3}
    assert {i.scryfall_id: i.weight for i in pt.basket("wishlist", owned=False)} == {"a1": 1, "a4": 1}


def test_etched_only_printing_is_priced_via_foil_key(env, make_card, seed_cards):
    seed_cards([make_card(id="e1", name="Etched Card", collector_number="7", finishes=["etched"]),
                make_card(id="e2", name="Both Card", collector_number="8", finishes=["foil", "etched"])])
    with db.connect() as conn:
        conn.execute("INSERT INTO inventory (scryfall_id, finish, quantity) VALUES ('e1', 'foil', 2)")
        conn.execute("INSERT INTO inventory (scryfall_id, finish, quantity) VALUES ('e2', 'foil', 1)")
    T = "tcgplayer"
    _hist([("e1", "etched", T, "2025-04-01", 10.0), ("e1", "etched", T, "2025-06-30", 15.0),
           ("e2", "etched", T, "2025-04-01", 99.0), ("e2", "etched", T, "2025-06-30", 99.0),
           ("e2", "foil", T, "2025-04-01", 4.0), ("e2", "foil", T, "2025-06-30", 6.0)])
    # a1/a2 (nonfoil, held) are in the basket too; look only at the foil positions
    r = pt.trend("inventory", owned=True, since="2025-04-01", today=TODAY)
    assert not [i for i in r.unpriced if i.scryfall_id in ("e1", "e2")]
    foil = {m.item.scryfall_id: (m.start, m.end) for m in r.risers + r.fallers if m.item.finish == "foil"}
    assert foil == {"e1": (10.0, 15.0), "e2": (4.0, 6.0)}  # e2 uses its foil series, not etched
    assert r.total.start_value == pytest.approx(130.0 + 2 * 10.0 + 4.0)   # e2 uses its foil series, not etched
    assert r.total.end_value == pytest.approx(136.0 + 2 * 15.0 + 6.0)
    assert pt.prices_at([("e1", "foil")], date(2025, 6, 30), source="tcgplayer") == {("e1", "foil"): 15.0}


def test_relative_window_counts_back_from_last_loaded_day(env):
    late = date(2025, 7, 20)   # last loaded day is 2025-06-30: 20 days ago
    r = pt.trend("inventory", owned=True, since="7d", today=late)
    assert (r.start_day, r.end_day) == ("2025-06-23", "2025-06-30")
    assert "history ends 2025-06-30 — run mm prices capture to bring it up to date" in r.notes
    r = pt.trend("inventory", owned=True, since="7d", until="2025-06-30", today=late)
    assert not any(n.startswith("history ends") for n in r.notes)


# ---------- web charts: card_series, family_basket, settle_start ----------

def test_card_series_per_finish_with_scryfall_only_in_the_gaps(env):
    _hist([("a1", "nonfoil", "scryfall", "2025-04-05", 77.0),    # TCGplayer price 4 days before: ignored
           ("a1", "nonfoil", "scryfall", "2025-04-20", 10.5)])   # none within 10 days: fills the gap
    r = pt.card_series("a1")
    assert r.series == {
        "nonfoil": [("2025-04-01", 10.0), ("2025-04-20", 10.5), ("2025-05-31", 11.0), ("2025-06-30", 12.0)],
        "foil": [("2025-04-01", 20.0), ("2025-06-30", 10.0)]}
    assert (r.presale_dropped, r.printings) == (False, 1)
    assert pt.card_series("a1b") == pt.CardSeries({}, False, 0)   # known printing, nothing stored
    with pytest.raises(LookupError):
        pt.card_series("nope")


def test_card_series_reads_etched_as_foil(env, make_card, seed_cards):
    seed_cards([make_card(id="e1", name="Etched Card", collector_number="7", finishes=["etched"])])
    _hist([("e1", "etched", "tcgplayer", "2025-04-01", 10.0)])
    assert pt.card_series("e1").series == {"foil": [("2025-04-01", 10.0)]}


def test_any_printing_follows_the_cheapest_play_copy_each_day(env, make_card, seed_cards):
    from magic_manager import all_printings
    card = {"oracle_id": "o-any", "name": "Reprinted", "finishes": ["nonfoil"], "released_at": "2024-01-01"}
    seed_cards([make_card(id="p1", collector_number="20", **card),
                make_card(id="gold", collector_number="21", border_color="gold", **card)])
    with db.connect() as conn:   # printings only Scryfall's list has: one plain, one released later, one Spanish
        conn.executemany(all_printings._UPSERT, [all_printings._row(make_card(id=i, set="far", **{**card, **more})) for i, more in (
            ("p2", {}), ("late", {"released_at": "2025-05-10"}), ("es", {"lang": "es"}))])
    T = "tcgplayer"
    _hist([("p1", "nonfoil", T, "2025-05-01", 5.0), ("p1", "nonfoil", T, "2025-05-02", 5.0), ("p1", "nonfoil", T, "2025-05-20", 1.0),
           ("p2", "nonfoil", T, "2025-05-01", 3.0),                       # no reading on the 2nd: still 3.00 then, gone by the 20th
           ("late", "nonfoil", T, "2025-05-02", 0.5), ("late", "nonfoil", T, "2025-05-20", 2.0),   # presale, then real
           ("gold", "nonfoil", T, "2025-05-01", 0.1), ("es", "nonfoil", T, "2025-05-01", 0.2)])    # never stand in
    r = pt.card_series("p1", any_printing=True)
    assert r.series == {"nonfoil": [("2025-05-01", 3.0), ("2025-05-02", 3.0), ("2025-05-20", 1.0)]}
    assert (r.printings, r.presale_dropped) == (3, True)
    assert pt.card_series("es", any_printing=True).series == r.series       # asked from any of them
    assert pt.card_series("p2").series == {"nonfoil": [("2025-05-01", 3.0)]}   # known without a local card


def test_presale_prices_are_dropped_unless_they_are_all_there_is(env):
    with db.connect() as conn:
        conn.execute("UPDATE cards SET released_at = '2025-05-01' WHERE scryfall_id = 'a1'")
    r = pt.card_series("a1")
    series, dropped = r.series, r.presale_dropped
    assert (series["nonfoil"][0], dropped) == (("2025-05-31", 11.0), True)
    with db.connect() as conn:
        conn.execute("UPDATE cards SET released_at = '2026-01-01' WHERE scryfall_id = 'a1'")
    r = pt.card_series("a1")
    series, dropped = r.series, r.presale_dropped
    assert (len(series["nonfoil"]), dropped) == (3, False)


def test_family_basket_is_what_you_own_in_those_families(env, make_card, seed_cards, monkeypatch):
    from magic_manager import family_status
    seed_cards([make_card(id="o1", name="Other Set", set="oth", collector_number="1", finishes=["nonfoil"])])
    with db.connect() as conn:
        conn.execute("INSERT INTO inventory (scryfall_id, finish, quantity) VALUES ('o1', 'nonfoil', 2)")
        home = conn.execute("SELECT set_code FROM cards WHERE scryfall_id = 'a1'").fetchone()[0]

    def resolve(code):
        if code == "zzz":
            raise LookupError("unknown set 'zzz'")
        return code, code.upper(), [{"code": code}]
    monkeypatch.setattr(family_status, "resolve_family", resolve)
    ids = lambda fams: {i.scryfall_id: i.weight for i in pt.family_basket(fams)}  # noqa: E731
    assert ids([]) == {"a1": 3, "a2": 1, "o1": 2}
    assert ids([home]) == {"a1": 3, "a2": 1}
    assert ids(["oth"]) == {"o1": 2}
    assert ids(["oth", "zzz"]) == {"o1": 2}   # an unknown code is left out, never widened to everything
    assert ids(["zzz"]) == {}


def test_settle_start_waits_for_half_the_basket_and_ignores_presale(env):
    with db.connect() as conn:
        conn.execute("UPDATE cards SET released_at = '2025-05-20' WHERE scryfall_id IN ('a1', 'a2')")
    _hist([("a1", "nonfoil", "tcgplayer", "2025-06-02", 11.5)])
    r = pt.trend("inventory", owned=True, since="2025-04-01", today=TODAY, settle_start=True)
    assert (r.start_day, r.start_moved, r.total.priced) == ("2025-06-02", True, 1)   # a1 only; a2 has no price since release
    assert (r.total.start_value, r.total.end_value) == (pytest.approx(34.5), pytest.approx(36.0))
    r = pt.trend("inventory", owned=True, since="2025-04-01", today=TODAY)   # the CLI's reading is unchanged
    assert (r.start_day, r.start_moved, r.total.priced) == ("2025-04-01", False, 2)


def test_price_history_routes(env):
    from fastapi.testclient import TestClient
    from magic_manager.web.app import create_app
    with TestClient(create_app()) as c:
        r = c.get("/api/cards/a1/prices").json()
        assert [(s["finish"], len(s["points"])) for s in r["series"]] == [("nonfoil", 3), ("foil", 2)]
        assert r["series"][0]["points"][0] == {"day": "2025-04-01", "usd": 10.0}
        assert c.get("/api/cards/nope/prices").status_code == 404
        assert c.get("/api/cards/a1/prices", params={"printing": "any"}).json()["printings"] >= 1
        assert c.get("/api/cards/a1/prices", params={"printing": "all"}).status_code == 422
        t = c.get("/api/collection/price-trend", params={"window": "90d"}).json()
        assert (t["printings"], t["followed"], t["up"], t["flat"]) == (2, 2, 1, 1)
        assert t["points"][0] == {"day": t["start"], "usd": 130.0} and t["points"][-1] == {"day": "2025-06-30", "usd": 136.0}
        assert t["change_usd"] == 6.0
        assert c.get("/api/collection/price-trend", params={"window": "5y"}).status_code == 422


def test_sampled_read_gives_the_same_prices_as_a_full_one(tmp_db):
    import random
    rnd = random.Random(7)
    lo, hi = date(2025, 1, 1), date(2025, 6, 30)
    days = [lo + timedelta(days=i) for i in range((hi - lo).days + 1)]
    keys = [(f"c{i}", fin) for i in range(30) for fin in ("nonfoil", "foil")]
    rows = []
    for i, (sid, fin) in enumerate(keys):
        first = rnd.choice(days[:120])                       # released partway through
        for d in days:
            if d >= first and rnd.random() < (1.0, 0.5, 0.05)[i % 3]:   # complete, patchy, sparse
                rows.append((sid, "etched" if fin == "foil" and i % 4 == 1 else fin,
                             rnd.choice(("tcgplayer", "tcgplayer", "scryfall")), d.isoformat(), rnd.randint(1, 900) / 100))
    with db.connect() as conn:
        ph.write_prices(conn, rows)
    sample = [lo, hi, *(d for d in days if d.weekday() == 0)]
    back = lo - timedelta(days=pt.TOLERANCE_DAYS)
    full = pt._PriceIndex.load(keys, back, hi, "tcgplayer")
    quick = pt._PriceIndex.load(keys, back, hi, "tcgplayer", sample=sample)
    assert all(quick.at(d) == full.at(d) for d in sample)
    assert any(full.at(d) for d in sample)
