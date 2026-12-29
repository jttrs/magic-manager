"""The ONE answer to "does this printing belong to the family?".

Collection (``collection_view.family_cards``), generated checklists
(``sets.write_master_list_*``) and missing lists (``missing.missing_printings``)
all ask :class:`FamilyPrints`; none keeps exclusions of its own. A printing
belongs unless it is:

* a token (unless the caller asked for tokens);
* a meld back (no such product: it is the back of a front half);
* digital-only, or serialized while serialized prints are left out;
* in a member set whose type doesn't count (``sets.set_counts``: the user's
  "What counts" set types, plus the ``[extra_sets]`` a family names);
* a variant copy the user leaves out (``sets.variant_hidden``: stamped, white
  border, …), unless a family rule they set to Count/Chase brings it back. White
  isn't a variant in a set printed that way (:func:`white_bordered_sets`) unless
  the user set that kind to hide;
* covered by one of the family's hard-tier rules.

A configured scene panel yields only to the first three: a scene is incomplete
without every panel.

What each surface adds, and why (nothing else may differ):

* **Collection** also shows every printing you own, whatever the rules say.
* **Checklists** let the caller name the sets (``--only`` / ``--include``), and a
  ``modify`` sheet keeps what you own in them, since it edits those counts.
* **Missing lists** narrow to what is worth buying (rarity, treatment dupes,
  chase tier, :func:`never_missing`). They also keep Japan showcase prints
  (:data:`MISSING_KEEPS_KINDS`): the owner wants them listed as missing but not
  seeded on checklists (``docs/sets/eoe.md`` §5). They never name serialized
  prints, even when the user shows them: a numbered 1-of-N copy isn't something to
  shop for. Asking for chase prints
  (``chase=include|only``) lists all of the family's chase tier, also those of a
  variant kind that is left out (DFT's yellow-bordered First Place foils).
"""
from __future__ import annotations

from collections.abc import Iterable

from . import collection_prefs, config, db, scryfall, selectors as sel_mod, sets as sets_mod, util

_HARD_TIER = frozenset({"hard"})

# Variant kinds left out of Collection and checklists by default that missing lists
# still name. A kind the user explicitly set to "hide" stays hidden there too.
MISSING_KEEPS_KINDS = frozenset({"japan_showcase"})

# Foil sheets the owner never counts as missing, in any family (config/promo_types.toml).
NEVER_MISSING_FOILS: frozenset[str] = config.as_frozenset_setting(
    "promo_types.toml", "never_missing", frozenset({"surgefoil"}))


def scenes_configured(family: str) -> list[dict]:
    """The family's scene config, in config order (empty when none)."""
    return list(sel_mod.FAMILY_SCENES.get(family.lower(), []))


def scene_of(scenes: list[dict], set_code: str, collector_number: str) -> dict | None:
    """The scene a printing belongs to: same set, a plain-numeric collector
    number inside ``[cn_lo, cn_hi]`` (variant suffixes like ``731z`` never match)."""
    if not collector_number.isdigit():
        return None
    cn = int(collector_number)
    sc_set = set_code.lower()
    for sc in scenes:
        if str(sc["set"]).lower() == sc_set and int(sc["cn_lo"]) <= cn <= int(sc["cn_hi"]):
            return sc
    return None


def meld_back_names(codes: Iterable[str]) -> set[str]:
    """Names that exist in these sets only as the back of a meld pair (FIN's
    Ragnarok ``99b``): every printing has a ``b`` collector number, and its layout
    is ``meld`` (or not known yet). A real card numbered ``b`` (SLD ``1012b``) isn't one."""
    codes = [c.lower() for c in codes]
    marks = ",".join("?" for _ in codes)
    with db.connect() as conn:
        return {r[0] for r in conn.execute(
            f"SELECT name FROM cards WHERE set_code IN ({marks}) GROUP BY name "
            "HAVING SUM(substr(COALESCE(collector_number, ''), -1) <> 'b') = 0 "
            "AND SUM(COALESCE(layout, 'meld') <> 'meld') = 0", codes)}


