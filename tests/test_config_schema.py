"""Config schema + config↔docs sync validator (Phase 5c).

Models the exit-code/severity shape of scripts/audit_treatment_coverage.py but as
pytest. Guards the externalized config/families.toml so a hand-edit can't:
  - introduce an unknown predicate key (a typo like `promo_type_any_of`);
  - reference a family with no docs/sets/<anchor>.md (or vice versa) — the
    config↔docs §8 sync check that keeps rationale and rule aligned;
  - drift the loaded structure from what the selector matcher expects.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

from magic_manager import config

ROOT = Path(__file__).resolve().parent.parent
FAMILIES_TOML = ROOT / "config" / "families.toml"
DOCS_SETS = ROOT / "docs" / "sets"

# The predicate-key vocabulary is the SINGLE source of truth in config — the
# loader derives its coercion from it and the matcher references the same keys,
# so this test can't drift from either (F6). Anything else in a rule table is a
# typo / unsupported.
_KNOWN_RULE_KEYS = set(config.UNOBTAINABLE_RULE_KEYS)

# Keys that gate or describe a rule without constraining which cards it matches.
_NON_PREDICATE_KEYS = {"note", "tier", "enabled"}

# Families intentionally in config without a docs/sets doc, or vice versa.
# (Keep empty; add with a reason if a legitimate exception arises.)
_CONFIG_ONLY_OK: set[str] = set()
_DOCS_ONLY_OK: set[str] = {"_template"}  # docs/sets/_TEMPLATE.md is not a family


@pytest.fixture(scope="module")
def raw():
    with open(FAMILIES_TOML, "rb") as f:
        return tomllib.load(f)


def test_unobtainable_rules_use_only_known_keys(raw):
    bad = []
    for fam, body in (raw.get("unobtainable") or {}).items():
        for i, rule in enumerate(body.get("rules", [])):
            unknown = set(rule) - _KNOWN_RULE_KEYS
            if unknown:
                bad.append(f"{fam}[{i}]: unknown key(s) {sorted(unknown)}")
    assert not bad, "unknown predicate keys in config/families.toml:\n" + "\n".join(bad)


def test_every_unobtainable_rule_has_a_predicate(raw):
    """A rule with only `note`/`tier` and no predicate would match nothing (or,
    worse, everything if the matcher changed) — every rule must constrain
    something. `tier` is a non-predicate key (like `note`): it gates WHICH tier
    filter the rule participates in, not WHICH cards it matches."""
    predicate_keys = _KNOWN_RULE_KEYS - _NON_PREDICATE_KEYS
    empty = []
    for fam, body in (raw.get("unobtainable") or {}).items():
        for i, rule in enumerate(body.get("rules", [])):
            if not (set(rule) & predicate_keys):
                empty.append(f"{fam}[{i}]")
    assert not empty, f"unobtainable rules with no predicate: {empty}"


def test_tier_values_are_hard_or_chase(raw):
    """`tier`, when present, must be exactly 'hard' or 'chase' (the two values the
    matcher's `tiers` arg recognizes). An unrecognized tier would silently never
    match any filter — a quiet config bug."""
    bad = []
    rules = config.build_unobtainable_rules(raw)
    for fam, rlist in rules.items():
        for i, r in enumerate(rlist):
            if "tier" in r and r["tier"] not in ("hard", "chase"):
                bad.append(f"{fam}[{i}]: tier={r['tier']!r}")
    assert not bad, "unobtainable rules with an invalid tier:\n" + "\n".join(bad)


def test_loader_coerces_every_set_kind_key_to_frozenset(raw):
    """build_unobtainable_rules must coerce EVERY set-kind key (per the shared
    config.UNOBTAINABLE_RULE_KEYS vocabulary) to a frozenset and strip `note`.

    Derived from the shared vocabulary — NOT a hardcoded key list — so adding a
    new set-valued predicate key to UNOBTAINABLE_RULE_KEYS without wiring its
    coercion fails HERE instead of silently storing a raw list that crashes the
    matcher's `.issubset`/`&` at query time (the F6 silent-crash gap)."""
    set_kinds = {"promo_set", "cn_set"}
    set_keys = {k for k, kind in config.UNOBTAINABLE_RULE_KEYS.items() if kind in set_kinds}
    rules = config.build_unobtainable_rules(raw)
    proposed = config.build_unobtainable_rules(raw, enabled=False)
    for fam, rlist in rules.items():
        for r in rlist:
            assert "note" not in r, f"{fam}: note leaked into evaluated rule"
            assert "enabled" not in r, f"{fam}: enabled leaked into evaluated rule"
    for fam, rlist in [*rules.items(), *proposed.items()]:
        for r in rlist:
            for k in set_keys:
                if k in r:
                    assert isinstance(r[k], frozenset), \
                        f"{fam}.{k} is a set-kind key but was not coerced to frozenset"


def test_set_codes_is_a_lowercased_predicate_and_enabled_is_not():
    assert config.UNOBTAINABLE_RULE_KEYS["set_codes"] == "promo_set"
    assert "set_codes" not in _NON_PREDICATE_KEYS
    assert "enabled" in _NON_PREDICATE_KEYS
    out = config.build_unobtainable_rules(
        {"unobtainable": {"zzz": {"rules": [{"set_codes": ["PALA", "Pxyz"], "note": "n"}]}}})
    assert out["zzz"] == [{"set_codes": frozenset({"pala", "pxyz"})}]


def test_enabled_false_rule_is_proposed_not_active(tmp_path):
    (tmp_path / "families.toml").write_text(
        '[[unobtainable.zzzp.rules]]\n'
        'promo_types_any_of = ["stamped"]\n'
        'note = "active"\n\n'
        '[[unobtainable.zzzp.rules]]\n'
        'set_codes = ["pzzzp"]\n'
        'enabled = false\n'
        'note = "proposed"\n')
    active = config.family_unobtainable_rules(override=tmp_path)
    proposed = config.family_proposed_rules(override=tmp_path)
    assert active == {"zzzp": [{"promo_types_any_of": frozenset({"stamped"})}]}
    assert proposed == {"zzzp": [{"set_codes": frozenset({"pzzzp"}), "note": "proposed"}]}


def test_non_bool_enabled_is_a_config_error():
    with pytest.raises(config.ConfigError, match="enabled"):
        config.build_unobtainable_rules(
            {"unobtainable": {"zzz": {"rules": [{"promo_types_any_of": ["x"], "enabled": "no"}]}}})


def test_proposed_rule_never_excludes_a_card(monkeypatch):
    """A card an `enabled = false` rule would match is NOT unobtainable: the rule
    lives in FAMILY_PROPOSED_RULES only."""
    from magic_manager import selectors
    raw = {"unobtainable": {"zzzq": {"rules": [
        {"promo_types_any_of": ["stamped"], "enabled": False, "note": "p"}]}}}
    active = config.build_unobtainable_rules(raw)
    proposed = config.build_unobtainable_rules(raw, enabled=False)
    assert "zzzq" not in active
    monkeypatch.setitem(selectors.FAMILY_PROPOSED_RULES, "zzzq", proposed["zzzq"])
    monkeypatch.delitem(selectors.FAMILY_UNOBTAINABLE_RULES, "zzzq", raising=False)
    card = {"set": "pzzzq", "collector_number": "1p", "promo_types": ["stamped"]}
    assert selectors._matches_unobtainable_rule(card, proposed["zzzq"][0])  # it would match...
    assert not selectors._is_family_unobtainable(card, "zzzq")              # ...but is not active
    assert "zzzq" in selectors.FAMILY_PROPOSED_RULES


def test_committed_proposals_are_disabled_and_documented(raw):
    """Every committed `enabled = false` rule carries a note and is absent from the
    active rules; the loaded active rule count is unchanged by proposals."""
    from magic_manager import selectors
    disabled = sum(1 for body in raw["unobtainable"].values()
                   for r in body["rules"] if r.get("enabled", True) is False)
    assert disabled == sum(len(v) for v in selectors.FAMILY_PROPOSED_RULES.values())
    assert all(r.get("note") for v in selectors.FAMILY_PROPOSED_RULES.values() for r in v)
    total = sum(len(body["rules"]) for body in raw["unobtainable"].values())
    assert total - disabled == sum(len(v) for v in selectors.FAMILY_UNOBTAINABLE_RULES.values())


def test_set_codes_matcher_handles_both_card_shapes():
    from magic_manager import selectors
    rule = {"set_codes": frozenset({"pala"})}
    assert selectors._matches_unobtainable_rule({"set": "pala"}, rule)            # selector card dict
    assert selectors._matches_unobtainable_rule({"set_code": "PALA"}, rule)       # DB row dict
    assert not selectors._matches_unobtainable_rule({"set": "ala"}, rule)
    assert not selectors._matches_unobtainable_rule({}, rule)
    both = {"set_codes": frozenset({"pala"}), "collector_numbers": frozenset({"A3"})}
    assert selectors._matches_unobtainable_rule({"set": "pala", "collector_number": "A3"}, both)
    assert not selectors._matches_unobtainable_rule({"set": "pala", "collector_number": "154★"}, both)


def test_dupe_foil_values_are_lists_of_strings(raw):
    for fam, vals in (raw.get("dupe_foil") or {}).items():
        assert isinstance(vals, list), f"dupe_foil.{fam} must be a list"
        assert all(isinstance(v, str) for v in vals), f"dupe_foil.{fam} non-string entry"


def test_scenes_have_required_fields(raw):
    for fam, scenes in (raw.get("scenes") or {}).items():
        for i, sc in enumerate(scenes):
            missing = {"name", "artist", "set", "cn_lo", "cn_hi"} - set(sc)
            assert not missing, f"scenes.{fam}[{i}] missing {missing}"
            assert sc["cn_lo"] <= sc["cn_hi"], f"scenes.{fam}[{i}] cn_lo > cn_hi"


def _docs_family_anchors() -> set[str]:
    return {p.stem.lower() for p in DOCS_SETS.glob("*.md")
            if p.stem.lower() not in _DOCS_ONLY_OK}


def _docs_referencing_family_config() -> set[str]:
    """Anchors whose doc references a FAMILY_* config key — i.e. docs that claim
    a family has config. These MUST have a matching config entry (and vice
    versa) so §8 'Code refs' and config don't drift."""
    pat = re.compile(r'FAMILY_(?:DUPE_FOIL_PROMO_TYPES|UNOBTAINABLE_RULES|SCENES)'
                     r'\["([a-z0-9]+)"\]')
    out: set[str] = set()
    for p in DOCS_SETS.glob("*.md"):
        for m in pat.finditer(p.read_text(encoding="utf-8")):
            out.add(m.group(1).lower())
    return out


def test_config_families_have_docs(raw):
    """Every family configured in families.toml has a docs/sets/<anchor>.md."""
    configured = (set(raw.get("dupe_foil") or {})
                  | set(raw.get("unobtainable") or {})
                  | set(raw.get("scenes") or {}))
    docs = _docs_family_anchors()
    orphan = {f for f in configured if f not in docs} - _CONFIG_ONLY_OK
    assert not orphan, (
        f"families in config/families.toml with no docs/sets/<anchor>.md: "
        f"{sorted(orphan)} — add the doc or an exception.")


def test_docs_config_refs_have_config(raw):
    """Every family a doc's §8 claims has FAMILY_* config actually exists in
    config/families.toml — the drift guard in the other direction."""
    configured = (set(raw.get("dupe_foil") or {})
                  | set(raw.get("unobtainable") or {})
                  | set(raw.get("scenes") or {}))
    referenced = _docs_referencing_family_config()
    missing = {f for f in referenced if f not in configured} - _CONFIG_ONLY_OK
    assert not missing, (
        f"docs/sets §8 reference FAMILY_* config for families absent from "
        f"config/families.toml: {sorted(missing)} — the doc and config drifted.")


def test_extra_sets_are_recorded_in_the_family_doc(raw):
    for fam, codes in raw["extra_sets"].items():
        text = (DOCS_SETS / f"{fam}.md").read_text(encoding="utf-8")
        for code in codes:
            assert f'`[extra_sets] {fam} = ' in text and f'"{code}"' in text, f"{fam}: {code} missing from its doc §8"


# ---------- promo_types.toml ↔ baked-in default sync (F7) ----------
#
# The flat promo-type constants ship a baked-in Python default AND a committed
# config/promo_types.toml value; the file is OPTIONAL, so the two must agree or
# behavior silently depends on whether the file is present. These guards (the
# un-guarded sibling of the families.toml checks above) fail if either drifts.

PROMO_TYPES_TOML = ROOT / "config" / "promo_types.toml"

# (toml_key, the module constant that carries the baked-in default). Each
# constant is the frozenset the code binds; the committed TOML list must equal it.
_PROMO_SYNC_CASES = [
    ("excluded", "magic_manager.sets", "EXCLUDED_PROMO_TYPES"),
    ("unobtainable", "magic_manager.selectors", "UNOBTAINABLE_PROMO_TYPES"),
    ("digital_only", "magic_manager.selectors", "DIGITAL_ONLY_PROMO_TYPES"),
    ("fancy_foil", "magic_manager.treatments", "FANCY_FOIL_PROMO_TYPES"),
]


@pytest.mark.parametrize("key,module,attr", _PROMO_SYNC_CASES)
def test_promo_types_toml_matches_baked_in_default(key, module, attr):
    """The committed config/promo_types.toml value equals the module constant it
    backs — so an edit to one without the other can't silently diverge."""
    import importlib
    const = getattr(importlib.import_module(module), attr)
    with open(PROMO_TYPES_TOML, "rb") as f:
        toml_val = frozenset(str(v).lower() for v in tomllib.load(f).get(key, []))
    assert toml_val == const, (
        f"config/promo_types.toml [{key}] ({sorted(toml_val)}) diverged from "
        f"{module}.{attr} ({sorted(const)}) — update both or neither.")


# ---------- families.toml is REQUIRED, not optional (F1) ----------

def test_missing_families_toml_raises_not_silently_empty(tmp_path):
    """A config dir without families.toml makes the family loaders RAISE
    ConfigError (fatal) rather than silently returning {} and disabling
    missing-set for every family."""
    for loader in (config.family_dupe_foil, config.family_unobtainable_rules,
                   config.family_scenes):
        with pytest.raises(config.ConfigError):
            loader(override=tmp_path)


def test_unparseable_families_toml_raises(tmp_path):
    """A corrupt (unparseable) families.toml is fatal for the family loaders,
    not a silent warn-and-empty."""
    (tmp_path / "families.toml").write_text("this is = = not valid toml [[[")
    with pytest.raises(config.ConfigError):
        config.family_dupe_foil(override=tmp_path)


# ---------- override / config dir is honored (F2) ----------

def test_override_dir_yields_distinct_result(tmp_path):
    """Passing a different config dir reads THAT dir's families.toml (the parse
    cache keys on the resolved dir, so override isn't a stale-cache no-op)."""
    (tmp_path / "families.toml").write_text(
        '[[scenes.zzztest]]\n'
        'name = "T"\nartist = "N"\nset = "zzztest"\ncn_lo = 1\ncn_hi = 2\n')
    alt = config.family_scenes(override=tmp_path)
    assert set(alt) == {"zzztest"}
    # the real repo config is unaffected (distinct cache entry, not clobbered)
    assert "zzztest" not in config.family_scenes()


def test_scene_kind_is_validated(tmp_path):
    assert all(sc.get("kind", "scene") in config.SCENE_KINDS for scs in config.family_scenes().values() for sc in scs)
    (tmp_path / "families.toml").write_text(
        '[[scenes.zzzkind]]\n'
        'name = "T"\nartist = "N"\nset = "zzzkind"\ncn_lo = 1\ncn_hi = 2\nkind = "Poster"\n')
    with pytest.raises(config.ConfigError, match="kind must be one of"):
        config.family_scenes(override=tmp_path)
