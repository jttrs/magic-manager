"""Declarative config loader — the one seam between the TOML files under
``config/`` and the Python constants that used to be hard-coded in
``selectors`` / ``mtgjson`` / ``sets`` / ``treatments``.

Two tiers of config, with DIFFERENT absent-file contracts:

- ``promo_types.toml`` / ``precon.toml`` are OPTIONAL — each loader ships a
  baked-in default equal to the historical constant, so the code works with
  those files absent; a file (when present) overrides, and a parse error warns
  to stderr and falls back to the default.
- ``families.toml`` is REQUIRED — it holds 34 families of per-family rules with
  no sane baked-in fallback. If it is missing or unparseable the family loaders
  raise :class:`ConfigError` (fatal) rather than silently returning ``{}`` and
  disabling ``mm query missing-set`` / ``treatment=preferred`` for every family.
  A present-but-section-absent file is still a legitimate empty result.

The config DIRECTORY is resolved per call from (precedence) an explicit
``override`` dir → ``$MAGIC_MANAGER_CONFIG_DIR`` → ``<repo>/config``; the parse
cache keys on the resolved dir, so changing the env var / passing ``override``
yields a fresh read. NOTE: the module-level constants that consume these loaders
(``selectors.FAMILY_*``, ``sets.EXCLUDED_PROMO_TYPES``,
``mtgjson.PRECON_MODERN_TYPES``, ``treatments.FANCY_FOIL_PROMO_TYPES``) are bound
at IMPORT TIME, so a process that wants its own config dir must set
``MAGIC_MANAGER_CONFIG_DIR`` BEFORE importing those modules. Callers that need a
different dir after import call the loaders directly with ``override=``.

Family rules carry a ``note=`` rationale field so the "why" travels with the
rule (no separate prose doc to drift from); a CI check
(tests/test_config_schema.py) keeps config family keys ↔ docs/sets §8 aligned.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tomllib
from functools import lru_cache
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]

# Single source of truth for the unobtainable-rule predicate vocabulary. Maps
# each supported rule key to how build_unobtainable_rules coerces its value:
#   "promo_set"  → frozenset of lowercased strings (membership via issubset/&)
#   "cn_set"     → frozenset of raw CN strings (case-sensitive)
#   "scalar"     → passed through verbatim (e.g. border_color)
#   "tier"       → the rule's exclusion TIER, lowercased str: "hard" (absent ⇒
#                  hard) is always-excluded/never-surfaced (prerelease stamps,
#                  serialized); "chase" is excluded by default but surfaceable
#                  via `mm query missing-set --chase include|only` (premium-art
#                  tiers: surgefoil/textured/neonink/headliner showcases). NOT a
#                  predicate — it gates WHICH tier filter the rule participates
#                  in (selectors._matches_unobtainable_rule's `tiers` arg).
#   "note"       → rationale only, stripped from the evaluated rule
#   "enabled"    → bool, default true; NOT a predicate. ``enabled = false`` marks
#                  a PROPOSED rule: build_unobtainable_rules(enabled=True) (what
#                  selectors.FAMILY_UNOBTAINABLE_RULES loads) omits it, so it
#                  excludes nothing until switched on; family_proposed_rules()
#                  returns exactly those rules (with their ``note``).
# selectors._matches_unobtainable_rule consumes the predicate keys; the loader
# derives its coercion from here; tests/test_config_schema validates against it —
# so adding a key is a ONE-line change here, not a 3-site edit that can silently
# miss the frozenset coercion and crash the matcher at query time.
UNOBTAINABLE_RULE_KEYS: dict[str, str] = {
    "promo_types_any_of": "promo_set",
    "set_codes": "promo_set",
    "promo_types_all_of": "promo_set",
    "frame_effects_all_of": "promo_set",
    "collector_numbers": "cn_set",
    "border_color": "scalar",
    "tier": "tier",
    "note": "note",
    "enabled": "enabled",
}


class ConfigError(RuntimeError):
    """A REQUIRED config file is missing or unparseable."""


def config_dir(*, override: str | Path | None = None) -> Path:
    """The directory config TOML files are read from. Precedence:
    explicit ``override`` → ``$MAGIC_MANAGER_CONFIG_DIR`` → ``<repo>/config``."""
    if override is not None:
        return Path(override)
    env = os.environ.get("MAGIC_MANAGER_CONFIG_DIR")
    return Path(env) if env else _REPO_ROOT / "config"


@lru_cache(maxsize=None)
def _cached_toml(dir_str: str, name: str, required: bool) -> dict:
    """Parse ``<dir>/<name>`` once per (dir, name, required). Keyed on the
    RESOLVED dir so a changed config dir / override produces a distinct entry
    (not a stale hit). ``required`` controls the absent/unparseable contract:
    REQUIRED → raise :class:`ConfigError`; optional → warn/empty + ``{}``.
    (lru_cache does not memoize exceptions, so a required-missing file simply
    re-raises on each call.)"""
    path = Path(dir_str) / name
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except FileNotFoundError:
        if required:
            raise ConfigError(f"required config file is missing: {path}") from None
        return {}
    except tomllib.TOMLDecodeError as e:
        if required:
            raise ConfigError(f"required config file is unparseable: {path}: {e}") from e
        print(f"warn: could not parse {path} ({e!r}); using defaults", file=sys.stderr)
        return {}


def load_toml(name: str, *, override: str | Path | None = None,
              required: bool = False) -> dict:
    """Load (and cache) ``config/<name>`` from the resolved config dir. Optional
    by default (missing/bad → ``{}``); pass ``required=True`` to make an absent
    or unparseable file fatal (:class:`ConfigError`)."""
    return _cached_toml(str(config_dir(override=override)), name, required)


def _as_frozenset(value, default: frozenset[str]) -> frozenset[str]:
    """Coerce a TOML list (or absent value) into a lowercased frozenset[str]."""
    if value is None:
        return default
    if not isinstance(value, (list, tuple)):
        return default
    return frozenset(str(v).lower() for v in value)


def as_frozenset_setting(
    file_name: str, key: str, default: frozenset[str],
    *, override: str | Path | None = None,
) -> frozenset[str]:
    """Load ``config/<file_name>``'s top-level ``key`` as a lowercased
    frozenset, falling back to ``default`` when the file/key is absent. The
    one-liner module-level constants (EXCLUDED_PROMO_TYPES, etc.) use this.
    These files are OPTIONAL — the ``default`` is the baked-in historical value."""
    data = load_toml(file_name, override=override)
    return _as_frozenset(data.get(key), default)


def get_setting(file_name: str, key: str, default,
                *, override: str | Path | None = None):
    """Load ``config/<file_name>``'s top-level ``key`` verbatim (scalar/list),
    falling back to ``default`` when absent."""
    data = load_toml(file_name, override=override)
    return data.get(key, default)


def build_unobtainable_rules(raw: dict, *, enabled: bool = True) -> dict[str, list[dict]]:
    """Turn the TOML ``[[unobtainable.<fam>.rules]]`` tables into the exact
    nested shape ``selectors._matches_unobtainable_rule`` consumes:
    ``{anchor: [rule, …]}`` where each rule's set-valued predicate keys are
    rebuilt as ``frozenset`` (per :data:`UNOBTAINABLE_RULE_KEYS`).

    TOML shape (one array-of-tables per family)::

        [[unobtainable.clb.rules]]
        frame_effects_all_of = ["showcase"]
        border_color = "black"
        note = "76 D&D-rulebook showcase prints the user doesn't pursue; …"

    The ``note`` field is rationale-only (dropped from the evaluated rule). So is
    ``enabled`` (default true): only rules whose ``enabled`` equals the
    ``enabled`` argument are returned, so ``enabled = false`` rules (proposals)
    are absent from the default result. A proposed rule keeps its ``note`` under
    ``"note"`` (the matcher ignores unknown keys). A non-bool ``enabled`` raises
    :class:`ConfigError`.
    """
    out: dict[str, list[dict]] = {}
    for fam, body in (raw.get("unobtainable") or {}).items():
        rules: list[dict] = []
        for rule in (body.get("rules") or []):
            flag = rule.get("enabled", True)
            if not isinstance(flag, bool):
                raise ConfigError(
                    f"families.toml unobtainable.{fam}: enabled must be true or false, got {flag!r}")
            if flag != enabled:
                continue
            r: dict = {}
            for k, v in rule.items():
                kind = UNOBTAINABLE_RULE_KEYS.get(k)
                if kind in ("note", "enabled"):
                    if kind == "note" and not enabled:
                        r["note"] = v  # proposals keep their rationale for the UI
                    continue
                if kind == "promo_set":
                    r[k] = frozenset(str(x).lower() for x in v)
                elif kind == "cn_set":
                    r[k] = frozenset(str(x) for x in v)
                elif kind == "tier":
                    r[k] = str(v).lower()  # "hard" | "chase"; absence ⇒ hard (matcher's contract)
                else:  # "scalar" or an unknown key — pass through verbatim
                    r[k] = v
            rules.append(r)
        # A family whose rules are all proposals has no ACTIVE entry (an empty
        # table with no rules at all keeps its historical empty list).
        if rules or (enabled and not body.get("rules")):
            out[fam.lower()] = rules
    return out


def family_dupe_foil(*, override: str | Path | None = None) -> dict[str, frozenset[str]]:
    """``config/families.toml`` ``[dupe_foil]`` → ``{family: frozenset(promo_types)}``.
    An empty list is a CONFIGURED family with no dupe-foil signal (a present key),
    distinct from an absent family (unconfigured) — the preferred filter keys on
    membership, so this distinction matters. families.toml is REQUIRED: a
    missing/unparseable file raises :class:`ConfigError` rather than returning {}."""
    raw = load_toml("families.toml", override=override, required=True).get("dupe_foil") or {}
    return {k.lower(): frozenset(str(v).lower() for v in vals)
            for k, vals in raw.items()}


def family_extra_sets(*, override: str | Path | None = None) -> dict[str, frozenset[str]]:
    """``config/families.toml`` ``[extra_sets]`` → ``{family: frozenset(set codes)}``:
    member sets that count in the family whatever their set type."""
    raw = load_toml("families.toml", override=override, required=True).get("extra_sets") or {}
    return {k.lower(): frozenset(str(v).lower() for v in vals) for k, vals in raw.items()}


def family_unobtainable_rules(*, override: str | Path | None = None) -> dict[str, list[dict]]:
    """``config/families.toml`` ``[[unobtainable.<fam>.rules]]`` → the nested
    ``{family: [rule, …]}`` the selector matcher consumes (set-valued keys as
    frozensets, ``note`` stripped). families.toml is REQUIRED."""
    return build_unobtainable_rules(load_toml("families.toml", override=override, required=True))


def family_proposed_rules(*, override: str | Path | None = None) -> dict[str, list[dict]]:
    """The ``enabled = false`` rules of ``[[unobtainable.<fam>.rules]]`` — proposals
    that only a user's per-rule switch turns on. Same shape as
    :func:`family_unobtainable_rules`, plus each rule's ``note`` under ``"note"``. Families with no proposals are absent."""
    return build_unobtainable_rules(
        load_toml("families.toml", override=override, required=True), enabled=False)


