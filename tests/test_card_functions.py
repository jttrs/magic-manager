"""Card-function catalog: catalog validation, text normalization, tagging, the
golden examples, mining, coverage and the Scryfall parity check — all offline
over real ``oracle_cards`` rows (tests/fixtures/card_functions, rebuilt by
``scripts/function_fixture.py``)."""
from __future__ import annotations

import gzip
import json
import re
from pathlib import Path

import pytest

from magic_manager import card_functions as cf

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = Path(__file__).parent / "fixtures" / "card_functions" / "corpus_sample.jsonl"


@pytest.fixture(scope="module")
def catalog() -> cf.Catalog:
    return cf.load_catalog()


@pytest.fixture(scope="module")
def cards() -> list[cf.Card]:
    return cf.corpus(FIXTURE)


@pytest.fixture(scope="module")
def named(cards) -> dict[str, cf.Card]:
    return cf.by_name(cards)


def _card(text: str, name: str = "Test Card", keywords=()) -> cf.Card:
    return cf.Card(oracle_id="00000000-0000-0000-0000-000000000000", name=name,
                   faces=((name, text),), type_line="Creature", keywords=tuple(keywords),
                   color_identity=(), mv=2.0, commander_legal=True, edhrec_rank=None, usd=None)


# ------------------------------------------------------------------ the catalog

def test_shipped_catalog_loads(catalog):
    assert "sacrifice" in catalog.families
    assert catalog.functions["sacrifice.trigger.you"].match


def test_every_function_has_golden_examples(catalog):
    for fn in catalog.functions.values():
        if fn.match:
            assert fn.must, f"{fn.id} has no golden 'must' examples"


def test_fixture_covers_every_golden_example(catalog, named):
    missing = [n for f in catalog.functions.values() for n in (*f.must, *f.must_not)
               if n.lower() not in named]
    assert not missing, f"rerun scripts/function_fixture.py — missing: {missing}"


@pytest.mark.parametrize("fid", [f for f in cf.load_catalog().functions])
def test_golden_examples(fid, catalog, named):
    fn = catalog.functions[fid]
    for n in fn.must:
        assert fid in cf.tag(named[n.lower()], catalog), f"{fid} should tag {n}"
    for n in fn.must_not:
        assert fid not in cf.tag(named[n.lower()], catalog), f"{fid} should not tag {n}"


def _base(**fn) -> dict:
    f = {"id": "sacrifice.x", "label": "X", "match": [{"pattern": "x"}], "scryfall": ["o:x"]}
    f.update(fn)
    return {"family": [{"id": "sacrifice", "probe": "sacrific"}], "function": [f]}


@pytest.mark.parametrize("data, msg", [
    (_base(match=[{"pattern": "(", "scope": "clause"}]), "bad regex"),
    (_base(match=[{"pattern": "x", "scope": "paragraph"}]), "scope must be"),
    (_base(exclude=[{"pattern": "y"}]), "needs a 'reason'"),
    (_base(id="dies.x"), "family 'dies' is not declared"),
    (_base(role="booster"), "role must be"),
    (_base(scryfall=[]), "needs 'scryfall' terms"),
    (_base(pairs_with=["sacrifice.nope"]), "names nothing"),
    (_base(implies=["sacrifice.nope"]), "is not another function"),
    (_base(match=[]), "no 'match' rules and no sub-functions"),
    ({"family": [{"id": "sacrifice"}], "function": []}, "needs a 'probe'"),
])
def test_catalog_errors_name_the_entry(data, msg):
    with pytest.raises(cf.CatalogError, match=re.escape(msg)):
        cf.parse_catalog(data)


def test_resolve_family_and_prefix(catalog):
    assert "sacrifice.trigger.you" in catalog.resolve("sacrifice")
    assert set(catalog.resolve("sacrifice.trigger.*")) >= {
        "sacrifice.trigger", "sacrifice.trigger.you", "sacrifice.trigger.opponent"}
    with pytest.raises(LookupError):
        catalog.resolve("nothing.here")


# ------------------------------------------------------------------ normalizing text

def test_reminder_text_is_dropped(named):
    text = cf.normalize(named["moonstone eulogist"])
    assert not any("Discard a card, Sacrifice" in s for s in text.sentences)


