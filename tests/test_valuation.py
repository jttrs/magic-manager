"""Tests for valuation.py — the unified 4-column producers.

Offline: monkeypatch the engine functions the producers orchestrate
(sealed.*, construct.*, sld.*, mtgjson.*, sets.ensure_priced) so no network/DB
runs. Verifies the 4-column mapping, the booster-only branch, the sealed floor
pass, the SLD sealed-market resolver (incl. edition selection + provider
fallthrough), and finish handling.
"""

import pytest

from magic_manager import sealed, valuation


# ---------- helpers ----------

class _Totals:
    def __init__(self, whole, intrinsic, coverage=1.0):
        self.market_whole = whole
        self.market_sum_of_parts = None
        self.intrinsic = intrinsic
        self.coverage = coverage
        self.diagnostics = []


class _Need:
    def __init__(self, sid, finish, qty, unit):
        self.scryfall_id = sid
        self.finish = finish
        self.qty = qty
        self.unit_usd = unit


class _NetRow:
    def __init__(self, sid, finish, need_qty, unit):
        self.scryfall_id = sid
        self.finish = finish
        self.need_qty = need_qty
        self.unit_usd = unit


class _Exp:
    def __init__(self, needs, packs_skipped=None):
        self.needs = needs
        self.packs_skipped = packs_skipped or []
        self.sealed_market = None
        self.diagnostics = []


class _Provider:
    """Prices by tcgplayer_product_id from a dict; records last_source."""
    name = "stub"
    def __init__(self, by_pid):
        self.by_pid = by_pid
        self.last_source = None
    def price(self, meta):
        v = self.by_pid.get(meta.get("tcgplayer_product_id"))
        self.last_source = "stub" if v is not None else None
        return v


# ---------- value_sealed_product ----------

def _patch_sealed(monkeypatch, *, market_whole, needs, packs=None, intrinsic=0.0,
                  oracle_map=None, floors=None, tree=None):
    from magic_manager import construct, sets
    monkeypatch.setattr(sealed, "identify_product", lambda c, s: {"name": "AFR Display", "uuid": "u"})
    monkeypatch.setattr(sealed, "build_product_tree",
                        lambda *a, **k: tree or type("N", (), {"name": "AFR Display"})())
    monkeypatch.setattr(sealed, "referenced_set_codes", lambda node: {"afc"})
    monkeypatch.setattr(sealed, "aggregate", lambda node: _Totals(market_whole, intrinsic))
    monkeypatch.setattr(sealed, "make_market_provider", lambda mode: _Provider({}))
    monkeypatch.setattr(sets, "ensure_priced", lambda *a, **k: {})
    monkeypatch.setattr(construct, "expand_sealed", lambda *a, **k: _Exp(needs, packs))
    monkeypatch.setattr(construct, "net_against_loose",
                        lambda ns: [_NetRow(n.scryfall_id, n.finish, n.qty, n.unit_usd) for n in ns])
    # floor pass: map scryfall_id → oracle_id, then oracle_id → (nf, foil) floors
    monkeypatch.setattr(valuation, "_oracle_ids_for", lambda sids: (oracle_map or {}))
    from magic_manager import sld
    monkeypatch.setattr(sld, "card_floors_many", lambda oids: (floors or {}))


def test_value_sealed_product_four_columns(monkeypatch):
    needs = [_Need("s1", "nonfoil", 1, 10.0), _Need("s2", "nonfoil", 2, 5.0)]  # exact = 10 + 2*5 = 20
    _patch_sealed(monkeypatch, market_whole=399.95, needs=needs,
                  oracle_map={"s1": "o1", "s2": "o2"},
                  floors={"o1": (7.0, None), "o2": (3.0, None)})  # floor = 7 + 2*3 = 13
    pv = valuation.value_sealed_product("afc", "Display", listing=434.99, market="stub")
    assert pv.kind == "sealed"
    assert pv.listing == 434.99
    assert pv.sealed_market == 399.95
    assert pv.exact_singles == pytest.approx(20.0)
    assert pv.floor_singles == pytest.approx(13.0)
    assert not pv.booster_only