def rule_id(rule: dict) -> str:
    """Stable id of an unobtainable rule: first 10 hex of SHA-1 over the canonical
    JSON of its PREDICATE keys only (``tier``/``note``/``enabled`` excluded, so
    editing a note or tier keeps a user's override; editing a predicate makes it a
    new rule). Accepts evaluated rules (frozensets) and raw TOML tables (lists,
    un-lowercased) alike — values are normalized the way the loader does."""
    canon: dict = {}
    for k, v in rule.items():
        kind = UNOBTAINABLE_RULE_KEYS.get(k)
        if kind in ("tier", "note", "enabled"):
            continue
        if kind == "promo_set":
            canon[k] = sorted(str(x).lower() for x in v)
        elif kind == "cn_set":
            canon[k] = sorted(str(x) for x in v)
        elif isinstance(v, (set, frozenset)):
            canon[k] = sorted(str(x) for x in v)
        elif isinstance(v, tuple):
            canon[k] = list(v)
        else:
            canon[k] = v
    return hashlib.sha1(json.dumps(canon, sort_keys=True).encode()).hexdigest()[:10]


def family_rule_notes(*, override: str | Path | None = None) -> dict[str, dict[str, str]]:
    """``{anchor: {rule_id: note}}`` for EVERY ``[[unobtainable.<fam>.rules]]`` rule
    (active and proposed) from the raw TOML — evaluated active rules carry no note."""
    raw = load_toml("families.toml", override=override, required=True)
    out: dict[str, dict[str, str]] = {}
    for fam, body in (raw.get("unobtainable") or {}).items():
        for rule in (body.get("rules") or []):
            note = rule.get("note")
            if note:
                out.setdefault(fam.lower(), {})[rule_id(rule)] = str(note)
    return out


