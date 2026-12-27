"""Which printing stands for a deck's cards (printing_policy + V41)."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from magic_manager import (
    card_floor, construct, db, deck_edit, deck_view, decks, decksource, inventory, mtgjson, printing_policy, recipes,
    selectors, sets,
)
from magic_manager.cli import app
from magic_manager.deck_edit import DraftCard
from magic_manager.web.app import create_app

# CHEAP sorts last by id, so "cheapest first" can't pass on id order.
OLD, NEW, CHEAP, GOLD = "p-old", "p-new", "p-z-cheap", "p-gold"


@pytest.fixture
def ring(seed_cards, make_card):
    """One card in four printings: stored (dear), newest, cheapest, and a gold-bordered copy cheaper than all."""
    def p(sid, cn, usd, day, **kw):
        return make_card(id=sid, name="Ring", collector_number=cn, released_at=day,
                         prices={"usd": usd, "usd_foil": None}, **kw)
    seed_cards([p(OLD, "1", "9.00", "2001-01-01"), p(NEW, "2", "3.00", "2026-01-01"),
                p(CHEAP, "3", "1.00", "2015-01-01"), p(GOLD, "4", "0.10", "1997-01-01", border_color="gold")])


def _deck(slug="d", n=1, **kw):
    decks.deck_create(slug, slug, precon_state="deconstructed", **kw)
    decks.deck_add_card(slug, OLD, "main", "nonfoil", n)
    return slug


def _pledged(slug):
    with db.connect() as c:
        return decks.deck_pledged(c, decks._fetch_deck(c, slug)["deck_id"])


def test_picks_cheapest_play_copy_and_newest(ring):
    with db.connect() as c:
        assert printing_policy.picks(c, [OLD], "cheapest")[OLD].scryfall_id == CHEAP
        assert printing_policy.picks(c, [OLD], "generic")[OLD].scryfall_id == NEW
        assert printing_policy.picks(c, [OLD], "exact") == {}


def test_default_deck_shows_and_values_the_cheapest(ring):
    slug = _deck()
    card = deck_view.deck_detail(slug)["cards"][0]
    assert card["printing"]["scryfall_id"] == OLD and card["shown"]["scryfall_id"] == CHEAP
    assert {d["slug"]: d["value_usd"] for d in deck_view.deck_summaries()} == {slug: 1.0}
    assert [r.scryfall_id for r in selectors.materialize(f"deck:{slug}")] == [CHEAP]


def test_precons_stay_exact(ring):
    _deck("pre", source_precon_file_name="x")
    with db.connect() as c:
        assert printing_policy.shown(c) == {}


def test_build_takes_cheapest_copies_first_and_any_printing_counts(ring):
    inventory.inventory_add(NEW, "nonfoil", 1)
    inventory.inventory_add(CHEAP, "nonfoil", 1)
    slug = _deck()
    assert deck_edit.build_plan(slug)["short"] == []
    deck_edit.build(slug)
    assert _pledged(slug) == {(CHEAP, "nonfoil"): 1}


def test_recipe_cap_counts_every_printing(ring):
    inventory.inventory_add(NEW, "nonfoil", 1)
    inventory.inventory_add(CHEAP, "nonfoil", 1)
    slug = _deck()
    decks.deck_assign_batch(slug, [(CHEAP, "nonfoil", 1)])
    with pytest.raises(decks.AssignmentOverflow):
        decks.deck_assign_batch(slug, [(NEW, "nonfoil", 1)])


def test_pin_and_policy_save_and_rebalance(ring):
    inventory.inventory_add(OLD, "nonfoil", 1)
    inventory.inventory_add(CHEAP, "nonfoil", 1)
    slug = _deck()
    deck_edit.build(slug)
    v = decks.deck_get(slug).current_version_id
    pv = deck_edit.preview(slug, [DraftCard(OLD, "main", "nonfoil", 1, True)])
    assert [c["pinned"] for c in pv["changes"]] == [True]
    deck_edit.save(slug, [DraftCard(OLD, "main", "nonfoil", 1, True)], expected_version_id=v)
    assert _pledged(slug) == {(OLD, "nonfoil"): 1}                 # the pin moved the pledge
    assert deck_view.deck_detail(slug)["cards"][0]["shown"] is None
    v2 = decks.deck_get(slug).current_version_id
    deck_edit.set_printing_policy(slug, "exact")
    assert decks.deck_get(slug).printing_policy == "exact"
    assert decks.deck_get(slug).current_version_id == v2            # policy alone cuts no version


def test_coverage_never_counts_a_copy_twice():
    have = printing_policy.coverage({("a", False): 1, ("b", True): 2}, {"a": "o", "b": "o"}, {"a": 1}, {"o": 2})
    assert have == (2, 1)


def test_construct_nets_any_printing(ring):
    inventory.inventory_add(NEW, "nonfoil", 1)
    rows = construct.net_against_loose(construct.expand_slug(_deck(n=2)).needs)
    assert sum(r.buy_qty for r in rows) == 1


# ---------- a built deck is what is really in it ----------

def _values(slug):
    return ({d["slug"]: d["value_usd"] for d in deck_view.deck_summaries()}[slug], decks.deck_value(slug)["total"],
            {r.scryfall_id: r.quantity for r in selectors.materialize(f"deck:{slug}")})


def test_built_row_from_several_printings_counts_each(ring):
    inventory.inventory_add(OLD, "nonfoil", 1)
    inventory.inventory_add(CHEAP, "nonfoil", 2)
    slug = _deck(n=4)
    deck_edit.build(slug, allow_shortfall=True)
    listed, valued, rows = _values(slug)                    # 1 at $9 + 2 at $1, and one still to buy at $1
    assert (listed, valued, rows) == (12.0, 12.0, {OLD: 1, CHEAP: 3})
    card = deck_view.deck_detail(slug)["cards"][0]
    assert (card["shown"]["scryfall_id"], card["pledged_here"]) == (CHEAP, 3)


def test_built_from_a_dearer_copy_shows_that_copy(ring):
    inventory.inventory_add(NEW, "nonfoil", 1)
    slug = _deck()
    deck_edit.build(slug)
    listed, valued, rows = _values(slug)
    assert (listed, valued, rows) == (3.0, 3.0, {NEW: 1})
    assert deck_view.deck_detail(slug)["cards"][0]["shown"]["scryfall_id"] == NEW
    assert [d["pledged_pct"] for d in deck_view.deck_summaries()] == [100]


@pytest.mark.parametrize("pinned, held", [(False, NEW), (True, OLD)])
def test_maybeboard_never_claims_the_copy_in_the_deck(ring, pinned, held):
    inventory.inventory_add(held, "nonfoil", 1)
    decks.deck_create("d", "D", precon_state="deconstructed")
    decks.deck_add_card("d", OLD, "maybe", "nonfoil", 1, keep_exact=pinned)     # listed first
    decks.deck_add_card("d", OLD, "main", "nonfoil", 1)
    slug = "d"
    deck_edit.build(slug)
    shown = {c["board"]: (c["shown"] or c["printing"])["scryfall_id"] for c in deck_view.deck_detail(slug)["cards"]}
    assert shown == {"main": held, "maybe": OLD if pinned else CHEAP}
    prices = {OLD: 9.0, NEW: 3.0, CHEAP: 1.0}
    assert _values(slug)[0] == _values(slug)[1] == prices[held] + prices[shown["maybe"]]


def test_pinned_and_loose_rows_of_one_card(ring):
    """The pinned row holds its own printing; the loose one keeps the other copy."""
    inventory.inventory_add(OLD, "nonfoil", 1)
    inventory.inventory_add(NEW, "nonfoil", 1)
    slug = _deck()
    decks.deck_add_card(slug, OLD, "side", "nonfoil", 1, keep_exact=True)
    assert _cover(slug) == (2, 0)
    assert sum(r.buy_qty for r in construct.net_against_loose(construct.expand_slug(slug).needs)) == 0
    deck_edit.build(slug)
    assert _values(slug) == (12.0, 12.0, {OLD: 1, NEW: 1})
    assert sum(r.quantity for r in selectors.materialize(f"deck:{slug} owned")) == 2


def test_pinned_row_uses_up_its_copy_for_the_loose_one(ring):
    inventory.inventory_add(OLD, "nonfoil", 1)
    slug = _deck()
    decks.deck_add_card(slug, OLD, "side", "nonfoil", 1, keep_exact=True)
    assert _cover(slug) == (1, 1)
    assert sum(r.buy_qty for r in construct.net_against_loose(construct.expand_slug(slug).needs)) == 1


def test_owned_counts_a_card_on_two_printings_once(ring):
    inventory.inventory_add(OLD, "nonfoil", 1)
    inventory.inventory_add(CHEAP, "nonfoil", 1)
    slug = _deck(n=2)
    deck_edit.build(slug)
    assert len(selectors.materialize(f"deck:{slug}")) == 2
    assert [r.quantity for r in selectors.materialize(f"deck:{slug} owned")] == [2]


def test_summary_art_is_the_shown_printing(ring):
    slug = _deck()
    with db.connect() as c:
        c.execute("UPDATE cards SET image_uri = 'cheap.jpg' WHERE scryfall_id = ?", (CHEAP,))
        c.execute("UPDATE cards SET image_uri = NULL WHERE scryfall_id = ?", (OLD,))
    assert [d["image_uri"] for d in deck_view.deck_summaries() if d["slug"] == slug] == ["cheap.jpg"]


# ---------- copies that aren't play copies ----------

def test_gold_bordered_copies_never_fill_a_row(ring):
    inventory.inventory_add(GOLD, "nonfoil", 1)
    slug = _deck()
    assert deck_edit.build_plan(slug)["short"]
    assert [r.scryfall_id for r in selectors.materialize(f"deck:{slug} missing")] == [CHEAP]
    inventory.inventory_add(OLD, "nonfoil", 1)
    deck_edit.build(slug)
    assert _pledged(slug) == {(OLD, "nonfoil"): 1}


def test_pinned_gold_copy_leaves_the_real_ones_free(ring):
    inventory.inventory_add(GOLD, "nonfoil", 1)
    inventory.inventory_add(CHEAP, "nonfoil", 1)
    slug = _deck()
    decks.deck_add_card(slug, GOLD, "main", "nonfoil", 1, keep_exact=True)
    assert deck_edit.build_plan(slug)["short"] == [] and _cover(slug) == (2, 0)
    assert sum(r.buy_qty for r in construct.net_against_loose(construct.expand_slug(slug).needs)) == 0


def test_a_pledged_gold_copy_is_still_missing_a_real_one(ring):
    """A deck built before gold copies stopped counting."""
    inventory.inventory_add(GOLD, "nonfoil", 1)
    decks.deck_create("d", "D")
    decks.deck_add_card("d", GOLD, "main", "nonfoil", 2)
    decks.deck_assign_batch("d", [(GOLD, "nonfoil", 1)])
    for want in ("missing", "missing:nonfoil"):
        assert [(r.scryfall_id, r.quantity) for r in selectors.materialize(f"deck:d {want}")] == [(CHEAP, 2)], want


def test_suggested_printing_is_never_a_gold_copy(ring):
    inventory.inventory_add(GOLD, "nonfoil", 1)
    with db.connect() as c:
        oid = printing_policy.oracles(c, [OLD])[OLD]
    assert deck_edit.usable_printings([oid])[0] == {oid: CHEAP}


@pytest.mark.parametrize("odd", [{"set": "ocm1"}, {"set": "oc21"}, {"set": "30a"}, {"promo_types": ["thick"]}])
def test_display_cards_never_stand_in_or_set_a_floor(ring, seed_cards, make_card, odd):
    big = make_card(**{"id": "p-big", "name": "Ring", "collector_number": "9", "released_at": "2020-01-01",
                       "prices": {"usd": "0.05", "usd_foil": None}, **odd})
    seed_cards([big])
    assert not printing_policy.is_play_copy(big)
    with db.connect() as c:
        oid = c.execute("SELECT oracle_id FROM cards WHERE scryfall_id = ?", (OLD,)).fetchone()[0]
        assert printing_policy.picks(c, [OLD], "cheapest")[OLD].scryfall_id == CHEAP
    assert card_floor.local_floors([oid])[oid].usd == 1.0
    assert card_floor.printing_floors([OLD])[OLD].nonfoil.usd == 1.0
    assert sets.lowest_price_by_oracle([oid])[oid]["lowest_usd"] == 1.0


# ---------- picks ----------

def test_cheapest_can_be_a_foil_and_unpriced_never_wins(seed_cards, make_card):
    seed_cards([make_card(id=i, name="Orb", collector_number=n, finishes=["nonfoil", "foil"], prices={"usd": u, "usd_foil": f})
                for i, n, u, f in (("o1", "1", "2.00", "1.00"), ("o2", "2", None, None))])
    with db.connect() as c:
        assert printing_policy.picks(c, ["o2"], "cheapest")["o2"] == printing_policy.Pick("o1", "foil", 1.0)
    decks.deck_create("d", "D")
    decks.deck_add_card("d", "o2", "main", "nonfoil", 1)
    for want, finish in (("missing", "foil"), ("missing:foil", "foil"), ("missing:nonfoil", "nonfoil")):
        assert [(r.scryfall_id, r.finish) for r in selectors.materialize(f"deck:d {want}")] == [("o1", finish)], want


def test_generic_skips_newer_gold_and_treated_printings(ring, seed_cards, make_card):
    seed_cards([make_card(id=i, name="Ring", collector_number=n, released_at="2026-06-01", prices={"usd": "5.00"}, **kw)
                for i, n, kw in (("p-g2", "7", {"border_color": "gold"}), ("p-bl", "8", {"border_color": "borderless"}))])
    with db.connect() as c:
        assert printing_policy.picks(c, [OLD], "generic")[OLD].scryfall_id == NEW


# ---------- owned, missing, coverage ----------

def test_missing_and_owned_take_any_printing_unless_pinned(ring):
    inventory.inventory_add(NEW, "nonfoil", 1)
    slug = _deck()
    assert selectors.materialize(f"deck:{slug} missing") == []
    assert [r.quantity for r in selectors.materialize(f"deck:{slug} owned")] == [1]
    assert _cover(slug) == (1, 0)
    _pin(slug)
    assert [r.scryfall_id for r in selectors.materialize(f"deck:{slug} missing")] == [OLD]
    assert selectors.materialize(f"deck:{slug} owned") == []
    assert _cover(slug) == (0, 1)


def _cover(slug):
    row = {r["key"]: r for r in recipes.catalog()}[slug]
    return row["have"], row["short"]


def _pin(slug):
    deck_edit.save(slug, [DraftCard(OLD, "main", "nonfoil", 1, True)],
                   expected_version_id=decks.deck_get(slug).current_version_id)


@pytest.fixture(autouse=True)
def no_catalog(monkeypatch):
    monkeypatch.setattr(mtgjson, "_decklist_by_filename", lambda: {})


def test_allocate_exact_rows_claim_first():
    # (any printing, card, need, own printing's free copies), in list order
    assert printing_policy.allocate([(True, "o", 2, 0), (False, "o", 1, 1), (True, "o", 1, 0)], {"o": 2}) == [1, 1, 0]


# ---------- the choice survives ----------

def test_pin_and_policy_survive_versions_copies_and_repulls(ring, fake_scryfall, make_card):
    card = {"scryfall_id": OLD, "name": "Ring", "set": "tst", "collector_number": "1", "qty": 1, "board": "main", "finish": "nonfoil"}
    fake_scryfall(collection_found=[make_card(id=OLD, name="Ring", collector_number="1")])
    decksource.import_deck([card], slug="d", name="D", source="archidekt", source_deck_id="1")
    _pin("d")
    deck_edit.set_printing_policy("d", "generic")

    def state(slug):
        with db.connect() as c:
            return tuple(c.execute(
                "SELECT d.printing_policy, dc.keep_exact FROM decks d JOIN deck_cards dc "
                "ON dc.deck_version_id = d.current_version_id WHERE d.slug = ?", (slug,)).fetchone())

    decks.create_version("d", copy_from_current=True)
    assert state("d") == ("generic", 1)
    assert state(deck_edit.copy_recipe("d")) == ("generic", 1)
    decksource.import_deck([card], slug="d", name="D", source="archidekt", source_deck_id="1", force=True)
    assert state("d") == ("generic", 1)
    _deck("pre", source_precon_file_name="x")
    assert state(deck_edit.copy_recipe("pre"))[0] is None


# ---------- compose, CLI, API ----------

@pytest.mark.parametrize("foil_first, want", [(False, {(CHEAP, "nonfoil"): 1}), (True, {(NEW, "foil"): 1})])
def test_compose_takes_any_printing(ring, foil_first, want):
    inventory.inventory_add(NEW, "foil", 1)
    inventory.inventory_add(CHEAP, "nonfoil", 1)
    slug = _deck()
    assert decks.deck_compose_plan(slug, foil_first=foil_first)["shortfalls"] == []
    decks.deck_assign_from_composition(slug, foil_first=foil_first)
    assert _pledged(slug) == want


def test_cli_lists_a_built_decks_swap_and_needs_yes(ring):
    inventory.inventory_add(CHEAP, "nonfoil", 1)
    slug = _deck()
    deck_edit.build(slug)
    run = lambda *a: CliRunner().invoke(app, ["deck", "printings", slug, *a])  # noqa: E731
    r = run("exact")
    assert r.exit_code == 2 and "--yes" in r.stderr and "pull 1× Ring" in r.stderr and "leave short 1× Ring" in r.stderr
    assert _pledged(slug) == {(CHEAP, "nonfoil"): 1} and decks.deck_get(slug).printing_policy is None
    r = run("exact", "--yes", "--json")
    assert r.exit_code == 0 and json.loads(r.stdout)["swap"]["pull"][0]["scryfall_id"] == CHEAP
    assert _pledged(slug) == {}


def test_cli_asks_only_when_a_card_leaves_the_deck(ring):
    inventory.inventory_add(CHEAP, "nonfoil", 1)
    slug = _deck(n=2)
    deck_edit.build(slug, allow_shortfall=True)      # one copy short already
    run = lambda *a: CliRunner().invoke(app, ["deck", "printings", *a])  # noqa: E731
    assert run(slug, "cheapest").exit_code == 0
    assert run(slug, "generic").exit_code == 0
    assert _pledged(slug) == {(CHEAP, "nonfoil"): 1}
    r = run(_deck("pre", source_precon_file_name="x"), "cheapest")
    assert r.exit_code == 2 and "read-only" in r.stderr


def test_picks_api_counts_copies_across_printings(ring, seed_cards, make_card):
    seed_cards([make_card(id="tok", name="Goblin", layout="token", collector_number="90")])
    inventory.inventory_add(OLD, "nonfoil", 1)
    inventory.inventory_add(NEW, "nonfoil", 2)
    inventory.inventory_add(GOLD, "nonfoil", 4)
    slug = _deck()
    deck_edit.build(slug)
    with TestClient(create_app(serve_frontend=False)) as c:
        got = c.post("/api/cards/picks", json={"scryfall_ids": [OLD, "tok"], "policy": "cheapest"}).json()["picks"]
    assert list(got) == [OLD]
    assert (got[OLD]["printing"]["scryfall_id"], got[OLD]["owned"], got[OLD]["free"]) == (CHEAP, 3, 2)
