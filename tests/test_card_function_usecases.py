"""Card-function use cases: find_card / resolve_functions / search / similar /
commander_interest, and the function_{search,tag,similar,commander} scripts —
offline over the real-oracle-row fixture (tests/fixtures/card_functions)."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from magic_manager import card_functions as cf
from magic_manager import util

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = Path(__file__).parent / "fixtures" / "card_functions" / "corpus_sample.jsonl"


@pytest.fixture(scope="module")
def t() -> cf.Tagged:
    return cf.load_tagged(FIXTURE)


def _card(name: str, ci=(), mv=2.0, legal=True, rank=None, type_line="Creature") -> cf.Card:
    return cf.Card(oracle_id=f"oid-{name}", name=name, faces=((name, ""),), type_line=type_line,
                   keywords=(), color_identity=tuple(ci), mv=mv, commander_legal=legal,
                   edhrec_rank=rank, usd=None)


def _ev(fid: str, via: str = "") -> cf.Evidence:
    return cf.Evidence(fid, "sentence", "x", "", via)


# ------------------------------------------------------------------ find_card

def test_find_card_exact_any_case(t):
    assert cf.find_card("sun titan", t.cards).name == "Sun Titan"


def test_find_card_face_name_of_two_face_card(t):
    assert cf.find_card("Tergrid, God of Fright", t.cards).name.startswith("Tergrid, God of Fright //")


def test_find_card_unique_substring(t):
    assert cf.find_card("Graverobber", t.cards).name.startswith("Nezumi Graverobber")


def test_find_card_ambiguous_names_candidates(t):
    with pytest.raises(LookupError) as e:
        cf.find_card("Solemn", t.cards)
    assert "Solemn Doomguide" in str(e.value) and "Solemn Simulacrum" in str(e.value)


def test_find_card_missing(t):
    with pytest.raises(LookupError, match="no card named"):
        cf.find_card("Zzzzqx Nonexistent", t.cards)


# ------------------------------------------------------------------ resolve_functions

def test_resolve_functions(t):
    cat = t.catalog
    assert cf.resolve_functions(["dies.trigger.any", "dies.trigger", "dies.trigger.any"], cat) \
        == ["dies.trigger.any", "dies.trigger"]
    with pytest.raises(LookupError, match="family") as e:
        cf.resolve_functions(["dies"], cat)
    assert "dies.trigger" in str(e.value)
    with pytest.raises(LookupError, match="did you mean.*dies.trigger.any"):
        cf.resolve_functions(["dies.trigger.anyy"], cat)


# ------------------------------------------------------------------ parse_colors / Filters

def test_parse_colors():
    assert cf.parse_colors("wb") == frozenset("WB")
    assert cf.parse_colors("c") == frozenset()
    with pytest.raises(ValueError, match="X"):
        cf.parse_colors("wx")


def test_filters_allow_each_field():
    c = _card("A", ci="BG", mv=3, legal=True, type_line="Legendary Creature — Elf")
    assert cf.Filters().allows(c)
    assert cf.Filters(colors=frozenset("BGW")).allows(c)
    assert not cf.Filters(colors=frozenset("B")).allows(c)
    assert not cf.Filters(colors=frozenset()).allows(c)
    assert cf.Filters(colors=frozenset()).allows(_card("L"))
    assert not cf.Filters(commander_legal=True).allows(_card("B", legal=False))
    assert cf.Filters(mv_max=3).allows(c) and not cf.Filters(mv_max=2).allows(c)
    assert cf.Filters(type_contains="LEGENDARY").allows(c)
    assert not cf.Filters(type_contains="artifact").allows(c)


# ------------------------------------------------------------------ search

def test_search_all_vs_any_and_rank(t):
    a, b = "dies.trigger.any", "graveyard.leave.yours"
    both = cf.search([a, b], t.tags, t.by_oid)
    either = cf.search([a, b], t.tags, t.by_oid, match_all=False)
    assert both and len(either) > len(both)
    assert all(set(h.evidence) == {a, b} for h in both)
    assert {h.card.name for h in both} <= {h.card.name for h in either}
    assert "Syr Konrad, the Grim" in {h.card.name for h in both}
    ranks = [cf.rank_key(h.card) for h in either]
    assert ranks == sorted(ranks)


def test_search_filters_and_exclude(t):
    allh = cf.search(["graveyard.return.battlefield"], t.tags, t.by_oid)
    flt = cf.search(["graveyard.return.battlefield"], t.tags, t.by_oid,
                    cf.Filters(colors=frozenset("W"), commander_legal=True))
    assert flt and len(flt) < len(allh)
    assert all(set(h.card.color_identity) <= {"W"} and h.card.commander_legal for h in flt)
    skip = flt[0].card.oracle_id
    again = cf.search(["graveyard.return.battlefield"], t.tags, t.by_oid,
                      cf.Filters(colors=frozenset("W"), commander_legal=True), exclude=[skip])
    assert skip not in {h.card.oracle_id for h in again} and len(again) == len(flt) - 1


# ------------------------------------------------------------------ similar

def test_similar_on_fixture(t):
    target = cf.find_card("Syr Konrad, the Grim", t.cards)
    sims = cf.similar(target, t.tags, t.by_oid, t.catalog)
    assert sims and target.oracle_id not in {s.card.oracle_id for s in sims}
    scores = [s.score for s in sims]
    assert scores == sorted(scores, reverse=True)
    assert all(0 < x <= 1 for x in scores)
    high = cf.similar(target, t.tags, t.by_oid, t.catalog, min_score=0.5)
    assert len(high) < len(sims) and all(s.score >= 0.5 for s in high)


def test_similar_empty_for_untagged_card(t):
    untagged = next(c for c in t.cards if c.oracle_id not in t.tags)
    assert cf.similar(untagged, t.tags, t.by_oid, t.catalog) == []


def test_similar_leaf_beats_group_only():
    target = _card("Target")
    leaf, grp = _card("Leaf"), _card("Group")
    tags = {
        target.oracle_id: {"x.g.a": _ev("x.g.a"), "x.g": _ev("x.g", "x.g.a")},
        leaf.oracle_id: {"x.g.a": _ev("x.g.a"), "x.g": _ev("x.g", "x.g.a")},
        grp.oracle_id: {"x.g.b": _ev("x.g.b"), "x.g": _ev("x.g", "x.g.b")},
    }
    cards = {c.oracle_id: c for c in (target, leaf, grp)}
    out = cf.similar(target, tags, cards, cf.load_catalog())
    assert [s.card.name for s in out] == ["Leaf", "Group"]
    assert out[0].score == 1.0 and 0 < out[1].score < out[0].score
    assert out[0].shared == ("x.g.a",) and out[1].shared == () and out[1].only_target == ("x.g.a",)


# ------------------------------------------------------------------ commander_interest

def test_commander_interest_default_filters_and_same_sections(t):
    cmd = cf.find_card("Syr Konrad, the Grim", t.cards)
    res = cf.commander_interest(cmd, t.tags, t.by_oid, t.catalog)
    assert res.filters == cf.Filters(colors=frozenset("B"), commander_legal=True)
    same = {s.function for s in res.sections if s.relation == "same"}
    assert same == set(res.functions) == {
        "burn.damage.each", "burn.engine", "dies.trigger.any", "graveyard.leave.yours",
        "mill.each", "mill.matters.yours", "mill.matters.opponent"}
    for s in res.sections:
        assert cmd.oracle_id not in {h.card.oracle_id for h in s.hits}
        assert all(h.card.commander_legal and set(h.card.color_identity) <= {"B"} for h in s.hits)


def test_commander_interest_pair_edges_both_directions(t):
    cmd = cf.find_card("Syr Konrad, the Grim", t.cards)
    res = {s.function: s for s in cf.commander_interest(cmd, t.tags, t.by_oid, t.catalog).sections}
    # forward edge to a group (dies.trigger.any -> sacrifice.forces); reverse edge
    # from a member (sacrifice.forces.opponent lists dies.trigger.any)
    assert res["sacrifice.forces"].relation == "enabler"
    assert "dies.trigger.any" in res["sacrifice.forces"].because
    assert res["sacrifice.forces.opponent"].because
    # reverse edge: graveyard.return.battlefield pairs with graveyard.leave.yours
    assert "graveyard.leave.yours" in res["graveyard.return.battlefield"].because


def test_commander_interest_payoff_relation(t):
    cmd = cf.find_card("Squall, SeeD Mercenary", t.cards)
    res = {s.function: s for s in cf.commander_interest(cmd, t.tags, t.by_oid, t.catalog).sections}
    assert res["graveyard.leave.yours"].relation == "payoff"
    assert res["graveyard.return.battlefield"].relation == "same"


def test_commander_overlap_counts_group_and_member_once(t):
    cmd = cf.find_card("Syr Konrad, the Grim", t.cards)
    res = cf.commander_interest(cmd, t.tags, t.by_oid, t.catalog)
    assert res.overlap
    for card, fns in res.overlap:
        assert len(fns) > 1
        assert not any(g.startswith(f + ".") for f in fns for g in fns)
    counts = [len(f) for _, f in res.overlap]
    assert counts == sorted(counts, reverse=True)


def test_commander_without_function_has_no_sections(t):
    untagged = next(c for c in t.cards if c.oracle_id not in t.tags)
    res = cf.commander_interest(untagged, t.tags, t.by_oid, t.catalog)
    assert res.functions == () and res.sections == () and res.overlap == ()


# ------------------------------------------------------------------ scripts

def _script(name: str):
    sys.path.insert(0, str(ROOT / "scripts"))
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(autouse=True)
def _reports(tmp_path, monkeypatch):
    def out(type_, category):
        d = tmp_path / type_ / category
        d.mkdir(parents=True, exist_ok=True)
        return d
    monkeypatch.setattr(util, "output_dir", out)


def _run(name: str, capsys, *argv: str):
    code = _script(name).main([*argv, "--bulk", str(FIXTURE)])
    return code, capsys.readouterr()


def test_function_search_json(capsys, tmp_path):
    code, out = _run("function_search", capsys, "dies.trigger.any", "--ci", "b", "--json")
    d = json.loads(out.out)
    assert code == 0 and d["match"] == "all" and d["total"] == len(d["cards"]) > 0
    assert {"name", "evidence", "color_identity"} <= set(d["cards"][0])
    assert list((tmp_path / "card-functions" / "reports").glob("search-*.md"))
    assert list((tmp_path / "card-functions" / "reports").glob("search-*.json"))


def test_function_search_markdown_and_scryfall(capsys):
    code, out = _run("function_search", capsys, "dies.trigger.any", "graveyard.leave.yours",
                     "--any", "--limit", "3", "--scryfall")
    assert code == 0 and "## Cards by function: " in out.out and " or " in out.out.splitlines()[0]
    assert "https://scryfall.com/search?q=" in out.out and "Full report:" in out.out.splitlines()[-1]


def test_function_search_list_and_errors(capsys):
    code, out = _run("function_search", capsys, "--list", "--json")
    assert code == 0 and any(f["id"] == "dies.trigger.any" for f in json.loads(out.out)["functions"])
    assert _run("function_search", capsys)[0] == 2
    assert fc_run("function_search", "no.such.fn") == 2


def fc_run(name: str, *argv: str) -> int:
    mod = _script(name)
    fc = sys.modules["function_common"]
    return fc.run(lambda: mod.main([*argv, "--bulk", str(FIXTURE)]))


def test_function_tag(capsys):
    code, out = _run("function_tag", capsys, "Syr Konrad", "--json")
    d = json.loads(out.out)
    assert code == 0 and d["card"]["name"] == "Syr Konrad, the Grim"
    assert {f["id"] for f in d["functions"]} >= {"dies.trigger.any", "dies.trigger"}
    assert fc_run("function_tag", "Zzzzqx Nonexistent") == 2


def test_function_tag_no_function(capsys, t):
    name = next(c.name for c in t.cards if c.oracle_id not in t.tags)
    code, out = _run("function_tag", capsys, name)
    assert code == 0 and "No catalogued function" in out.out


def test_function_similar(capsys):
    code, out = _run("function_similar", capsys, "Syr Konrad", "--limit", "5", "--json")
    d = json.loads(out.out)
    assert code == 0 and d["total"] >= len(d["similar"]) > 0
    assert {"score", "shared", "only_target"} <= set(d["similar"][0])
    assert fc_run("function_similar", "Zzzzqx Nonexistent") == 2


def test_function_commander(capsys):
    code, out = _run("function_commander", capsys, "Syr Konrad", "--per-function", "3", "--json")
    d = json.loads(out.out)
    assert code == 0 and d["sections"] and d["overlap"] and d["filters"]["commander_legal"]
    assert {"function", "relation", "because", "total", "cards"} <= set(d["sections"][0])
    code, out = _run("function_commander", capsys, "Syr Konrad", "--per-function", "3")
    assert "### In several sections" in out.out and "Same as the commander" in out.out
    assert fc_run("function_commander", "Zzzzqx Nonexistent") == 2


# ------------------------------------------------------------------ CLI

def test_functions_cli_lists_subcommands():
    from magic_manager.cli import app
    res = CliRunner().invoke(app, ["functions", "--help"])
    assert res.exit_code == 0
    for sub in ("list", "tag", "search", "similar", "commander", "mine", "coverage", "drift"):
        assert sub in res.output


def _multi(name, faces=None):
    faces = faces or [name]
    return cf.Card(f"oid-{name}", name, tuple((f, "") for f in faces), "Sorcery", (), (), 1.0,
                   True, None, None)


def test_a_full_name_beats_another_cards_face():
    omen = _multi("Eiganjo Dynastorian // Replenish", ["Eiganjo Dynastorian", "Replenish"])
    real = _multi("Replenish")
    for order in ([omen, real], [real, omen]):
        assert cf.find_card("replenish", order) is real
        assert cf.by_name(order)["replenish"] is real


def test_a_face_shared_by_several_cards_is_refused():
    cards = [_multi("Start // Fire", ["Start", "Fire"]), _multi("Fire // Ice", ["Fire", "Ice"])]
    with pytest.raises(LookupError, match="face of several cards"):
        cf.find_card("Fire", cards)
    assert cf.find_card("ice", cards).name == "Fire // Ice"
    with pytest.raises(LookupError):
        cf.find_card("  ", cards)


def test_overlap_counts_an_implied_function_once(t):
    # an each-player edict also tags forces.opponent (implies): one fact, one count
    cat = t.catalog
    edicts = [o for o, tags in t.tags.items() if "sacrifice.forces.each_player" in tags
              and tags.get("sacrifice.forces.opponent") and tags["sacrifice.forces.opponent"].via]
    assert edicts, "fixture needs an each-player edict"
    fs = ("sacrifice.forces.each_player", "sacrifice.forces.opponent", "sacrifice.forces")
    kept = tuple(f for f in fs if not any(f in cat.implied(g) for g in fs if g != f))
    assert kept == ("sacrifice.forces.each_player",)
    commander = next(c for c in t.cards if c.name.startswith("Syr Konrad"))
    ci = cf.commander_interest(commander, t.tags, t.by_oid, cat)
    for card, functions in ci.overlap:
        assert not any(f in cat.implied(g) for f in functions for g in functions if g != f), card.name


def test_negative_row_counts_are_refused():
    import argparse as _ap
    _script("function_search")
    fc = sys.modules["function_common"]
    assert fc.count("0") == 0
    with pytest.raises(_ap.ArgumentTypeError):
        fc.count("-1")