SCENE_KINDS = ("scene", "poster")


def family_scenes(*, override: str | Path | None = None) -> dict[str, list[dict]]:
    """``config/families.toml`` ``[[scenes.<fam>]]`` → ``{family: [scene-dict, …]}``
    (plain dicts: name/artist/set/cn_lo/cn_hi, optional ``kind`` ∈
    :data:`SCENE_KINDS`, default scene). families.toml is REQUIRED; an unknown
    ``kind`` raises :class:`ConfigError`."""
    raw = load_toml("families.toml", override=override, required=True).get("scenes") or {}
    for fam, scenes in raw.items():
        for i, sc in enumerate(scenes):
            if sc.get("kind", "scene") not in SCENE_KINDS:
                raise ConfigError(f"families.toml scenes.{fam}[{i}]: kind must be one of {SCENE_KINDS}, got {sc['kind']!r}")
    return {k.lower(): [dict(sc) for sc in scenes] for k, scenes in raw.items()}


def collection_formats(*, override: str | Path | None = None) -> dict[str, dict]:
    """``config/collection_formats.toml`` → ``{service: format-dict}``.

    The declarative seam behind ``collection_sync.read_csv``/``write_csv``: one
    ``[<service>]`` block per external collection service (column map,
    finish/condition maps, write order, ``has_scryfall_id``, ``confidence``).
    REQUIRED — collection sync has no sane baked-in default (a column map can't
    be guessed), so a missing/unparseable file raises :class:`ConfigError`
    rather than silently disabling ``mm collection``. Service keys are
    lowercased so lookups are case-insensitive; the inner dicts are returned
    verbatim (plain TOML — collection_sync owns the interpretation)."""
    raw = load_toml("collection_formats.toml", override=override, required=True)
    return {str(k).lower(): dict(v) for k, v in raw.items() if isinstance(v, dict)}


