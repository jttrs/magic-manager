"""One rule for which printings a family includes (family_prints), and the guard that
keeps Collection, checklists and missing lists on it. Offline: a small family holding
one printing of every kind the surfaces used to disagree on."""
from __future__ import annotations

import re

import openpyxl
import pytest

from magic_manager import collection_prefs as cp, collection_view, config, db, family_prints, missing, selectors, sets

SETS = [
    {"code": "tla", "parent_set_code": None, "name": "Main", "set_type": "expansion"},
    {"code": "ptla", "parent_set_code": "tla", "name": "Promos", "set_type": "promo"},
    {"code": "bon", "parent_set_code": "tla", "name": "Bonus", "set_type": "draft_innovation"},
    {"code": "oth", "parent_set_code": "tla", "name": "Other", "set_type": "draft_innovation"},
    {"code": "wht", "parent_set_code": "tla", "name": "White", "set_type": "expansion"},
    {"code": "ttla", "parent_set_code": "tla", "name": "Tokens", "set_type": "token"},
]
# id: (set, number, belongs, extra fields). Everything is a rare, so all of it that
# belongs is also worth listing as missing (bar the surge foil).
PRINTS = {
    "plain": ("tla", "1", True, {}),
    "scene": ("tla", "50", True, {"promo_types": ["prerelease", "datestamped"]}),   # a configured scene panel
    "tagged": ("tla", "60", True, {"promo_types": ["prerelease"]}),
    "altart": ("tla", "61", True, {"promo_types": ["promopack"], "frame_effects": ["inverted"]}),
    "surge": ("tla", "62", True, {"promo_types": ["surgefoil", "boosterfun"], "finishes": ["foil"], "full_art": True}),
    "surge_nf": ("tla", "63", True, {"promo_types": ["surgefoil"]}),
    "bonus": ("bon", "1", True, {}),
    "numbered_b": ("tla", "70b", True, {}),
    "white_set": ("wht", "1", True, {"border_color": "white"}),    # an old core set: white is its normal border
    "white_stray": ("tla", "82", False, {"border_color": "white"}),
    "other": ("oth", "1", False, {}),
    "meld": ("tla", "71b", False, {"layout": "meld"}),
    "datestamp": ("ptla", "1s", False, {"promo_types": ["prerelease", "datestamped"]}),
    "pack": ("ptla", "1p", False, {"promo_types": ["promopack", "stamped"]}),
    "digital": ("tla", "A-1", False, {"security_stamp": "arena"}),
    "serial": ("tla", "1z", False, {"promo_types": ["serialized"]}),
    "hardrule": ("tla", "80", False, {"promo_types": ["gilded"]}),
    "japan": ("tla", "81", False, {"promo_types": ["japanshowcase"], "frame_effects": ["showcase"], "finishes": ["foil"]}),
    "token": ("ttla", "1", False, {"layout": "token", "type_line": "Token Creature"}),
}
BELONGS = {k for k, v in PRINTS.items() if v[2]}


@pytest.fixture
def fam(tmp_db, seed_cards, make_card, monkeypatch):
    import magic_manager.scryfall as scry
    monkeypatch.setattr(scry, "all_sets", lambda: list(SETS))
    monkeypatch.setattr(sets, "FAMILY_EXTRA_SETS", {"tla": frozenset({"bon"})})
    monkeypatch.setattr(selectors, "FAMILY_SCENES", {"tla": [
        {"name": "S", "artist": "A", "set": "tla", "cn_lo": 50, "cn_hi": 50}]})
    monkeypatch.setattr(selectors, "FAMILY_UNOBTAINABLE_RULES", {"tla": [
        {"promo_types_any_of": frozenset({"gilded"})}]})
    seed_cards([make_card(id=k, name=f"Card {k}", set=s, collector_number=cn, **extra)
                for k, (s, cn, _b, extra) in PRINTS.items()])


def _own(sid, finish="foil"):
    with db.connect() as conn:
        conn.execute("INSERT INTO inventory (scryfall_id,finish,quantity,acquired_at) VALUES (?,?,1,'2025-01-01')",
                     (sid, finish))


def _collection():
    return {c.scryfall_id: c for c in collection_view.family_cards("tla").cards}


def _checklist(tmp_path, codes=None, **kw):
    """What a checklist lists; the two writers must agree."""
    codes = codes or sets.resolve("tla").filtered_codes()
    kw = {"anchor_code": "tla", "include_variants": None, "prepopulate_from_inventory": False, **kw}
    sets.write_master_list_md(codes, tmp_path / "c.md", **kw)
    sets.write_master_list_xlsx(codes, tmp_path / "c.xlsx", **kw)
    md = set(re.findall(r"^- \((\S+)\) (\S+) \[N:", (tmp_path / "c.md").read_text(), re.M))
    known = {(s.upper(), cn): k for k, (s, cn, *_r) in PRINTS.items()}
    xlsx = {(str(r[0]).upper(), str(r[1])) for ws in openpyxl.load_workbook(tmp_path / "c.xlsx")
            for r in ws.iter_rows(max_col=2, values_only=True)} & set(known)
    assert {known[(s.upper(), cn)] for s, cn in md} == {known[k] for k in xlsx}
    return {known[k] for k in xlsx}


def _missing(**kw):
    return {r.scryfall_id for r in missing.missing_printings("tla", **kw)}