def test_own_name_and_short_name_become_cardname(named):
    squall = cf.normalize(named["squall, seed mercenary"])
    assert any(c.startswith("Whenever CARDNAME deals combat damage") for _, c in squall.clauses)
    kingpin = cf.normalize(named["kingpin, wilson fisk"])
    assert ("Whenever you sacrifice CARDNAME or another creature"
            in [c for _, c in kingpin.clauses])


def test_or_chain_stays_one_clause(named):
    clause = cf.normalize(named["syr konrad, the grim"]).clauses[0][1]
    assert clause.endswith("or a creature card leaves your graveyard")


def test_serial_list_stays_one_clause():
    text = cf.normalize(_card("Whenever another creature, artifact, or enchantment you "
                              "control is sacrificed, draw a card."))
    assert text.clauses[0][1] == ("Whenever another creature, artifact, or enchantment "
                                  "you control is sacrificed")


def test_quoted_abilities_are_their_own_sentences(named):
    mace = cf.normalize(named["nazgûl battle-mace"])
    assert any(s.startswith("Whenever an opponent sacrifices") for s in mace.sentences)
    troll = cf.normalize(named["old-growth troll"]).sentences
    assert "{1}, {T}, Sacrifice this land: Create a tapped 4/4 green Troll Warrior creature " \
           "token with trample." in troll


def test_quote_placeholder_keeps_sentence_breaks():
    text = cf.normalize(_card('Create a token with "Sacrifice this token: Add {C}." '
                              'Sacrifice the token at end of combat.'))
    assert "Sacrifice the token at end of combat." in text.sentences


def test_enters_the_battlefield_is_folded():
    text = cf.normalize(_card("Whenever a land enters the battlefield under your control, "
                              "you gain 1 life."))
    assert text.clauses[0][1] == "Whenever a land enters under your control"


def test_multi_face_cards_read_face_text(named):
    card = named["bala ged recovery // bala ged sanctuary"]
    assert len(card.faces) == 2
    assert "Return target card from your graveyard to your hand." in cf.normalize(card).sentences


# ------------------------------------------------------------------ tagging

def test_tags_carry_evidence_and_propagate(catalog, named):
    tags = cf.tag(named["mortician beetle"], catalog)
    ev = tags["sacrifice.trigger.any_player"]
    assert ev.scope == "clause" and "sacrifices a creature" in ev.unit and not ev.via
    # a parent and an implied function come along, naming where they came from
    assert tags["sacrifice.trigger"].via
    assert tags["sacrifice.trigger.you"].via == "sacrifice.trigger.any_player"


def test_exclude_applies_per_unit(catalog):
    only_self = _card("When you sacrifice this creature, draw a card.")
    assert "sacrifice.trigger.you" not in cf.tag(only_self, catalog)
    both = _card("When you sacrifice this creature, draw a card.\n"
                 "Whenever you sacrifice another creature, you gain 1 life.")
    assert "sacrifice.trigger.you" in cf.tag(both, catalog)


def test_keyword_scope(catalog):
    card = _card("Annihilator 2", keywords=("Annihilator",))
    assert "sacrifice.forces.opponent" in cf.tag(card, catalog)


# ------------------------------------------------------------------ probes and mining

def test_explain_statuses(catalog, named):
    hits = cf.explain(named["fleshtaker"], catalog, "sacrifice")
    assert hits and all(h.status == "matched" for h in hits)
    back_ref = _card("Sacrifice a creature: Draw a card.\n"
                     "You gain life equal to the sacrificed creature's toughness.")
    statuses = {h.status for h in cf.explain(back_ref, catalog, "sacrifice")}
    assert statuses == {"matched", "ignored"}
    odd = _card("Each kobold may sacrificate a lemon.")
    assert [h.status for h in cf.explain(odd, catalog, "sacrifice")] == ["unexplained"]


def test_fixture_has_no_unexplained_sacrifice_wording(catalog, cards):
    shapes = cf.mine(cards, catalog, "sacrifice")
    assert not [s.shape for s in shapes if s.status.get("unexplained")]


def test_shape_folds_costs_and_numbers():
    probe = re.compile("sacrific", re.I)
    a = cf.shape("{2}, {T}, Sacrifice a creature: Draw a card.", probe)
    b = cf.shape("{B}, Sacrifice two artifacts: Target player loses 2 life.", probe)
    assert a == "COST[Sacrifice * OBJ]:" and b == "COST[Sacrifice N OBJ]:"


