"""Card-function catalog: catalog validation, text normalization, tagging, the
golden examples, mining, coverage and the Scryfall parity check — all offline
over real ``oracle_cards`` rows (tests/fixtures/card_functions, rebuilt by
``scripts/function_fixture.py``)."""
from __future__ import annotations

import dataclasses
import gzip
import json
import re
from pathlib import Path
from types import SimpleNamespace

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


def _card(text: str, name: str = "Test Card", keywords=(), type_line: str = "Creature") -> cf.Card:
    return cf.Card(oracle_id="00000000-0000-0000-0000-000000000000", name=name,
                   faces=((name, text),), type_line=type_line, keywords=tuple(keywords),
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


@pytest.mark.parametrize("fid", [f.id for f in cf.load_catalog().functions.values() if f.exclude])
def test_every_exclude_is_pinned_by_a_golden(fid, catalog, named):
    """Each exclude has a ``must_not`` golden that it alone keeps out: drop the
    exclude and that card gets tagged. So a regex edit that stops an exclude
    working fails a test, and an exclude no real card reaches (dead) can't stay."""
    fn = catalog.functions[fid]
    for i, x in enumerate(fn.exclude):
        without = dataclasses.replace(fn, exclude=fn.exclude[:i] + fn.exclude[i + 1:])
        cat = dataclasses.replace(catalog, functions={**catalog.functions, fid: without})
        assert any(fid in cf.tag(named[n.lower()], cat) for n in fn.must_not), (
            f"{fid}: no must_not golden is kept out by exclude {i} ({x.reason!r}) — "
            "add a card it excludes, or delete the exclude if no real card reaches it")


@pytest.mark.parametrize("family", list(cf.load_catalog().families))
def test_every_ignore_is_pinned_by_its_example(family, catalog, named):
    """Each ignore names a card only it explains, so a regex edit that stops an
    ignore working fails a test, and an ignore nothing needs can't stay."""
    for i, r in enumerate(catalog.families[family].ignore):
        assert r.example.lower() in named, f"{r.example}: not in the fixture — run scripts/function_fixture.py"
        assert cf.ignore_needed(named[r.example.lower()], catalog, family, i), (
            f"{family}: {r.example} doesn't need ignore {i} ({r.reason!r}) — "
            "pick a card only this ignore explains, or delete the ignore")


@pytest.mark.parametrize("role, text, tagged", [
    ("enabler", "Whenever you sacrifice a Food, draw a card.", False),
    ("outlet", "Brand-new Sky — When you sacrifice a Food, draw a card.", False),
    ("enabler", "If you would sacrifice a Food, draw a card instead.", False),
    ("enabler", "When this enters, if you sacrifice a Food, draw a card.", False),
    ("enabler", "At the beginning of your upkeep, sacrifice a Food.", True),
    ("enabler", "Whenever a player dies, sacrifice a Food.", True),
    ("enabler", "Whenever you sacrifice a Food, sacrifice a Food.", True),
    ("payoff", "Whenever you sacrifice a Food, draw a card.", True),
])
def test_an_effect_isnt_read_from_a_trigger_condition(role, text, tagged):
    """85 'Whenever you sacrifice …' payoffs were tagged as cards that make
    you sacrifice."""
    rule = cf.Rule("sentence", re.compile(r"\bsacrifice a Food\b", re.I))
    assert bool(list(cf._effect_matches(SimpleNamespace(role=role), rule, text))) is tagged


def test_every_overlap_on_a_fixture_card_is_signed_off(catalog, cards):
    """A tag resting only on wording the family's own ignores describe is a
    leak until someone reads it (removal shipped with ~80 of them unread)."""
    signed = cf.read_baseline()["overlaps"]
    unread = [(c.name, o.function, o.ignore.reason) for c in cards
              for o in cf.overlaps(c, catalog) if o.function not in signed.get(c.oracle_id, ())]
    assert not unread, (f"{unread} — fix the rule, or sign it off with `uv run mm functions "
                        "drift --update-baseline --accept-overlaps`")


def _alternatives(pattern: str) -> list[str]:
    """The top-level ``|`` branches of a regex (outside groups and classes),
    each carrying the pattern's leading inline flags."""
    flags = re.match(r"\(\?[aiLmsux]+\)", pattern)
    flags = flags.group(0) if flags else ""
    out, buf, depth, in_class, i = [], "", 0, False, len(flags)
    while i < len(pattern):
        ch = pattern[i]
        if ch == "\\":
            buf += pattern[i:i + 2]
            i += 2
            continue
        if in_class:
            in_class = ch != "]"
        elif ch == "[":
            in_class = True
            j = i + 1 + (pattern[i + 1:i + 2] == "^")
            if pattern[j:j + 1] == "]":     # a leading ']' is literal
                buf += pattern[i:j + 1]
                i = j + 1
                continue
        elif ch in "()":
            depth += 1 if ch == "(" else -1
        elif ch == "|" and depth == 0:
            out.append(flags + buf)
            buf, i = "", i + 1
            continue
        buf += ch
        i += 1
    return [*out, flags + buf]


def test_alternatives_split_at_top_level_only():
    assert _alternatives(r"(?m)a(?:b|c)|[|x]d|\|e") == [r"(?m)a(?:b|c)", r"(?m)[|x]d", r"(?m)\|e"]
    assert _alternatives(r"(?i:a|b)c|\[d|e\]|[^]|]f") == [r"(?i:a|b)c", r"\[d", r"e\]", r"[^]|]f"]


@pytest.mark.parametrize("fid", [f.id for f in cf.load_catalog().functions.values() if f.match])
def test_every_match_alternative_has_a_golden(fid, catalog, named):
    """Each match rule, and each top-level ``|`` branch of it, matches, alone, a ``must``
    golden in the rule's scope, in a unit no same-scope exclude rejects — so a
    branch that stops matching (or one no real card reaches) fails a test
    instead of hiding behind its siblings. Only top-level branches are split;
    alternations nested in a group are covered by the rule's goldens as a whole."""
    fn = catalog.functions[fid]
    units = [cf._face_units(face) for n in fn.must for face in cf.card_faces(named[n.lower()])]

    def kept(scope: str, unit: str, us) -> bool:
        return not any(x.scope == scope and cf._fits(x, us) and x.pattern.search(unit)
                       for x in fn.exclude)

    bare = [f"{r.scope}: {alt[:80]!r}" for r in fn.match for alt in _alternatives(r.source)
            if not any(re.compile(alt, r.pattern.flags).search(u) and kept(r.scope, u, us)
                       for us in units if cf._fits(r, us) for u in us[r.scope])]
    assert not bare, (f"{fid}: no must golden exercises these branches — add a card each "
                      "matches, or delete a branch no real card reaches:\n" + "\n".join(bare))


def _base(**fn) -> dict:
    f = {"id": "sacrifice.x", "label": "X", "match": [{"pattern": "x"}], "scryfall": ["o:x"]}
    f.update(fn)
    return {"family": [{"id": "sacrifice", "probe": "sacrific"}], "function": [f]}


@pytest.mark.parametrize("data, msg", [
    (_base(match=[{"pattern": "(", "scope": "clause"}]), "bad regex"),
    (_base(match=[{"pattern": "x", "type": "("}]), "bad regex"),
    (_base(match=[{"pattern": "x", "scope": "paragraph"}]), "scope must be"),
    (_base(exclude=[{"pattern": "y"}]), "needs a 'reason'"),
    ({**_base(), "family": [{"id": "sacrifice", "probe": "x", "ignore": [
        {"pattern": "y", "reason": "r"}]}]}, "needs an 'example'"),
    (_base(id="dies.x"), "family 'dies' is not declared"),
    (_base(role="booster"), "role must be"),
    (_base(scryfall=[]), "needs 'scryfall' terms"),
    (_base(scryfall=["(" + " ".join(f"o:/{i}/" for i in range(7)) + ")"]), "more than 6 regexes"),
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


@pytest.mark.parametrize("name, text, expected", [
    ("Zurgo Helmsmasher", "Zurgo attacks each combat if able.", "CARDNAME attacks each combat if able."),
    ("Tor Wauki the Younger", "Tor Wauki deals 2 damage to any target.",
     "CARDNAME deals 2 damage to any target."),
    ("Captain James T. Kirk", "Whenever Captain Kirk enters, draw a card.",
     "Whenever CARDNAME enters, draw a card."),
    ("Gandalf the Grey", "Put Gandalf on top of its owner's library.",
     "Put CARDNAME on top of its owner's library."),
    ("Loki Laufeyson", "Draw cards equal to Loki's power.", "Draw cards equal to CARDNAME's power."),
    # the same words as a creature type, another card's name, a rank or a keyword
    ("Sliver Queen", "{2}: Create a 1/1 colorless Sliver creature token.", None),
    ("Sliver Overlord", "{3}: Gain control of target Sliver.", None),
    ("Sliver Legion", "All Sliver creatures get +1/+1 for each other Sliver on the battlefield.", None),
    ("Nissa Revane", "Search your library for a card named Nissa's Chosen.", None),
    ("Marit Lage's Slumber", "If you do, create Marit Lage, a legendary token.", None),
    ("Gideon of the Trials", "As long as you control a Gideon planeswalker, you can't lose.", None),
    ("The Fifteenth Doctor", "The first nonartifact spell you cast each turn has improvise.", None),
    ("Space Beleren", "Space sculptor", None),
    ("King Darien XLVIII", "Destroy target King.", None),
    ("The Wizardly Barge", "Whenever the Wizardly Barge attacks, draw a card.",
     "Whenever CARDNAME attacks, draw a card."),
    *(("Sliver Queen", f"{word} Sliver enters.", None) for word in (
        "A", "An", "X", "2", "Named", "Other", "Another", "Each", "All", "Target", "White", "Blue",
        "Black", "Red", "Green", "Colorless", "Artifact", "Nontoken", "Create", "another", "each")),
])
def test_legends_shorter_name_becomes_cardname(name, text, expected):
    card = _card(text, name=name, type_line="Legendary Creature — Human")
    assert cf.normalize(card).sentences == (expected or text,)


def test_shorter_name_needs_a_legend_and_skips_keywords():
    assert cf.normalize(_card("Goblin attacks.", name="Goblin Lackey")).sentences == ("Goblin attacks.",)
    flash = _card("Flash\nWhen Flash Thompson enters, draw a card.", name="Flash Thompson, Spider-Fan",
                  keywords=("Flash",), type_line="Legendary Creature — Human")
    assert cf.normalize(flash).sentences == ("Flash", "When CARDNAME enters, draw a card.")


def test_shorter_name_uses_the_legendary_faces_own_type_line():
    card = cf.Card("00000000-0000-0000-0000-000000000000", "Initiate of Blood // Goka the Unjust",
                   (("Initiate of Blood", "Initiate attacks."), ("Goka the Unjust", "Goka attacks.")),
                   "Creature — Ogre // Legendary Creature — Ogre", (), (), 4.0, True, None, None)
    assert cf.normalize(card).sentences == ("Initiate attacks.", "CARDNAME attacks.")


def test_unnamed_card_and_half_quoted_name():
    assert cf.normalize(_card("Draw a card.", name="")).sentences == ("Draw a card.",)
    hans = _card('You may say "Ach! Hans, run!" and win.', name='"Ach! Hans, Run!"')
    assert "Ach! Hans, run!" in " ".join(cf.normalize(hans).sentences)


def test_name_ending_in_an_exclamation_mark_does_not_split():
    card = _card("Kill! Destroy! deals 1 damage to you.\nExile Kill! Destroy!", name="Kill! Destroy!")
    assert cf.normalize(card).sentences == ("CARDNAME deals 1 damage to you.", "Exile CARDNAME!")


def test_name_ending_in_a_full_stop_keeps_the_sentence_break():
    card = _card("Stick to a creature named S.N.O.T. S.N.O.T. attacks.", name="S.N.O.T.")
    assert cf.normalize(card).sentences == ("Stick to a creature named CARDNAME.", "CARDNAME attacks.")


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


def test_graveyard_threshold_count_is_ignored(catalog):
    # Far Wanderings: a count of cards in your graveyard is not a card leaving it
    card = _card("Search your library for a basic land card, put that card onto the battlefield tapped, "
                 "then shuffle.\nThreshold — If there are seven or more cards in your graveyard, instead "
                 "search your library for up to three basic land cards, put them onto the battlefield "
                 "tapped, then shuffle.")
    assert [h.status for h in cf.explain(card, catalog, "graveyard")] == ["ignored"]


@pytest.mark.parametrize("family", ["sacrifice", "dies", "graveyard", "land"])
def test_fixture_has_no_unexplained_wording(catalog, cards, family):
    shapes = cf.mine(cards, catalog, family)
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


def test_coverage_lists_misses_explained_only_by_an_ignore(catalog, cards, named):
    # Akroan Horse's token sentence ("each opponent creates …") is a family
    # ignore, so a Tagger miss on it is explained — but named, not hidden.
    horse = named["akroan horse"]
    cov = cf.coverage(cards, catalog, families=["tokens"], sample=0,
                      tagger={"repeatable-creature-tokens": frozenset({horse.oracle_id})})
    create = next(f for f in cov.functions if f.function.id == "tokens.create")
    assert create.tagger_missed == []
    assert create.tagger_explained == 1
    assert create.tagger_ignored == ["Akroan Horse"]
    report = _script("function_coverage").render(cov)
    assert "explained only by a family ignore" in report
    assert "(1): Akroan Horse" in report


_OVERLAP_CAT = {
    "family": [{"id": "t", "probe": "token", "ignore": [
        {"scope": "sentence", "pattern": r"\bwould create\b[^.]*\binstead\b",
         "reason": "a replacement on token creation", "example": "Doubler"}]}],
    "function": [{"id": "t.make", "label": "Makes", "scryfall": ["o:create"],
                  "match": [{"scope": "sentence", "pattern": r"\bcreates?\b"}],
                  "examples": {"must": []}}]}


_TYPED_CAT = {
    "family": [{"id": "m", "probe": r"\badd \{", "ignore": [
        {"scope": "sentence", "pattern": r"\badd \{", "type": r"\bland\b",
         "reason": "a land's own mana", "example": "Forest"}]}],
    "function": [{"id": "m.dork", "label": "Dork", "scryfall": ["o:add"],
                  "match": [{"scope": "sentence", "pattern": r"\{t\}: add \{",
                             "type": r"\bcreature\b"}],
                  "exclude": [{"scope": "sentence", "pattern": r"\{t\}: add \{c\}",
                               "type": r"\bartifact\b", "reason": "colorless artifact"}],
                  "examples": {"must": []}}]}


def test_a_type_condition_gates_match_exclude_and_ignore():
    cat = cf.parse_catalog(_TYPED_CAT)
    elf = _card("{T}: Add {G}.", type_line="Creature — Elf Druid")
    land = _card("{T}: Add {G}.", type_line="Land")
    golem = _card("{T}: Add {C}.", type_line="Artifact Creature — Golem")
    assert set(cf.tag(elf, cat)) == {"m.dork"}
    assert cf.tag(land, cat) == {}                      # the rule doesn't read a land
    assert cf.tag(golem, cat) == {}                     # the typed exclude rejects it
    assert set(cf.tag(_card("{T}: Add {C}.", type_line="Creature — Golem"), cat)) == {"m.dork"}
    # each face is read with its own type line: a creature // land card is a dork
    # by its creature face's mana, never by its land face's
    def mdfc(front: str, back: str) -> cf.Card:
        return dataclasses.replace(_card("", type_line="Creature — Elemental // Land"),
                                   faces=(("Front", front), ("Back", back)))
    dork = mdfc("{T}: Add {G}.", "{T}: Add {G}.")
    assert set(cf.tag(dork, cat)) == {"m.dork"} and cf.overlaps(dork, cat) == []
    assert [h.status for h in cf.explain(dork, cat, "m")] == ["matched", "ignored"]
    assert cf.tag(mdfc("Flying.", "{T}: Add {G}."), cat) == {}
    [hit] = cf.explain(land, cat, "m")
    assert (hit.status, hit.by) == ("ignored", "a land's own mana")
    [hit] = cf.explain(elf, cat, "m")
    assert hit.status == "matched"                      # the land ignore doesn't read a creature
    assert cf.catalog_fingerprint(cat) != cf.catalog_fingerprint(cf.parse_catalog(
        {**_TYPED_CAT, "function": [{**_TYPED_CAT["function"][0], "match": [
            {"scope": "sentence", "pattern": r"\{t\}: add \{"}]}]}))


def test_a_whole_card_rule_never_joins_two_faces():
    cat = cf.parse_catalog({**_OVERLAP_CAT, "function": [{
        "id": "t.make", "label": "Makes", "scryfall": ["o:create"],
        "match": [{"scope": "text", "pattern": r"\bdies\b[\s\S]*\bcreate a token\b"}]}]})
    one = _card("When it dies, draw a card.\nThen create a token.")
    assert set(cf.tag(one, cat)) == {"t.make"}
    two = dataclasses.replace(one, type_line="Creature // Sorcery", faces=(
        ("Front", "When it dies, draw a card."), ("Back", "Then create a token.")))
    assert cf.tag(two, cat) == {}
    # without one type line per face, every face reads the whole line
    [a, b] = cf.card_faces(dataclasses.replace(two, type_line="Creature"))
    assert (a.type_line, b.type_line) == ("Creature", "Creature")


def test_overlaps_honours_type_conditions():
    # the typed ignore (lands only) doesn't read a creature, so its wording is no overlap there
    land_dork = {**_TYPED_CAT, "function": [{**_TYPED_CAT["function"][0], "match": [
        {"scope": "sentence", "pattern": r"\{t\}: add \{"}]}]}
    cat = cf.parse_catalog(land_dork)
    assert cf.overlaps(_card("{T}: Add {G}.", type_line="Creature — Elf"), cat) == []
    [o] = cf.overlaps(_card("{T}: Add {G}.", type_line="Artifact Land"), cat)
    assert (o.function, o.ignore.reason) == ("m.dork", "a land's own mana")
    # a match rule whose type doesn't fit, and a typed exclude that does, add nothing
    untyped_ignore = {**_TYPED_CAT, "family": [{**_TYPED_CAT["family"][0], "ignore": [
        {"scope": "sentence", "pattern": r"\badd \{", "reason": "any mana", "example": "Forest"}]}]}
    cat2 = cf.parse_catalog(untyped_ignore)
    [o] = cf.overlaps(_card("{T}: Add {G}.", type_line="Creature — Elf"), cat2)
    assert o.function == "m.dork"
    assert cf.overlaps(_card("{T}: Add {G}.", type_line="Artifact"), cat2) == []
    assert cf.overlaps(_card("{T}: Add {C}.", type_line="Artifact Creature — Golem"), cat2) == []


def test_overlaps_flags_a_tag_earned_only_on_ignored_wording():
    cat = cf.parse_catalog(_OVERLAP_CAT)
    doubler = _card("If an effect would create one or more tokens, it creates twice that many "
                    "of those tokens instead.")
    [o] = cf.overlaps(doubler, cat)
    assert (o.function, o.piece, o.ignore.reason) == ("t.make", "create",
                                                      "a replacement on token creation")
    # one match outside the ignored wording is enough: not an overlap
    maker = _card("Create a Treasure token.\nIf you would create a token, create two instead.")
    assert "t.make" in cf.tag(maker, cat) and cf.overlaps(maker, cat) == []
    # an ignore that hits the sentence but not the matched text doesn't count
    cat2 = cf.parse_catalog({**_OVERLAP_CAT, "family": [{
        "id": "t", "probe": "token", "ignore": [
            {"scope": "sentence", "pattern": r"\bTreasure\b", "reason": "r", "example": "X"}]}]})
    assert cf.overlaps(_card("Create a Treasure token."), cat2) == []


def test_overlaps_reads_each_ignore_on_its_own_scope():
    # a whole-card ignore spanning two sentences covers a sentence-scope match
    cat = cf.parse_catalog({**_OVERLAP_CAT, "family": [{
        "id": "t", "probe": "token", "ignore": [
            {"scope": "text", "pattern": r"\bcreates?\b[^\n]*\n[^\n]*\bsacrifice them\b",
             "reason": "temporary tokens", "example": "X"}]}]})
    temp = _card("Create two tokens.\nAt end of turn, sacrifice them.")
    [o] = cf.overlaps(temp, cat)
    assert o.ignore.reason == "temporary tokens"
    assert cf.overlaps(_card("Create two tokens.\nDraw a card."), cat) == []


def test_coverage_lists_tags_on_ignored_wording_without_failing(cards):
    cat = cf.parse_catalog(_OVERLAP_CAT)
    doubler = _card("If an effect would create one or more tokens, it creates twice that many "
                    "of those tokens instead.", name="Doubler")
    cov = cf.coverage([doubler], cat, sample=0)
    [f] = cov.functions
    assert f.on_ignored == [("Doubler", "create", "a replacement on token creation")]
    report = _script("function_coverage").render(cov)
    assert "Tagged only on wording a family ignore describes** (1)" in report
    assert "| Doubler | create | a replacement on token creation |" in report
    # once signed off in the drift baseline it is only counted
    [f] = cf.coverage([doubler], cat, sample=0,
                      accepted={doubler.oracle_id: ["t.make"]}).functions
    assert f.on_ignored == [] and f.overlaps_accepted == 1


def test_coverage_fails_on_an_ignore_its_example_does_not_need():
    cat = cf.parse_catalog(_TYPED_CAT)
    land = _card("{T}: Add {G}.", name="Forest", type_line="Land")
    assert cf.coverage([land], cat, sample=0).clean
    elf = _card("{T}: Add {G}.", name="Forest", type_line="Creature — Elf")
    for cards in ([elf], []):                       # explained by a rule, or not in the corpus
        cov = cf.coverage(cards, cat, sample=0)
        assert not cov.clean
        assert cov.families[0].bad_ignores == [("a land's own mana", "Forest")]
    assert "- Forest: a land's own mana" in _script("function_coverage").render(cov)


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


# ------------------------------------------------------------------ review fixes (red paths)

def test_coverage_fails_on_each_golden_detector(cards):
    cat = cf.parse_catalog({"family": [{"id": "sacrifice", "probe": "sacrific"}], "function": [{
        "id": "sacrifice.x", "label": "X", "scryfall": ["o:x"],
        "match": [{"scope": "clause", "pattern": r"\byou sacrifice another\b"}],
        "examples": {"must": ["Diabolic Edict", "No Such Card"], "must_not": ["Fleshtaker"]}}]})
    cov = cf.coverage(cards, cat, sample=0)
    f = cov.functions[0]
    assert f.must_failed == ["Diabolic Edict"]
    assert f.must_not_failed == ["Fleshtaker"]
    assert f.unknown_examples == ["No Such Card"]
    assert not cov.clean


def test_coverage_fails_on_a_query_recall_gap(catalog, cards):
    cov = cf.coverage(cards, catalog, families=["sacrifice"], sample=0,
                      scryfall_parity=True, search=lambda q: [])
    assert any(f.parity and f.parity.missing_from_query for f in cov.functions)
    assert not cov.clean


def test_coverage_fails_on_an_unknown_tagger_slug(catalog, cards):
    cov = cf.coverage(cards, catalog, tagger={}, sample=0)
    unknown = {f.function.id: f.tagger_unknown for f in cov.functions if f.tagger_unknown}
    assert "your-sacrifice-matters" in unknown["sacrifice.trigger.you"]
    assert not cov.clean
    # no index at all = the cross-check was skipped, not failed
    assert not any(f.tagger_unknown for f in cf.coverage(cards, catalog, sample=0).functions)


def test_shared_slug_is_checked_when_its_first_owner_is_filtered_out(cards, named):
    edict = named["diabolic edict"].oracle_id
    cat = cf.parse_catalog({
        "family": [{"id": "a", "probe": "zzz"}, {"id": "b", "probe": "sacrific"}],
        "function": [
            {"id": "a.x", "label": "A", "scryfall": ["o:x"], "tagger": ["shared"],
             "match": [{"pattern": "zzz"}]},
            {"id": "b.x", "label": "B", "scryfall": ["o:x"], "tagger": ["shared"],
             "match": [{"pattern": "qqq"}]}]})
    cov = cf.coverage(cards, cat, families=["b"], tagger={"shared": frozenset({edict})}, sample=0)
    assert cov.functions[0].tagger_missed == ["Diabolic Edict"]


def test_saga_chapter_sacrifice_is_required_not_a_cost(catalog, named):
    folly = named["the apprentice's folly"]
    assert "sacrifice.outlet.required" in cf.tag(folly, catalog)
    assert all(h.status == "matched" for h in cf.explain(folly, catalog, "sacrifice"))


def test_exclude_only_sentence_on_an_untagged_card_is_unexplained():
    cat = cf.parse_catalog({"family": [{"id": "sacrifice", "probe": "sacrific"}], "function": [{
        "id": "sacrifice.x", "label": "X", "scryfall": ["o:x"],
        "match": [{"scope": "sentence", "pattern": "sacrific"}],
        "exclude": [{"scope": "sentence", "pattern": "zorb", "reason": "not this"}]}]})
    hits = cf.explain(_card("Zorbs sacrifice nothing."), cat, "sacrifice")
    assert [h.status for h in hits] == ["unexplained"]
    assert hits[0].by.startswith("only excluded")
    # with some family tag on the card, the exclude counts as explained
    both = _card("Zorbs sacrifice nothing.\nSacrifice a land: Draw a card.")
    assert [h.status for h in cf.explain(both, cat, "sacrifice")] == ["excluded", "matched"]


def test_keyword_rules_explain_only_sentences_naming_the_keyword(catalog):
    text = "You may have your sacrifices count twice for zorbing."
    assert [h.status for h in cf.explain(_card(text, keywords=("Echo",)), catalog, "sacrifice")] \
        == ["unexplained"]
    named_kw = _card("Echo—Sacrifice a land.", keywords=("Echo",))
    assert "sacrifice.self.drawback" in cf.tag(named_kw, catalog)


def test_trigger_on_being_sacrificed_is_not_a_drawback(catalog, named):
    tags = cf.tag(named["foul emissary"], catalog)
    assert "sacrifice.trigger.self" in tags and "sacrifice.self.drawback" not in tags


# ------------------------------------------------------------------ reading the corpus

def test_iter_bulk_reads_every_shape(tmp_path):
    from magic_manager import scryfall
    rows = [{"object": "card", "name": "A"}, {"object": "card", "name": "B"}]
    arr = tmp_path / "a.json"
    arr.write_text(json.dumps(rows))
    jl = tmp_path / "b.jsonl"
    jl.write_text("[\n" + ",\n".join(json.dumps(r) for r in rows) + "\n]\n")   # line-per-row array
    gz = tmp_path / "c.jsonl.gz"
    with gzip.open(gz, "wt", encoding="utf-8") as f:
        f.write("\n".join(json.dumps(r) for r in rows) + "\n")
    for p in (arr, jl, gz):
        assert [r["name"] for r in scryfall.iter_bulk(p)] == ["A", "B"], p.name


def test_a_card_named_like_a_keyword_keeps_its_effect_word():
    """The card Exile says "Exile target …": that word is the effect, not its name."""
    text = cf.normalize(_card("Exile target attacking creature.\nWhen you cast Exile, draw a card.",
                              name="Exile"))
    assert text.sentences == ("Exile target attacking creature.", "When you cast CARDNAME, draw a card.")


def test_corpus_keeps_paper_deck_cards_with_face_text(tmp_path):
    rows = [
        {"name": "Kept", "oracle_id": "1", "layout": "normal", "oracle_text": "Draw a card.",
         "games": ["paper", "mtgo"]},
        {"name": "Digital", "oracle_id": "2", "layout": "normal", "oracle_text": "x", "games": ["arena"],
         "legalities": {"vintage": "not_legal", "commander": "not_legal", "historic": "legal"}},
        {"name": "Online print", "oracle_id": "5", "layout": "normal", "oracle_text": "x",
         "games": ["mtgo"], "legalities": {"vintage": "restricted", "commander": "legal"}},
        {"name": "Banned print", "oracle_id": "6", "layout": "normal", "oracle_text": "x",
         "games": ["mtgo"], "legalities": {"commander": "banned"}},
        {"name": "Tok", "oracle_id": "3", "layout": "token", "oracle_text": "x", "games": ["paper"]},
        {"name": "NoId", "layout": "normal", "oracle_text": "x", "games": ["paper"]},
        {"name": "Up // Down", "layout": "transform", "games": ["paper"],
         "card_faces": [{"name": "Up", "oracle_text": "A.", "oracle_id": "4"},
                        {"name": "Down", "oracle_text": "B."}]},
        {"name": '"Name Sticker" Goblin', "oracle_id": "7", "layout": "normal", "oracle_text": "x",
         "games": ["mtgo"], "legalities": {"vintage": "legal", "commander": "legal"}},
    ]
    p = tmp_path / "bulk.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows))
    got = {c.name: c for c in cf.corpus(p)}
    # an online-only sample printing of a paper card stays (Lotus Petal)
    assert set(got) == {"Kept", "Up // Down", "Online print", "Banned print"}
    assert got["Up // Down"].oracle_id == "4"
    assert got["Up // Down"].faces == (("Up", "A."), ("Down", "B."))
    assert {c.name for c in cf.corpus(p, paper_only=False)} == {
        *got, "Digital", '"Name Sticker" Goblin'}


# ------------------------------------------------------------------ script exit codes

def test_coverage_script_exits_1_when_unclean(tmp_path, monkeypatch):
    from magic_manager import util
    monkeypatch.setattr(util, "OUTPUT_ROOT", tmp_path)
    mod = _script("function_coverage")
    real = cf.coverage

    def unclean(*a, **k):
        cov = real(*a, **k)
        cov.functions[0].must_failed.append("Somebody")
        return cov

    monkeypatch.setattr(mod.cf, "coverage", unclean)
    assert mod.main(["--bulk", str(FIXTURE), "--no-tagger"]) == 1


def _truncated_gz(tmp_path) -> Path:
    p = tmp_path / "cut.jsonl.gz"
    p.write_bytes(gzip.compress(FIXTURE.read_bytes())[:-20])
    return p


def _corrupt_gz(tmp_path) -> Path:
    good = gzip.compress(FIXTURE.read_bytes())
    p = tmp_path / "bad.jsonl.gz"
    p.write_bytes(good[:20] + bytes(b ^ 0xFF for b in good[20:60]) + good[60:])
    return p


@pytest.mark.parametrize("name, args", [
    ("function_coverage", ["--no-tagger"]),
    ("function_mine", ["--family", "sacrifice"]),
    ("function_fixture", []),
])
@pytest.mark.parametrize("bulk", ["missing", "truncated", "corrupt"])
def test_scripts_exit_3_when_the_corpus_is_unreadable(name, args, bulk, tmp_path, capsys):
    path = {"missing": lambda: tmp_path / "missing.jsonl",
            "truncated": lambda: _truncated_gz(tmp_path),
            "corrupt": lambda: _corrupt_gz(tmp_path)}[bulk]()
    rc = _script(name).main([*args, "--bulk", str(path)])
    assert rc == cf.EXIT_SOURCE
    assert "couldn't read" in capsys.readouterr().err


def test_coverage_script_exit_3_on_tags_or_scryfall_failure(tmp_path, monkeypatch, capsys):
    from magic_manager import util
    monkeypatch.setattr(util, "OUTPUT_ROOT", tmp_path)
    mod = _script("function_coverage")
    rc = mod.main(["--bulk", str(FIXTURE), "--tags", str(tmp_path / "missing-tags.jsonl.gz")])
    assert rc == cf.EXIT_SOURCE

    def down(*a, **k):
        raise cf.scryfall.ScryfallError("HTTP 503")

    monkeypatch.setattr(cf.scryfall, "search", down)
    rc = mod.main(["--bulk", str(FIXTURE), "--no-tagger", "--scryfall"])
    assert rc == cf.EXIT_SOURCE
    assert "HTTP 503" in capsys.readouterr().err


def test_mine_script_json_and_probe(capsys):
    mod = _script("function_mine")
    assert mod.main(["--probe", "leaves? your graveyard", "--bulk", str(FIXTURE), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["shapes"] and data["shapes"][0]["examples"]
    assert mod.main(["--family", "sacrifice", "--status", "unexplained", "--bulk", str(FIXTURE)]) == 0
    assert "0 shapes with `unexplained`" in capsys.readouterr().out


# ------------------------------------------------------------------ step 2: text scope, tables, triggers

def test_lowercase_trigger_starts_a_clause():
    text = cf.normalize(_card('Equipped creature has "Sacrifice a creature: Draw a card." '
                              "and whenever a creature you control dies, you gain 1 life."))
    assert any(c.startswith("whenever a creature you control dies") for _, c in text.clauses)


def test_adjective_run_stays_one_clause():
    text = cf.normalize(_card("Whenever another nontoken, nonartifact creature you control "
                              "dies, draw a card."))
    assert text.clauses[0][1] == ("Whenever another nontoken, nonartifact creature you "
                                  "control dies")


def test_text_scope_reads_across_sentences(catalog, named):
    tags = cf.tag(named["celebrate the harvest"], catalog)
    ev = tags["land.put.search"]
    assert ev.scope == "text" and "\nPut those cards onto the battlefield" in ev.unit
    # one sentence alone isn't the function
    lone = _card("Search your library for up to two basic land cards.")
    assert "land.put.search" not in cf.tag(lone, catalog)


def test_text_rule_explains_only_the_sentences_it_overlaps(catalog):
    # the follow-up rules reach back at most three sentences; this one is further
    card = _card("You may look at cards from your graveyard any time.\nFlying\nVigilance\n"
                 "Draw a card.\nChoose a creature card in your graveyard.\n"
                 "Put it onto the battlefield.")
    assert "graveyard.return.battlefield" in cf.tag(card, catalog)
    hits = {h.sentence: h.status for h in cf.explain(card, catalog, "graveyard")}
    assert hits["You may look at cards from your graveyard any time."] == "unexplained"


def test_known_misses_table_merges_and_validates():
    data = _base()
    data["tagger_known_misses"] = {"sacrifice.x": {"Some Card": "why it isn't"}}
    assert cf.parse_catalog(data).functions["sacrifice.x"].tagger_known_misses == {
        "Some Card": "why it isn't"}
    with pytest.raises(cf.CatalogError, match="is not a function"):
        cf.parse_catalog({**_base(), "tagger_known_misses": {"sacrifice.nope": {"A": "b"}}})
    with pytest.raises(cf.CatalogError, match="needs"):
        cf.parse_catalog({**_base(), "tagger_known_misses": {"sacrifice.x": {"A": ""}}})


def test_shipped_known_misses_table_is_read(catalog):
    # [tagger_known_misses."land.landfall.yours"] at the bottom of the catalog
    assert "Null Profusion" in catalog.functions["land.landfall.yours"].tagger_known_misses


def test_a_miss_only_ignored_wording_explains_is_not_a_gap(cards, named):
    beetle = named["mortician beetle"]
    ghouls = named["ghouls' night out"]
    cat = cf.parse_catalog({
        "family": [{"id": "dies", "probe": "\\bsacrifices\\b",
                    "ignore": [{"pattern": "sacrifices a creature", "reason": "test", "example": "X"}]}],
        "function": [{"id": "dies.x", "label": "X", "scryfall": ["o:x"], "tagger": ["t"],
                      "match": [{"pattern": "qqq"}]}]})
    cov = cf.coverage(cards, cat, tagger={"t": frozenset({beetle.oracle_id, ghouls.oracle_id})},
                      sample=0)
    assert cov.functions[0].tagger_missed == ["Ghouls' Night Out"]


def test_play_a_land_is_not_landfall(catalog, named):
    tags = cf.tag(named["burgeoning"], catalog)
    assert "land.play_trigger" in tags and "land.landfall.yours" not in tags


def test_lander_token_is_land_search(catalog):
    assert "land.put.search" in cf.tag(_card("When this creature enters, create a Lander token."),
                                       catalog)


def test_long_queries_run_in_batches():
    fn = cf.parse_catalog(_base(scryfall=["o:/" + "a" * 300 + "/", "o:/" + "b" * 300 + "/",
                                          "o:/c/"])).functions["sacrifice.x"]
    qs = cf.scryfall_queries(fn)
    assert len(qs) == 2 and all(q.endswith(cf.SCRYFALL_BASE) for q in qs)
    assert "o:/c/" in qs[1] and " or " in qs[1]
    seen = []
    cf.parity(fn, {}, {}, search=lambda q: seen.append(q) or [])
    assert seen == qs
    # Scryfall refuses a 7th regex in one query, however short
    many = cf.parse_catalog(_base(scryfall=[f"o:/{i}/" for i in range(8)])).functions["sacrifice.x"]
    assert [q.count(":/") for q in cf.scryfall_queries(many)] == [6, 2]


def test_parity_names_a_term_scryfall_ignores(catalog, cards):
    fn = cf.parse_catalog(_base(scryfall=["o:/good/", "o:/too-complex/"])).functions["sacrifice.x"]
    fetched = []

    def count(q):          # Scryfall drops the complex regex: that query matches everything
        return 33000 if "too-complex" in q else 3

    p = cf.parity(fn, {}, {}, search=lambda q: fetched.append(q) or [], count=count)
    assert p.ignored_terms == ("o:/too-complex/",)
    assert fetched == [cf._query(["o:/good/"])]          # the dropped term is never fetched
    cov = cf.Coverage(1, [cf.FunctionCoverage(fn, 0, [], [], [], [], 0, 0, [], p, [])], [])
    assert not cov.clean


def test_parity_finds_an_ignored_regex_inside_a_compound_term():
    # AND'd with t:land, a dropped regex only widens the term to every land —
    # far under the whole-corpus total — so each regex is counted on its own
    term = "(t:land o:/too-complex/)"
    fn = cf.parse_catalog(_base(scryfall=["o:/good/", term])).functions["sacrifice.x"]
    counted = []

    def count(q):
        counted.append(q)
        if "t:land" in q and "too-complex" in q:
            return 3000            # what Scryfall would answer with the regex dropped
        return 33000 if "too-complex" in q else 3

    p = cf.parity(fn, {}, {}, search=lambda q: [], count=count)
    assert p.ignored_terms == (term,)
    assert cf._query(["o:/too-complex/"]) in counted
    assert p.query == cf._query(["o:/good/"])          # the batches that ran


def test_regex_ending_in_a_colon_counts_once():
    assert cf._regex_count('o:/sacrifice [^:".]*:/') == 1
    assert cf._regex_count("(t:land o:/a: b/ -o:/c\\/d/)") == 2
    assert cf._regex_count('o:"sacrifice ~:"') == 0


def test_tokens_in_any_layout_are_not_deck_cards():
    role = {"object": "card", "layout": "flip", "oracle_id": "r", "name": "Wicked // Cursed",
            "type_line": "Token Enchantment — Aura Role // Token Enchantment — Aura Role",
            "card_faces": [{"name": "Wicked", "oracle_text": "Enchant creature"},
                           {"name": "Cursed", "oracle_text": "Enchant creature"}]}
    assert cf.card_from_scryfall(role) is None


BASIC = "search your library for a basic land card, put it onto the battlefield tapped, then shuffle."


@pytest.mark.parametrize("text, ramp, fetch", [
    # Trades itself for one land: a fetch land, not ramp.
    (f"When this land enters, sacrifice it. When you do, {BASIC}", False, True),
    (f"When this land enters, you may sacrifice it. If you do, {BASIC}", False, True),
    (f"{{2}}, {{T}}, Sacrifice this land: Destroy target nonbasic land. {BASIC.capitalize()}", False, True),
    # Sacrifices itself for two: both.
    ("When this land enters, sacrifice it. When you do, search your library for a basic Forest card and a "
     "basic Plains card, put them onto the battlefield tapped, then shuffle.", True, True),
    # Stays on the battlefield: ramp.
    (f"When this land enters, you may pay {{2}}. When you do, {BASIC}", True, False),
    (f"{{4}}, {{T}}: Scry 1. You may {BASIC}", True, False),
])
def test_a_land_that_trades_itself_for_one_land_is_not_ramp(catalog, text, ramp, fetch):
    tags = cf.tag(_card(text, name="Test Land", type_line="Land"), catalog)
    assert ("ramp.land.put" in tags, "land.put.search.fetch" in tags) == (ramp, fetch)


def test_two_abilities_are_not_read_as_one_fetch(catalog):
    text = f"{{T}}, Sacrifice this land: Draw a card.\n{{5}}, {{T}}: Scry 1. You may {BASIC}"
    assert "land.put.search.fetch" not in cf.tag(_card(text, name="Test Land", type_line="Land"), catalog)