# ---------- the drift guard ----------

def test_the_three_surfaces_agree(fam, tmp_path):
    """Collection == checklist; missing lists are a subset, with exactly the
    differences family_prints' docstring gives a reason for."""
    assert set(_collection()) == BELONGS
    assert _checklist(tmp_path) == BELONGS
    assert _missing() == (BELONGS - {"surge"}) | {"japan"}


@pytest.mark.parametrize("change", [
    lambda: cp.update("variant_prints", "show"),
    lambda: cp.set_variant_kind("japan_showcase", "show"),
    lambda: cp.set_variant_kind("promo_pack", "show"),
    lambda: cp.set_variant_kind("serialized", "show"),
    lambda: cp.update("set_types", ["expansion"]),
    lambda: (cp.update("by_family", "on"), cp.set_family_all("tla", "count")),
])
def test_a_what_counts_setting_moves_them_together(fam, tmp_path, change):
    change()
    cards = _collection()
    assert _checklist(tmp_path) == set(cards)
    never = {k for k, c in cards.items() if c.never_missing} | {"serial"}   # both written exceptions
    assert _missing() - {"japan"} == set(cards) - never - {"japan"}


# ---------- the written differences ----------

def test_collection_shows_what_you_own_whatever_the_rules(fam):
    for sid in ("datestamp", "hardrule", "japan", "other"):
        _own(sid)
    assert set(_collection()) == BELONGS | {"datestamp", "hardrule", "japan", "other"}


def test_modify_checklist_keeps_owned_rows_add_does_not(fam, tmp_path):
    """A modify sheet edits the counts you have: dropping an owned row would let
    --zero-untouched zero a printing the sheet never showed."""
    _own("hardrule")
    assert "hardrule" not in _checklist(tmp_path)
    assert "hardrule" in _checklist(tmp_path, prepopulate_from_inventory=True)


def test_checklist_honours_sets_the_caller_named(fam, tmp_path):
    assert _checklist(tmp_path, codes=["oth"]) == {"other"}


def test_hidden_japan_showcase_leaves_missing_lists_too(fam):
    cp.set_variant_kind("japan_showcase", "hide")
    assert "japan" not in _missing()


@pytest.mark.parametrize("treatment_class", ["preferred", "collectible-alt", "alt", "any-alt"])
def test_serialized_is_never_missing_even_when_shown(fam, treatment_class):
    cp.set_variant_kind("serialized", "show")
    assert "serial" in _collection()
    assert "serial" not in _missing(treatment_class=treatment_class)


def test_hiding_white_border_hides_white_bordered_sets_too(fam, tmp_path):
    cp.set_variant_kind("white_border", "hide")
    assert "white_set" not in _collection() and "white_set" not in _missing()
    assert "white_set" not in _checklist(tmp_path)


def test_meld_back_with_unknown_layout_is_still_dropped(fam):
    with db.connect() as conn:
        conn.execute("UPDATE cards SET layout = NULL WHERE scryfall_id = 'meld'")
    assert "meld" not in _collection() and "meld" not in _missing()


def test_extra_sets_count_when_a_member_set_is_the_anchor(fam):
    assert "bon" in sets.resolve("ptla").filtered_codes()


def test_datestamped_setting_still_reaches_missing_lists(fam):
    assert "datestamp" not in _missing()
    cp.update("datestamped", "show")
    assert "datestamp" in _missing()


# ---------- surge foils ----------

def test_surge_foil_only_is_never_a_gap(fam):
    fc = collection_view.family_cards("tla")
    cards = {c.scryfall_id: c for c in fc.cards}
    assert {k for k, c in cards.items() if c.never_missing} == {"surge"}   # surge_nf counts via its nonfoil
    assert fc.summary.missing_printings == len(cards) - 1
    assert "surge" not in _missing() and "surge_nf" in _missing()


def test_surge_foil_chase_tier_is_no_gap_either(fam, monkeypatch):
    rule = {"promo_types_any_of": frozenset({"surgefoil"}), "tier": "chase"}
    monkeypatch.setattr(selectors, "FAMILY_UNOBTAINABLE_RULES", {"tla": [rule]})
    assert "surge" not in _missing(chase="only") and "surge" not in _missing(chase="include")
    cp.update("by_family", "on")                                   # an explicit Count brings it back
    cp.set_family_rule("tla", config.rule_id(rule), "count")
    assert "surge" in _missing()


def test_asking_for_chase_lists_the_whole_tier(fam, monkeypatch, seed_cards, make_card):
    """DFT's First Place foils are a yellow-bordered chase tier: the variant setting
    keeps them out of the normal list, not out of an explicit chase request."""
    seed_cards([make_card(id="podium", name="Podium", set="tla", collector_number="90",
                          border_color="yellow", promo_types=["firstplacefoil"], finishes=["foil"])])
    monkeypatch.setattr(selectors, "FAMILY_UNOBTAINABLE_RULES", {"tla": [
        {"promo_types_any_of": frozenset({"firstplacefoil"}), "tier": "chase"}]})
    assert _missing(chase="only") == {"podium"}
    assert "podium" in _missing(chase="include")
    assert "podium" not in _missing()


# ---------- config ----------

def test_shipped_extra_sets_and_foils():
    assert config.family_extra_sets()["mh3"] == {"h2r"}
    assert family_prints.NEVER_MISSING_FOILS == {"surgefoil"}