def test_value_sealed_product_booster_only(monkeypatch):
    # No fixed needs + a skipped random pack → booster_only, EV from intrinsic.
    _patch_sealed(monkeypatch, market_whole=95.0, needs=[], packs=["M15 draft booster"],
                  intrinsic=88.4)
    pv = valuation.value_sealed_product("m15", "booster box", listing=100.0, market="stub")
    assert pv.booster_only
    assert pv.exact_singles == pytest.approx(88.4) and pv.floor_singles == pytest.approx(88.4)
    assert "booster" in pv.note.lower()


def test_value_sealed_product_mixed_container_adds_pack_ev(monkeypatch):
    # A Bundle = fixed lands/cards (construct-expandable) PLUS random boosters
    # (packs_skipped). Cols 3/4 must ADD the boosters' EV to the fixed-singles
    # sum — otherwise a bundle looks card-poor. Regression for the dropped-EV bug.
    needs = [_Need("s1", "nonfoil", 1, 8.0)]  # fixed cards exact = 8, floor = 2
    # A real tree with two priced pack nodes: 9× play (EV 5.0) + 1× collector (EV 20.0)
    # → pack_ev_total = 9*5 + 20 = 65.0
    play = sealed.ProductNode(name="Play Booster", set_code="spm", kind="pack",
                              count=9, intrinsic_usd=5.0)
    coll = sealed.ProductNode(name="Collector Booster", set_code="spm", kind="pack",
                              count=1, intrinsic_usd=20.0)
    root = sealed.ProductNode(name="Gift Bundle", set_code="spm", kind="sealed",
                              count=1, children=[play, coll])
    _patch_sealed(monkeypatch, market_whole=95.0, needs=needs,
                  packs=["SPM play booster", "SPM collector booster"], intrinsic=73.0,
                  oracle_map={"s1": "o1"}, floors={"o1": (2.0, None)}, tree=root)
    pv = valuation.value_sealed_product("spm", "Gift Bundle", listing=None, market="stub")
    assert not pv.booster_only
    assert pv.exact_singles == pytest.approx(8.0 + 65.0)   # fixed + pack EV
    assert pv.floor_singles == pytest.approx(2.0 + 65.0)   # floor + pack EV
    assert any("random-booster EV" in d for d in pv.diagnostics)


def test_value_sealed_product_foil_floor(monkeypatch):
    needs = [_Need("s1", "foil", 1, 12.0)]
    _patch_sealed(monkeypatch, market_whole=50.0, needs=needs,
                  oracle_map={"s1": "o1"}, floors={"o1": (2.0, 9.0)})  # foil floor = 9
    pv = valuation.value_sealed_product("x", "y", listing=None, market="stub")
    assert pv.floor_singles == pytest.approx(9.0)   # used foil floor for a foil need


def test_floor_never_exceeds_the_exact_printing(monkeypatch):
    # The live floor search and the local exact price are read at different
    # times. A single-printing card whose price rose since the last sync came back
    # with a floor ABOVE its exact price (FIN Camp Comrades: floor $110 > exact
    # $107). The product's own printing is one of the card's printings, so cap.
    needs = [_Need("s1", "foil", 1, 8.45), _Need("s2", "nonfoil", 2, 3.0), _Need("s3", "nonfoil", 1, 4.0)]
    _patch_sealed(monkeypatch, market_whole=50.0, needs=needs,
                  oracle_map={"s1": "o1", "s2": "o2", "s3": "o3"},
                  floors={"o1": (1.0, 9.31), "o2": (1.5, None)})   # o3: no floor found
    pv = valuation.value_sealed_product("fic", "Scene Box", listing=None, market="stub")
    assert pv.exact_singles == pytest.approx(8.45 + 6.0 + 4.0)
    assert pv.floor_singles == pytest.approx(8.45 + 3.0 + 4.0)   # capped · cheaper elsewhere · exact fallback
    assert pv.floor_singles <= pv.exact_singles