def never_missing(card: dict, anchor: str) -> bool:
    """True for a printing that exists only as a foil the owner doesn't collect
    (surge foil). One that also comes in nonfoil still counts through that copy, and
    so does one a family rule the user set to Count/Chase names."""
    if not NEVER_MISSING_FOILS & set(util.decode_json_list(card.get("promo_types"))):
        return False
    if "nonfoil" in util.decode_json_list(card.get("finishes")):
        return False
    return not sel_mod.family_rule_keeps_print(card, anchor)


def white_bordered_sets(codes: Iterable[str]) -> set[str]:
    """The sets where white is an ordinary border (Revised to Ninth Edition, Portal
    Three Kingdoms, MB2's white-bordered sheet), not a variant copy: at least a quarter
    of the set has it. Elsewhere it's a handful of prints (5% at most)."""
    codes = [c.lower() for c in codes]
    marks = ",".join("?" for _ in codes)
    with db.connect() as conn:
        return {r[0].lower() for r in conn.execute(
            f"SELECT set_code FROM cards WHERE set_code IN ({marks}) GROUP BY set_code "
            "HAVING 4 * SUM(COALESCE(border_color, '') = 'white') >= COUNT(*)", codes)}


class FamilyPrints:
    """The belongs-to-the-family rule for one family and the bound user.

    ``codes`` are the family's set codes. ``any_set`` skips the set-type test (the
    caller named the sets itself). ``variants``: ``None`` = the user's settings,
    ``False`` = the shipped defaults. ``for_missing`` applies the missing lists'
    written exceptions to the variant rule."""

    def __init__(self, anchor: str, codes: Iterable[str], *, tokens: bool = False,
                 any_set: bool = False, variants: bool | None = None, for_missing: bool = False):
        self.anchor = anchor.lower()
        self.tokens = tokens
        self.any_set = any_set
        self.prefs = collection_prefs.get()
        self.kinds = collection_prefs.variant_kind_overrides() if variants is None else {}
        self.shipped_variants = variants is False
        self.scenes = scenes_configured(self.anchor)
        codes = list(codes)
        self.meld_backs = meld_back_names(codes)
        self.white_sets = white_bordered_sets(codes)
        self.set_types = {} if any_set else {
            s["code"].lower(): s.get("set_type") for s in scryfall.all_sets()}
        if for_missing:
            keep = set(MISSING_KEEPS_KINDS)
            if self.prefs.datestamped == "show":  # the user's own missing-list setting
                keep.add("prerelease")
            self.kinds = {**dict.fromkeys(keep, "show"), **self.kinds}

    def variant_out(self, card: dict) -> bool:
        """True if ``card`` is a variant copy left out for this user."""
        signals = card
        if (card.get("border_color") == "white" and self.kinds.get("white_border") != "hide"
                and (card.get("set") or card.get("set_code") or "").lower() in self.white_sets):
            signals = {**card, "border_color": None}
        if self.shipped_variants:
            return sets_mod.is_excluded_variant(signals)
        return (sets_mod.variant_hidden(signals, self.prefs, self.kinds)
                and not sel_mod.family_rule_keeps_print(card, self.anchor))

    def belongs(self, card: dict) -> bool:
        code = (card.get("set") or card.get("set_code") or "").lower()
        is_token = bool(card.get("is_token"))
        if (is_token and not self.tokens) or card.get("name") in self.meld_backs:
            return False
        if sel_mod._is_digital_only(card) and (
                sel_mod._is_digital_only_except_serialized(card) or self.variant_out(card)):
            return False
        if scene_of(self.scenes, code, card.get("collector_number") or ""):
            return True
        if not (self.any_set or is_token
                or sets_mod.set_counts(code, self.anchor, self.set_types.get(code), self.prefs.set_types)):
            return False
        return not self.variant_out(card) and not sel_mod._is_family_unobtainable(card, self.anchor, _HARD_TIER)