# ---------- function_tags.toml (function groups: card functions + Tagger tags) ----------

# Baked-in default == config/function_tags.toml (OPTIONAL file; a test keeps the
# two in sync). Each root: (key, label, (function_id, …),
# ((tag_uuid, tag_slug[, keep]), …)).
_DEFAULT_FUNCTION_ROOTS: tuple[tuple[str, str, tuple[str, ...], tuple[tuple, ...]], ...] = (
    ("ramp", "Ramp",
     ("ramp.mana", "ramp.ritual", "ramp.land"),
     (("2f3e4ad7-5e60-41b4-bdbc-653f16869cf6", "ramp"), ("bb6c0ff7-302d-48ff-aee9-5cfefd44e351", "mana-dork", True))),
    ("mana-rock", "Mana rocks",
     ("ramp.mana.rock",),
     (("523a4f29-25ee-483c-8123-a8e62b62af5a", "mana-rock"),)),
    ("mana-creature", "Mana creatures",
     ("ramp.mana.creature",),
     (("bb6c0ff7-302d-48ff-aee9-5cfefd44e351", "mana-dork", True),)),
    ("land-ramp", "Land ramp",
     ("ramp.land",),
     (("8e3bf407-28b7-49ab-83d5-5a9c46b1cd79", "land-ramp"), ("88e643b3-9fd4-4f46-9f36-cb1a72a7bc3c", "extra-land"))),
    ("draw", "Card draw",
     ("draw.you", "draw.loot", "draw.wheel"),
     (("b6448c45-ce65-4848-aa98-2151e4e07437", "draw"),
      ("42313c19-8be2-47d9-9d3a-99c39725b87d", "cantrip", True))),
    ("cantrip", "Cantrip",
     (),
     (("42313c19-8be2-47d9-9d3a-99c39725b87d", "cantrip"),)),
    ("removal", "Removal",
     ("removal.target", "removal.wipe", "sacrifice.forces"),
     (("444f824c-f910-4530-9dbe-ede7a84cd7f9", "removal"), ("3fb7e4fd-5304-4120-b7c4-8a89f70ad3f0", "sweeper", True))),
    ("board-wipe", "Board wipe",
     ("removal.wipe",),
     (("3fb7e4fd-5304-4120-b7c4-8a89f70ad3f0", "sweeper", True),)),
    ("burn", "Burn",
     ("burn.damage", "removal.target.damage", "removal.wipe.damage"),
     (("0641a74c-4dd5-426d-be58-2ab86d71995d", "burn"),)),
    ("counterspell", "Counterspell",
     ("counter.spell",),
     (("690fc968-48ba-4854-a948-3db6bf19d3a9", "counterspell"),)),
    ("discard", "Discard",
     ("discard.opponent", "discard.each"),
     (("fce2f2c1-bb65-45e8-8c0a-dd66093067d7", "discard"),)),
    ("tutor", "Tutor",
     ("tutor.find", "tutor.wish", "tutor.opponent"),
     (("c768d2ec-3264-4a90-a98f-bea8467857d3", "tutor"),)),
    ("recursion", "Recursion",
     ("graveyard.return.battlefield", "graveyard.return.hand", "graveyard.return.library",
      "graveyard.self.return", "graveyard.cast_from", "land.play.from_graveyard"),
     (("82b824ad-648f-467f-a190-2e0fa9a795d2", "recursion", True),)),
    ("reanimation", "Reanimation",
     ("graveyard.return.battlefield",),
     (("524d7da0-9b4b-4567-bf38-a867673e21f3", "reanimate", True),)),
    ("mill", "Mill",
     ("mill.opponent", "mill.each", "mill.you", "mill.surveil", "mill.exile", "mill.dig"),
     (("82b4e653-20f8-44a9-ab46-621f7c49b135", "mill"),)),
    ("graveyard-hate", "Graveyard hate",
     ("graveyard.exile.hate",),
     (("486b89e1-bd1c-4cbc-8aaf-5e9249478650", "hate-graveyard", True),)),
    ("protection", "Protection",
     ("protect.give", "protect.you", "protect.prevent.fog", "protect.prevent.shield",
      "protect.prevent.source", "protect.prevent.redirect"),
     (("6e2cdc7c-b02c-4b59-a171-f93723721b79", "protection"),)),
    ("blink", "Blink",
     ("blink.others", "blink.self"),
     (("e4f2ccba-e715-40cb-8540-5a5d50a5a7bc", "flicker"),)),
    ("token-maker", "Token maker",
     ("tokens.create",),
     (("a9657a5d-e7f8-4000-a795-7a78b5fb8923", "repeatable-token-generator"), ("07808167-c4ef-4a2d-bfe9-fa38a5a9d17b", "multiple-bodies"))),
    ("counters", "+1/+1 counters",
     ("counters.place.others", "counters.trigger", "counters.matters", "counters.double", "counters.move"),
     (("c1100c9e-08bf-4845-9263-1a5f86b9005f", "gives-p1-p1-counters", True), ("aaba92d3-4e92-4ac7-9111-3576e1fc178c", "p1-p1-counters-matter", True))),
    ("anthem", "Anthem",
     ("anthem.static",),
     (("0454fcef-0118-4f10-b9d7-c071845bfbd4", "anthem"),)),
    ("combat-trick", "Combat trick",
     (),
     (("36f2a0d4-b689-4011-9750-472dd786f2de", "combat-trick"),)),
    ("evasion", "Evasion",
     ("evasion.give",),
     (("6cdeab4c-72a6-4f40-ab19-14284d6cf775", "gives-evasion"),)),
    ("haste", "Haste enabler",
     ("haste.give",),
     (("702286e6-707d-4adb-9a98-21de8ca13519", "gives-haste"),)),
    ("extra-combat", "Extra combat",
     (),
     (("b0fb4bcb-d667-4799-9eee-7071c69bcd55", "extra-combat-phase"),)),
    ("sac-outlet", "Sac outlet",
     ("sacrifice.outlet",),
     (("c7bd55a7-1ea0-49da-b25e-0be470fbe8ec", "sacrifice-outlet"),)),
    ("death-trigger", "Death trigger",
     ("dies.trigger.yours", "dies.trigger.opponent", "dies.trigger.any", "dies.trigger.self",
      "dies.trigger.attached", "dies.trigger.damaged", "dies.trigger.delayed", "dies.trigger.doubler"),
     (("3bcd7cdd-61ca-42dd-adc5-1a695eaec2d2", "death-trigger"),)),
    ("lifegain", "Lifegain",
     ("lifegain.gain", "lifegain.drain", "lifegain.lifelink", "lifegain.food"),
     (("4caab3cc-1d60-44fb-a26a-cc833bc67c97", "lifegain"),)),
    ("cost-reduction", "Cost reduction",
     ("ramp.reduce",),
     (("1a8e9788-b694-4330-a1a4-1aed6183bd57", "cost-reducer"),)),
    ("mana-sink", "Mana sink",
     (),
     (("ef02b1a3-a5ae-4d8a-86ca-302d6f477744", "mana-sink"),)),
    ("utility-land", "Utility land",
     (),
     (("5e708c4d-9992-431e-afe1-fb5af05b2ea3", "utility-land"),)),
)
_DEFAULT_PREVIEW_LIMIT = 6
_DEFAULT_PREVIEW_EXCLUDE: tuple[str, ...] = (
    "card-names", "cycle", "flavors-of-vanilla", "type-errata", "unique-type-line",
    "triggered-ability", "activated-ability", "cheaper-than-mv",
    "more-expensive-than-mv", "staple-with-set-s-mechanic", "token-errata",
    "single-target-instant-sorcery", "drawback", "meme",
)