def test_unpriced_exact_printings_are_reported_not_hidden(monkeypatch):
    # A Collector's Edition deck: foil versions Scryfall has no foil price for.
    # Unknown is not $0 — count them and say so.
    needs = [_Need("s1", "foil", 1, 5.0), _Need("s2", "foil", 3, None)]
    _patch_sealed(monkeypatch, market_whole=300.0, needs=needs,
                  oracle_map={"s1": "o1", "s2": "o2"}, floors={"o1": (1.0, 4.0), "o2": (1.0, 6.0)})
    pv = valuation.value_sealed_product("fic", "CE deck", listing=None, market="stub")
    assert pv.exact_singles == pytest.approx(5.0)
    assert (pv.unpriced_cards, pv.total_cards) == (3, 4)
    assert any("3 of 4 cards have no price" in d for d in pv.diagnostics)


# ---------- sld_sealed_market ----------

def _patch_sld_market(monkeypatch, products, provider):
    from magic_manager import mtgjson
    monkeypatch.setattr(mtgjson, "sealed_products", lambda code: products)
    monkeypatch.setattr(mtgjson, "set_file", lambda code: {"tcgplayerGroupId": 2576})
    monkeypatch.setattr(sealed, "_market_meta",
                        lambda p, sd: {"tcgplayer_product_id": (p.get("identifiers") or {}).get("tcgplayerProductId")})
    monkeypatch.setattr(sealed, "make_market_provider", lambda mode: provider)


def test_sld_sealed_market_punctuation_and_base(monkeypatch):
    # drop name has a comma; product name doesn't — must still match. Base edition.
    products = [
        {"name": "Secret Lair Drop Far Out Man",
         "identifiers": {"tcgplayerProductId": 258487}},
        {"name": "Secret Lair Drop Far Out Man Foil Edition",
         "identifiers": {"tcgplayerProductId": 258488}},
    ]
    _patch_sld_market(monkeypatch, products, _Provider({258487: 45.87, 258488: 79.97}))
    price, source = valuation.sld_sealed_market("Far Out, Man", "auto", market="stub")
    assert price == 45.87 and source == "stub"       # base (non-foil) picked


def test_sld_sealed_market_foil_edition(monkeypatch):
    products = [
        {"name": "Secret Lair Drop Far Out Man", "identifiers": {"tcgplayerProductId": 258487}},
        {"name": "Secret Lair Drop Far Out Man Foil Edition", "identifiers": {"tcgplayerProductId": 258488}},
    ]
    _patch_sld_market(monkeypatch, products, _Provider({258487: 45.87, 258488: 79.97}))
    price, _ = valuation.sld_sealed_market("Far Out, Man", "foil", market="stub")
    assert price == 79.97                            # foil edition picked


def test_sld_sealed_market_prefix_sibling_not_fused(monkeypatch):
    # Regression: the drop "City Styles" must NOT match the DISTINCT drop
    # "City Styles 2 Dressed to Kill" — loose containment fused them and the foil
    # picker grabbed the sibling's Rainbow Foil ($120), mispricing this drop. The
    # tiered exact>suffix>containment match isolates the exact-core products.
    products = [
        {"name": "Secret Lair Drop City Styles",
         "identifiers": {"tcgplayerProductId": 480469}},
        {"name": "Secret Lair Drop City Styles Foil",
         "identifiers": {"tcgplayerProductId": 480467}},
        {"name": "Secret Lair Drop City Styles 2 Dressed to Kill",
         "identifiers": {"tcgplayerProductId": 618103}},
        {"name": "Secret Lair Drop City Styles 2 Dressed to Kill Rainbow Foil",
         "identifiers": {"tcgplayerProductId": 618102}},
    ]
    _patch_sld_market(monkeypatch, products,
                      _Provider({480469: 246.23, 480467: 321.64,
                                 618103: 90.0, 618102: 120.15}))
    # foil edition of "City Styles" → the City Styles Foil SKU (480467 = 321.64),
    # NEVER the City Styles 2 Rainbow Foil sibling (618102 = 120.15).
    assert valuation.sld_sealed_market("City Styles", "foil", market="stub")[0] == 321.64
    assert valuation.sld_sealed_market("City Styles", "auto", market="stub")[0] == 246.23
    # The longer sibling still resolves to ITS own products (exact-core on it).
    assert valuation.sld_sealed_market(
        "City Styles 2: Dressed to Kill", "foil", market="stub")[0] == 120.15