def test_mine_probe_clusters(cards):
    shapes = cf.mine_probe(cards, r"leaves? your graveyard")
    assert shapes and shapes[0].count >= 1 and shapes[0].examples


# ------------------------------------------------------------------ the Scryfall side

def test_query_ors_terms_over_the_base(catalog):
    q = cf.scryfall_query(catalog.functions["sacrifice.trigger.opponent"])
    assert q.startswith("(") and q.endswith(cf.SCRYFALL_BASE)


def test_parity_reports_recall_gaps(catalog, cards):
    fn = catalog.functions["sacrifice.trigger.opponent"]
    tagged = cf.tag_all(cards, catalog)
    by_oid = {c.oracle_id: c for c in cards}
    local = [o for o, t in tagged.items() if fn.id in t and not t[fn.id].via]
    returned = [{"oracle_id": o, "name": by_oid[o].name} for o in local[1:]]
    returned.append({"name": "Noise", "card_faces": [{"oracle_id": "noise"}]})
    seen = []

    def search(q):
        seen.append(q)
        return returned

    p = cf.parity(fn, tagged, by_oid, search=search)
    assert seen == [cf.scryfall_query(fn)]
    assert p.missing_from_query == (by_oid[local[0]].name,)
    assert p.query_only == 1 and p.query_only_sample == ("Noise",)


# ------------------------------------------------------------------ Tagger + coverage

def _tags_file(tmp_path, taggings: dict[str, list[str]]) -> Path:
    path = tmp_path / "oracle_tags.jsonl.gz"
    with gzip.open(path, "wt", encoding="utf-8") as f:
        for slug, oids in taggings.items():
            f.write(json.dumps({"object": "tag", "id": slug, "slug": slug,
                                "taggings": [{"oracle_id": o} for o in oids]}) + "\n")
    return path


def test_tagger_index_reads_only_wanted_slugs(tmp_path):
    path = _tags_file(tmp_path, {"a": ["1", "2"], "b": ["3"]})
    assert cf.tagger_index(["a"], path) == {"a": frozenset({"1", "2"})}


def test_coverage_cross_checks_shared_slugs(catalog, cards, named):
    beetle, diviner = named["mortician beetle"], named["diabolic edict"]
    # your-sacrifice-matters is listed by several trigger functions; Mortician
    # Beetle is caught by any_player, so it is not a miss; Diabolic Edict is.
    tagger = {"your-sacrifice-matters": frozenset({beetle.oracle_id, diviner.oracle_id})}
    cov = cf.coverage(cards, catalog, tagger=tagger, sample=2)
    by_id = {f.function.id: f for f in cov.functions}
    assert by_id["sacrifice.trigger.you"].tagger_missed == ["Diabolic Edict"]
    assert by_id["sacrifice.trigger.any_player"].tagger_missed == []
    assert not cov.clean


def test_coverage_is_clean_on_the_fixture(catalog, cards):
    cov = cf.coverage(cards, catalog, sample=3)
    bad = [(f.function.id, f.must_failed, f.must_not_failed, f.unknown_examples)
           for f in cov.functions if f.must_failed or f.must_not_failed or f.unknown_examples]
    assert not bad
    assert cov.clean


# ------------------------------------------------------------------ the scripts

def _script(name: str):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_mine_script(capsys):
    assert _script("function_mine").main(["--family", "sacrifice", "--bulk", str(FIXTURE)]) == 0
    out = capsys.readouterr().out
    assert "Wording mined for family `sacrifice`" in out and "matched" in out


def test_mine_script_unknown_family(capsys):
    assert _script("function_mine").main(["--family", "nope", "--bulk", str(FIXTURE)]) == 2
    assert "no card-function family" in capsys.readouterr().err


def test_coverage_script_writes_report(tmp_path, monkeypatch, capsys):
    from magic_manager import util
    monkeypatch.setattr(util, "OUTPUT_ROOT", tmp_path)
    rc = _script("function_coverage").main(["--bulk", str(FIXTURE), "--no-tagger"])
    assert rc == 0
    reports = list((tmp_path / "card-functions" / "reports").glob("coverage-*.md"))
    assert len(reports) == 1 and "`sacrifice.trigger.you`" in reports[0].read_text()
    assert "Full report:" in capsys.readouterr().out