def function_tags(*, override: str | Path | None = None) -> dict:
    """``config/function_tags.toml`` → ``{"roots": [{key,label,functions:[id…],
    tags:[{id,slug,keep}]}],
    "preview_limit": int, "preview_exclude": [slug…]}``. OPTIONAL: a missing or
    unparseable file (or an absent key) falls back to the baked-in default."""
    raw = load_toml("function_tags.toml", override=override)
    roots = raw.get("roots")
    if not isinstance(roots, list) or not roots:
        roots = [{"key": k, "label": lbl, "functions": list(fns),
                  "tags": [{"id": t[0], "slug": t[1], "keep": len(t) > 2} for t in tags]}
                 for k, lbl, fns, tags in _DEFAULT_FUNCTION_ROOTS]
    else:
        roots = [{"key": str(r["key"]), "label": str(r.get("label") or r["key"]),
                  "functions": [str(f) for f in r.get("functions") or []],
                  "tags": [{"id": str(t.get("id") or ""), "slug": str(t.get("slug") or ""),
                            "keep": bool(t.get("keep"))}
                           for t in (r.get("tags") or [])]}
                 for r in roots if isinstance(r, dict) and r.get("key")]
    limit = raw.get("preview_limit", _DEFAULT_PREVIEW_LIMIT)
    exclude = raw.get("preview_exclude", list(_DEFAULT_PREVIEW_EXCLUDE))
    return {"roots": roots, "preview_limit": int(limit),
            "preview_exclude": [str(s) for s in exclude]}