def test_sld_sealed_market_no_match_returns_none(monkeypatch):
    _patch_sld_market(monkeypatch, [{"name": "Secret Lair Drop Something Else",
                                     "identifiers": {"tcgplayerProductId": 1}}],
                      _Provider({1: 5.0}))
    price, source = valuation.sld_sealed_market("Far Out, Man", "auto", market="stub")
    assert price is None and source is None


# ---------- value_sld_drop ----------

def test_value_sld_drop_maps_columns(monkeypatch):
    from magic_manager import sld
    monkeypatch.setattr(sld, "identify_drop", lambda s: {"name": "Far Out, Man"})
    monkeypatch.setattr(sld, "value_drop", lambda drop, **k: type("V", (), {
        "name": "Far Out, Man", "nonfoil_total": 61.44, "foil_total": 79.43,
        "nf_floor_total": 23.45, "foil_floor_total": 28.23})())
    monkeypatch.setattr(valuation, "sld_sealed_market", lambda name, ed, **k: (45.87, "tcgcsv"))
    # nonfoil (auto)
    pv = valuation.value_sld_drop("far out", listing=45.0, market="stub", edition="auto")
    assert pv.kind == "sld" and pv.finish == "nonfoil"
    assert pv.sealed_market == 45.87 and pv.exact_singles == 61.44 and pv.floor_singles == 23.45
    # foil edition → uses foil totals
    pv2 = valuation.value_sld_drop("far out", listing=45.0, market="stub", edition="foil")
    assert pv2.finish == "foil"
    assert pv2.exact_singles == 79.43 and pv2.floor_singles == 28.23


# ---------- sanity guard: container-size mismatch ----------

def _pv(*, listing, sealed_market, exact_singles, booster_only=False):
    return sealed.ProductValuation(
        label="x", kind="sealed", listing=listing, sealed_market=sealed_market,
        exact_singles=exact_singles, floor_singles=None, booster_only=booster_only)


def test_container_mismatch_fires_on_high_singles_no_market():
    # Duel Decks trap: singles ($220) ≫ listing ($29.99) AND no market comp.
    w = valuation.container_mismatch_warning(
        _pv(listing=29.99, sealed_market=None, exact_singles=220.0))
    assert w is not None and "larger container" in w and "7.3×" in w


def test_container_mismatch_silent_when_market_present():
    # A market comp means the size resolved fine — not a mismatch, just a deal.
    assert valuation.container_mismatch_warning(
        _pv(listing=29.99, sealed_market=26.89, exact_singles=220.0)) is None


def test_container_mismatch_silent_on_modest_ratio():
    # Singles only ~2× the listing → a normal good deal, below the 3× threshold.
    assert valuation.container_mismatch_warning(
        _pv(listing=30.0, sealed_market=None, exact_singles=60.0)) is None


def test_container_mismatch_exempts_booster_only():
    # Booster-only cols 3/4 are EV, not a fixed-singles sum — never flagged.
    assert valuation.container_mismatch_warning(
        _pv(listing=10.0, sealed_market=None, exact_singles=999.0,
            booster_only=True)) is None


def test_container_mismatch_needs_a_listing():
    assert valuation.container_mismatch_warning(
        _pv(listing=None, sealed_market=None, exact_singles=220.0)) is None


# ---------- regression: the real-name matching bugs behind blank cells ----------

def test_sld_sealed_market_marvels_storm_x_scaffold_apostrophe(monkeypatch):
    # Drop "Marvel's Storm" vs product "… Secret Lair x Marvels Storm": the x
    # scaffold + apostrophe broke the old whole-string match.
    products = [
        {"name": "Secret Lair Drop Secret Lair x Marvels Storm",
         "identifiers": {"tcgplayerProductId": 111}},
        {"name": "Secret Lair Drop Secret Lair x Marvels Storm Rainbow Foil",
         "identifiers": {"tcgplayerProductId": 112}},
    ]
    _patch_sld_market(monkeypatch, products, _Provider({111: 90.0, 112: 96.98}))
    assert valuation.sld_sealed_market("Marvel's Storm", "foil", market="stub")[0] == 96.98
    assert valuation.sld_sealed_market("Marvel's Storm", "auto", market="stub")[0] == 90.0


def test_sld_sealed_product_same_name_drops_settled_by_release_date(monkeypatch):
    # "Marvel's Deadpool" (2025) is contained in both products; the 2026 one is listed first.
    from magic_manager import mtgjson, sld
    products = [
        {"name": "Secret Lair Drop Marvel's Deadpool I Fixed It (You're Welcome)", "releaseDate": "2026-04-06"},
        {"name": "Secret Lair Drop Marvel's Deadpool I Fixed It (You're Welcome) Foil", "releaseDate": "2026-04-06"},
        {"name": "Secret Lair Drop Secret Lair x Marvel's Deadpool April Pools Day", "releaseDate": "2025-04-02"},
        {"name": "Secret Lair Drop Secret Lair x Marvel's Deadpool April Pools Day Rainbow Foil", "releaseDate": "2025-04-02"},
    ]
    monkeypatch.setattr(mtgjson, "sealed_products", lambda code: products)
    monkeypatch.setattr(sld, "all_drops", lambda: {"d": {"name": "Marvel's Deadpool", "release_date": "2025-04-02"}})
    assert valuation.sld_sealed_product("Marvel's Deadpool", "nonfoil") is products[2]
    assert valuation.sld_sealed_product("Marvel's Deadpool", "foil", strict=True) is products[3]
    monkeypatch.setattr(sld, "all_drops", dict)                # unknown drop: the first match, as before
    assert valuation.sld_sealed_product("Marvel's Deadpool", "foil") is products[1]


def test_sld_sealed_market_beholder_amp_and(monkeypatch):
    # "Dungeons & Dragons" (drop) vs "Dungeons and Dragons" (product).
    products = [
        {"name": "Secret Lair Drop Secret Lair x Dungeons and Dragons Death is in the Eyes of the Beholder I",
         "identifiers": {"tcgplayerProductId": 201}},
        {"name": "Secret Lair Drop Secret Lair x Dungeons and Dragons Death is in the Eyes of the Beholder I Rainbow Foil",
         "identifiers": {"tcgplayerProductId": 202}},
    ]
    _patch_sld_market(monkeypatch, products, _Provider({201: 49.99, 202: 55.0}))
    price, _ = valuation.sld_sealed_market(
        "Dungeons & Dragons: Death is in the Eyes of the Beholder I", "foil", market="stub")
    assert price == 55.0


def test_value_sld_drop_foil_fallback_to_nonfoil(monkeypatch):
    # Foil edition, but the cards are only priced nonfoil (usd_foil null → foil
    # totals are 0). Must fall back to the nonfoil sum, not blank it.
    from magic_manager import sld
    monkeypatch.setattr(sld, "identify_drop", lambda s: {"name": "Featuring: Julie Bell"})
    monkeypatch.setattr(sld, "value_drop", lambda drop, **k: type("V", (), {
        "name": "Featuring: Julie Bell", "nonfoil_total": 59.65, "foil_total": 0.0,
        "nf_floor_total": 41.16, "foil_floor_total": 0.0})())
    monkeypatch.setattr(valuation, "sld_sealed_market", lambda name, ed, **k: (44.99, "stub"))
    pv = valuation.value_sld_drop("julie bell", market="stub", edition="foil")
    assert pv.exact_singles == 59.65          # fell back to nonfoil, not $0/blank
    assert pv.floor_singles == 41.16
    # finish reflects the EDITION being valued (foil product), not the price basis;
    # the nonfoil-pricing fallback is disclosed in diagnostics, not by relabeling.
    assert pv.finish == "foil"
    assert any("nonfoil" in d for d in pv.diagnostics)   # transparency diagnostic
