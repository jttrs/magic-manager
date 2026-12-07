"""Set resolution, syncing, and the fillable master-list XLSX builder.

A "set" in Magic isn't always one Scryfall set code. "Final Fantasy" is the
parent expansion ``fin`` plus 8 sibling/child sets (commander, masterpiece,
promos, art series, etc.). The resolver returns the parent + every set whose
``parent_set_code`` traces back to it.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from . import config as _config, db, scryfall, util


RARITY_ORDER = {
    "mythic":   0,
    "rare":     1,
    "uncommon": 2,
    "common":   3,
    "bonus":    4,
    "special":  5,
}


# Set types that count as "things players actively collect" for the default
# inventory bundle. Tokens and memorabilia (art series, scene boxes) are off
# by default; explicitly opt them in via include_kinds.
#
# `eternal` is the set_type for the "Jumpstart-analog" Eternal products that
# ship alongside a modern UB release (e.g. `tle` for Avatar, `tmc` for TMNT).
# Their cards appear in Collector/Play Boosters for the family, so they are
# part of the collectable family by user direction — always included.
DEFAULT_INVENTORY_SET_TYPES = frozenset({"expansion", "commander", "masterpiece", "promo", "eternal"})


# Per V1.5 user direction: prerelease promos, store-stamped promos,
# japanshowcase variants, serialized cards, and weird-border variants are
# excluded from default master-list output so the user only sees printings
# they actually catalog. Toggled by --include-variants on master-list.
EXCLUDED_BORDERS = frozenset({"white", "yellow"})
# Prerelease/store-stamped/japanshowcase/serialized + Arena/Alchemy rebalanced
# (digital-only, no physical counterpart) prints are dropped from default
# master-list output. Externalized to config/promo_types.toml ([excluded]) with
# the baked-in default below so the code works with no config file. Mirrors
# selectors.DIGITAL_ONLY_PROMO_TYPES on the missing-set side.
_EXCLUDED_PROMO_TYPES_DEFAULT = frozenset({
    "prerelease", "datestamped", "stamped", "promopack",
    "japanshowcase", "serialized", "rebalanced", "alchemy",
})
EXCLUDED_PROMO_TYPES = _config.as_frozenset_setting(
    "promo_types.toml", "excluded", _EXCLUDED_PROMO_TYPES_DEFAULT)


def _variant_signals(card_row) -> list[tuple[str, str]]:
    """The excluded signals on a card row (sqlite Row or Scryfall dict): ``("border",
    colour)`` and ``("promo", type)``. A bad promo_types JSON reads as none."""
    def get(k):
        return card_row[k] if hasattr(card_row, "keys") else card_row.get(k)

    signals: list[tuple[str, str]] = []
    bc = get("border_color")
    if bc and str(bc).lower() in EXCLUDED_BORDERS:
        signals.append(("border", str(bc).lower()))
    raw_pt = get("promo_types")
    if raw_pt is None:
        return signals
    # promo_types is a JSON-encoded list in our DB rows but a real list in
    # the Scryfall response — handle both.
    if isinstance(raw_pt, str):
        import json as _json
        try:
            pts = _json.loads(raw_pt)
        except _json.JSONDecodeError:
            return signals
    else:
        pts = raw_pt
    signals.extend(("promo", p) for p in (pts or []) if p in EXCLUDED_PROMO_TYPES)
    return signals


def is_excluded_variant(card_row) -> bool:
    """Return True if a card row should be filtered from default master-list
    output. Operates on either a sqlite Row or a Scryfall API dict.

    The filter intentionally errs on the side of exclusion — if a card has
    ANY of the excluded promo_types or borders, it's out. The user-facing
    effect is "the master list shows the printings I'd want to catalog,
    nothing else."
    """
    return bool(_variant_signals(card_row))


# The variant groups a user can set one by one (Settings → What counts → Variant
# prints): (key, label, signals), a signal being ("border", colour) or ("promo", type).
# Other EXCLUDED_PROMO_TYPES (rebalanced, alchemy, ...) have no kind and follow the group.
VARIANT_KINDS: tuple[tuple[str, str, tuple[tuple[str, str], ...]], ...] = (
    ("white_border", "White border", (("border", "white"),)),
    ("yellow_border", "Yellow border", (("border", "yellow"),)),
    ("prerelease", "Prerelease and date-stamped", (("promo", "prerelease"), ("promo", "datestamped"))),
    ("promo_pack", "Promo Pack stamped", (("promo", "stamped"), ("promo", "promopack"))),
    ("japan_showcase", "Japan showcase", (("promo", "japanshowcase"),)),
    ("serialized", "Serialized", (("promo", "serialized"),)),
)
_KIND_OF_SIGNAL = {sig: key for key, _label, sigs in VARIANT_KINDS for sig in sigs}


def variant_hidden(card_row, prefs, kind_overrides: dict) -> bool:
    """True if ``card_row`` (sqlite Row or Scryfall dict) is left out as a variant
    print for this user. Each excluded signal with a kind is judged by that kind's
    override: any explicit ``hide`` hides; else an explicit ``show`` brings the card
    back, unless it also carries a signal with no kind (rebalanced, alchemy), which
    keeps following the group (``prefs.variant_prints``). With no overrides and the
    group on hide this equals :func:`is_excluded_variant`."""
    signals = _variant_signals(card_row)
    states = [kind_overrides.get(_KIND_OF_SIGNAL.get(sig)) for sig in signals]
    if "hide" in states:
        return True
    group_hide = prefs.variant_prints != "show"
    if "show" in states and all(_KIND_OF_SIGNAL.get(sig) for sig in signals):
        return False
    return group_hide and bool(signals)


@dataclass
class ResolvedSet:
    code: str           # anchor set code, e.g. "fin"
    name: str           # display name, e.g. "Final Fantasy"
    related: list[dict] # all sets in the family, anchor first

    @property
    def all_codes(self) -> list[str]:
        return [s["code"] for s in self.related]

    def filtered_codes(self, *, include_kinds: Iterable[str] = ()) -> list[str]:
        """Codes in the family whose ``set_type`` is in the default inventory
        bundle (expansion / commander / masterpiece / promo / eternal),
        expanded by ``include_kinds`` (e.g. ``{"token", "memorabilia"}``).

        The anchor is always included regardless — naming a token set
        explicitly should still produce that set in the output.
        """
        from . import collection_prefs
        allowed = set(collection_prefs.get().set_types) | set(include_kinds)
        out: list[str] = []
        for s in self.related:
            if s["code"] == self.code or s.get("set_type") in allowed:
                out.append(s["code"])
        return out

    @property
    def filtered_related(self) -> list[dict]:
        codes = set(self.filtered_codes())
        return [s for s in self.related if s["code"] in codes]


# ---------- name resolution ----------

def resolve(name_or_code: str) -> ResolvedSet:
    """Resolve to a specific Scryfall set (the "anchor") plus everything in
    its family tree.

    If the user names a specific child set ("Final Fantasy: Through the Ages"
    or ``fca``), the anchor is that set — ``--include-related`` then expands
    to the parent + all siblings. If they name a parent ("Final Fantasy" or
    ``fin``), the anchor is the parent.
    """
    needle = name_or_code.strip().lower()
    all_sets = scryfall.all_sets()
    by_code = {s["code"].lower(): s for s in all_sets}

    if needle in by_code:
        anchor = by_code[needle]
    else:
        candidates = [s for s in all_sets if s["name"].lower() == needle]
        if not candidates:
            candidates = [s for s in all_sets if needle in s["name"].lower()]
        if not candidates:
            raise LookupError(f"no Scryfall set matches {name_or_code!r}")
        # Prefer parents when there's ambiguity, otherwise take the first hit.
        parents = [s for s in candidates if not s.get("parent_set_code")]
        anchor = parents[0] if parents else candidates[0]

    # The "family" is the parent + every set whose ancestry chains back to it.
    parent = _walk_to_parent(by_code, anchor)
    related = [parent] + _descendants_of(all_sets, parent["code"])
    # Move the anchor to the front so callers/UIs can show it first.
    related = [anchor] + [s for s in related if s["code"] != anchor["code"]]
    return ResolvedSet(code=anchor["code"], name=anchor["name"], related=related)


PAPER_FAMILY_SET_TYPES = frozenset({"expansion", "core", "masters", "commander", "draft_innovation",
                                    "funny", "starter", "duel_deck", "from_the_vault", "spellbook",
                                    "premium_deck", "box", "masterpiece", "arsenal"})


def paper_families() -> list[dict]:
    """Every top-level paper set family (no parent, not digital, a playable
    set type), newest first: ``{value, label, year}`` with ``value`` the
    lowercase family code — the one list a family picker offers."""
    out = [
        {"value": s["code"].lower(), "label": s["name"], "year": (s.get("released_at") or "")[:4] or None}
        for s in scryfall.all_sets()
        if not s.get("parent_set_code") and not s.get("digital") and s.get("set_type") in PAPER_FAMILY_SET_TYPES
    ]
    out.sort(key=lambda o: (o["year"] or "", o["label"]), reverse=True)
    return out


def family_root(code: str, *, by_code: dict | None = None) -> str | None:
    """Lowercase root code of ``code``'s family (Scryfall parent chain walked to
    the top), or None for a code Scryfall doesn't list. Pass ``by_code``
    (``{code: set}``) when calling in a loop."""
    if by_code is None:
        by_code = {s["code"].lower(): s for s in scryfall.all_sets()}
    start = by_code.get((code or "").lower())
    return _walk_to_parent(by_code, start)["code"].lower() if start else None


def owned_family_roots(*, conn=None) -> set[str]:
    """Lowercase root codes (Scryfall parent chain walked to the top) of every
    set you own a copy from — cheap: one query + the cached set list."""
    by_code = {s["code"].lower(): s for s in scryfall.all_sets()}
    with db.transaction(conn) as c:
        codes = [r[0].lower() for r in c.execute(
            "SELECT DISTINCT c.set_code FROM cards c JOIN inventory i ON i.scryfall_id = c.scryfall_id "
            "WHERE i.quantity > 0 AND c.set_code IS NOT NULL")]
    return {r for code in codes if (r := family_root(code, by_code=by_code))}


def _walk_to_parent(by_code: dict, start: dict) -> dict:
    cur = start
    while cur.get("parent_set_code"):
        nxt = by_code.get(cur["parent_set_code"])
        if not nxt or nxt["code"] == cur["code"]:
            break
        cur = nxt
    return cur


def _descendants_of(all_sets: list[dict], parent_code: str) -> list[dict]:
    """All sets whose parent_set_code chains back to ``parent_code``."""
    by_code = {s["code"]: s for s in all_sets}
    out: list[dict] = []
    for s in all_sets:
        if s["code"] == parent_code:
            continue
        cur = s
        while cur.get("parent_set_code"):
            if cur["parent_set_code"] == parent_code:
                out.append(s)
                break
            cur = by_code.get(cur["parent_set_code"])
            if not cur:
                break
    return out


# ---------- syncing ----------

class SyncBatchError(RuntimeError):
    """Raised when a Scryfall batch fails mid-``sync``.

    Because ``sync`` commits each batch in its own transaction, the batches
    BEFORE the failing one are already persisted — this error carries where we
    stopped (``batch_index`` of ``batch_count``, ``cards_done`` already written,
    the ``failed_codes`` in the aborted batch) so the caller can report partial
    progress and tell the user it's safe to re-run. The original Scryfall/DB
    error is chained (``__cause__``).
    """

    def __init__(self, *, batch_index: int, batch_count: int,
                 cards_done: int, failed_codes: list[str]):
        self.batch_index = batch_index
        self.batch_count = batch_count
        self.cards_done = cards_done
        self.failed_codes = failed_codes
        super().__init__(
            f"sync stopped at batch {batch_index}/{batch_count} after "
            f"{cards_done} card(s); failed batch: {' '.join(failed_codes)}"
        )


def sync(set_codes: Iterable[str], *, progress=None) -> int:
    """Pull every printing in ``set_codes`` into the cards table. Returns rows synced.

    English-only: sets that ship only in non-English (e.g. ``rfin`` regional
    promos which are JP-only) will simply have zero rows imported. The user
    catalogs English copies; non-English-only prints don't belong in the checklist.

    Resilient to mid-run failures: each Scryfall batch commits in its OWN
    transaction (one ``db.connect()`` per batch), so a transient failure on a
    later batch does NOT discard the batches that already succeeded. On such a
    failure this raises :class:`SyncBatchError` (carrying how far it got) rather
    than continuing — the completed batches are committed and a re-run (cheap,
    24h Scryfall cache) only redoes the tail. ``cards`` is a re-derivable
    projection with no cross-row invariant, so per-batch commit is safe here
    (unlike ``import_precon``, whose single transaction prevents orphan rows).

    ``progress``, if given, is called ``progress(batch_index, batch_count,
    cards_done)`` after each batch commits — lets a long run (e.g. ``set
    sync-all``) show liveness. Optional and additive; existing callers unaffected.
    """
    codes = [c.lower() for c in set_codes]
    if not codes:
        return 0
    # Build a single search query per batch using `or` so we paginate once.
    # ``lang:en`` filters out the Japanese-only rfin J1/J2 prints (and any future
    # non-English variants Scryfall adds to a release). Cap the codes-per-query so
    # a very large set list (e.g. the all-sets precon catalog's ~180 sets, or
    # `set sync-all`'s ~336) can't build a Scryfall query string past its length
    # limit — batch and sum instead.
    _MAX_CODES_PER_QUERY = 60
    priced_at = db._utcnow_iso()  # one fetch-time stamp shared across this sync run
    batches = [codes[i:i + _MAX_CODES_PER_QUERY]
               for i in range(0, len(codes), _MAX_CODES_PER_QUERY)]
    n = 0
    try:  # price history: only owned families are recorded; never breaks a sync
        from . import price_history
        history_roots = owned_family_roots()
    except Exception:  # noqa: BLE001
        price_history, history_roots = None, set()
    for bi, batch in enumerate(batches, start=1):
        query = "(" + " or ".join(f"e:{c}" for c in batch) + ") lang:en"
        try:
            # One transaction PER batch: db.connect() commits on clean exit, so a
            # completed batch is durable before the next one starts. (Per-batch
            # db.connect() re-runs _ensure_schema each time, but that's idempotent
            # CREATE-IF-NOT-EXISTS work — negligible vs. the network fetch.)
            with db.connect() as conn:
                fetched: list[dict] = []
                for card in scryfall.search(query, unique="prints"):
                    db.upsert_card(conn, card, priced_at=priced_at)
                    fetched.append(card)
                    n += 1
                if price_history is not None and history_roots:
                    try:
                        price_history.record_sync_prices(
                            conn, fetched, day=priced_at[:10], roots=history_roots)
                    except Exception:  # noqa: BLE001 — history is a bonus, never a sync failure
                        pass
                if (partial := _partial_codes(conn)) & set(batch):
                    _save_partial_codes(conn, partial - set(batch))  # pulled whole now
        except Exception as e:
            # Prior batches are already committed. Surface where we stopped and
            # re-raise so the caller (and process exit code) still see the failure.
            raise SyncBatchError(batch_index=bi, batch_count=len(batches),
                                 cards_done=n, failed_codes=batch) from e
        if progress is not None:
            progress(bi, len(batches), n)
    return n


# ---------- master-list seeding + XLSX emit ----------

def _drop_variants(rows: list, include_variants: bool | None) -> list:
    """Master-list variant filter: True keeps every print, False applies
    :func:`is_excluded_variant`, None applies the bound user's variant settings."""
    if include_variants:
        return rows
    if include_variants is None:
        from . import collection_prefs
        prefs, kinds = collection_prefs.get(), collection_prefs.variant_kind_overrides()
        return [r for r in rows if not variant_hidden(r, prefs, kinds)]
    return [r for r in rows if not is_excluded_variant(r)]


def register_set_target(anchor_code: str, related_codes: Iterable[str], *,
                        include_variants: bool | None = False,
                        rarity_filter: Iterable[str] | None = None) -> dict:
    """Insert (or update) a set_targets row recording user intent to track a set.

    The set's universe of printings lives in the cards table — set_targets
    just records "I'm tracking this anchor + family" for `set:CODE missing`
    queries. Replaces V1's seed-rows-at-qty-0 pattern.

    Returns ``{"action": "inserted"|"updated", "anchor_code": str,
    "related_codes": list[str]}``.
    """
    import json as _json
    if include_variants is None:  # follow the user's Variant prints group
        from . import collection_prefs
        include_variants = collection_prefs.get().variant_prints == "show"
    anchor = anchor_code.lower()
    codes = sorted({c.lower() for c in related_codes})
    if not codes:
        codes = [anchor]
    rarities = sorted({r.lower() for r in (rarity_filter or []) if r}) or None
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with db.connect() as conn:
        existing = conn.execute(
            "SELECT 1 FROM set_targets WHERE anchor_code = ?", (anchor,)
        ).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE set_targets
                SET related_codes = ?, include_variants = ?, rarity_filter = ?, updated_at = ?
                WHERE anchor_code = ?
                """,
                (_json.dumps(codes), 1 if include_variants else 0,
                 _json.dumps(rarities) if rarities else None, now, anchor),
            )
            action = "updated"
        else:
            conn.execute(
                """
                INSERT INTO set_targets
                  (anchor_code, related_codes, include_variants, rarity_filter, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (anchor, _json.dumps(codes), 1 if include_variants else 0,
                 _json.dumps(rarities) if rarities else None, now, now),
            )
            action = "inserted"
    return {"action": action, "anchor_code": anchor, "related_codes": codes}


def _add_mode_banner_sheet(wb, mode: str) -> None:
    """Prepend a visible, colored ``README`` sheet stating the checklist's
    ingest semantics, so the danger of a ``modify`` file is legible the moment
    it's opened — not just implied by the filename token.

    Kept as a separate sheet (not a banner row) so the ``checklist`` grid,
    its row-2 freeze/validation ranges, and the parser (which reads row 1 as
    the header) are all untouched. The checklist sheet is left active so the
    user still lands on the data; this sheet sits first in the tab order.
    """
    from openpyxl.styles import Alignment, Font, PatternFill

    banner = wb.create_sheet("README", 0)  # index 0 → first tab
    if mode == "modify":
        banner.sheet_properties.tabColor = "C00000"  # red tab
        lines = [
            "⚠  MODIFY CHECKLIST — read before editing",
            "",
            "Ingesting this file SETS each row to the quantity shown.",
            "The pre-filled numbers are your CURRENT collection.",
            "Editing a number changes your collection by the difference",
            "(3 → 5 adds 2;  3 → 1 removes 2;  set to 0 to zero that row).",
            "",
            "Rows you DON'T touch are left alone — this is not a wipe.",
            "At ingest you'll be asked whether to also zero in-partition",
            "rows that are absent from the file (only say yes for a full audit).",
        ]
    else:
        banner.sheet_properties.tabColor = "548235"  # green tab
        lines = [
            "ADD CHECKLIST — new acquisitions",
            "",
            "Cells start blank. Ingesting this file ADDS the quantities you",
            "enter to your existing collection. It can only increase counts —",
            "it never overwrites or removes anything. Safe for booster packs,",
            "precons, trade-ins, and anything you just picked up.",
        ]
    title_font = Font(bold=True, size=13, color="FFFFFF")
    title_fill = PatternFill(start_color=("C00000" if mode == "modify" else "548235"),
                             end_color=("C00000" if mode == "modify" else "548235"),
                             fill_type="solid")
    for i, text in enumerate(lines, start=1):
        cell = banner.cell(row=i, column=1, value=text)
        if i == 1:
            cell.font = title_font
            cell.fill = title_fill
        cell.alignment = Alignment(horizontal="left", vertical="center")
    banner.column_dimensions["A"].width = 68
    # Inserting at index 0 shifts the active-sheet pointer onto README. Restore
    # the checklist sheet as active so the user still lands on the data grid,
    # with README sitting first in the tab order as an unmissable heads-up.
    if "checklist" in wb.sheetnames:
        wb.active = wb.sheetnames.index("checklist")


def write_master_list_xlsx(set_codes: Iterable[str], out_path: Path,
                           include_tokens: bool = False,
                           prepopulate_from_inventory: bool = True,
                           rarity_filter: Iterable[str] | None = None,
                           anchor_code: str | None = None,
                           slug: str | None = None,
                           include_variants: bool | None = False,
                           mode: str = "add") -> tuple[int, int]:
    """Emit a fillable XLSX of every printing in ``set_codes``.

    When ``prepopulate_from_inventory`` is True (default), qty cells are
    pre-filled from the ``inventory`` table for printings the user already
    owns, so resuming after an ingest doesn't lose visible progress.

    When ``rarity_filter`` is given (case-insensitive iterable of rarities),
    only printings with one of those rarities are emitted.

    A hidden ``_meta`` sheet is always written so ingest can recover scope
    later: ``anchor_code``, ``set_codes``, ``rarity_filter``, ``slug``,
    ``generated_at``, ``magic_manager_version``.

    Returns ``(rows_written, cells_prefilled)``.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    from . import __version__

    codes = [c.lower() for c in set_codes]
    if not codes:
        raise ValueError("no set codes provided")

    rarity_set: set[str] | None = None
    if rarity_filter is not None:
        rarity_set = {r.lower() for r in rarity_filter if r and str(r).strip()}
        if not rarity_set:
            rarity_set = None  # treat empty list as "no filter"

    placeholders = ",".join("?" for _ in codes)
    with db.connect() as conn:
        rows = conn.execute(
            f"""
            SELECT scryfall_id, set_code, collector_number, name, flavor_name,
                   rarity, mana_cost, cmc, prices_usd, prices_usd_foil, is_token,
                   scryfall_uri, frame_effects, promo_types, border_color,
                   full_art, color_identity
            FROM cards
            WHERE set_code IN ({placeholders})
            ORDER BY 1, 2
            """,
            codes,
        ).fetchall()

        # (scryfall_id, finish) -> quantity (from inventory; only printings
        # in this set's family will actually be looked up by the loop below).
        prepop: dict[tuple[str, str], int] = {}
        if prepopulate_from_inventory:
            for r in conn.execute(
                "SELECT scryfall_id, finish, quantity FROM inventory"
            ).fetchall():
                prepop[(r["scryfall_id"], r["finish"])] = r["quantity"]

    if not include_tokens:
        rows = [r for r in rows if not r["is_token"]]
    rows = _drop_variants(rows, include_variants)
    if rarity_set is not None:
        rows = [r for r in rows if (r["rarity"] or "").lower() in rarity_set]

    # Sort: set code, then rarity (mythic→…→special), then collector_number
    # asc. Collector numbers within a set already run in color order
    # (C W U B R G M) natively, so no explicit color sort is needed — CN
    # gives it for free while also keeping cards physically contiguous.
    def cn_sortkey(cn: str) -> tuple:
        m = re.match(r"^(\d+)(.*)$", cn or "")
        if m:
            return (int(m.group(1)), m.group(2))
        return (10**9, cn or "")

    rows = sorted(
        rows,
        key=lambda r: (
            r["set_code"],
            RARITY_ORDER.get((r["rarity"] or "").lower(), 99),
            cn_sortkey(r["collector_number"]),
        ),
    )

    wb = Workbook()
    ws = wb.active
    ws.title = "checklist"

    # Column order is fixed; `color` (WUBRGM code) follows name, treatment is
    # between rarity and mana_cost, and mana_cost (the symbol string, e.g.
    # "2UU") sits just before mana_value (the numeric CMC). If columns shift,
    # update parse_master_list_xlsx, the qty-tint indices, and the widths dict.
    headers = ["set", "collector_number", "name", "color", "rarity", "treatment",
               "mana_cost", "mana_value", "usd", "usd_foil", "qty_normal", "qty_foil"]
    ws.append(headers)
    for col, _ in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col)
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal="left")

    qty_fill = PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid")
    int_validator = DataValidation(type="whole", operator="greaterThanOrEqual",
                                   formula1=0, allow_blank=True)
    int_validator.error = "Enter a non-negative integer (or leave blank for 0)."
    int_validator.errorTitle = "Invalid quantity"
    ws.add_data_validation(int_validator)

    cells_prefilled = 0
    # Hyperlink-styled font for the name cell — blue + underline mimics how
    # most apps render web links. The cell's value is unchanged (just the
    # displayed name); the hyperlink is a separate property openpyxl supports.
    link_font = Font(color="0563C1", underline="single")
    from .treatments import compute_treatment
    for r in rows:
        qn = prepop.get((r["scryfall_id"], "nonfoil"))
        qf = prepop.get((r["scryfall_id"], "foil"))
        if qn is not None:
            cells_prefilled += 1
        if qf is not None:
            cells_prefilled += 1
        # Render the displayed name as "<flavor_name> / <oracle_name>" when the
        # printing has a Universes Beyond reskin name (e.g. FCA Counterspell →
        # "Wild Rose Rebellion / Counterspell"); otherwise just the oracle name.
        # Round-trip-safe: parse_master_list_xlsx() keys on (set_code, cn).
        flavor = r["flavor_name"]
        display_name = f"{flavor} / {r['name']}" if flavor else r["name"]
        treatment = compute_treatment(r)
        # Single-card color identity, WUBRGM convention: multicolor → 'M'.
        color = util.format_color_identity(r["color_identity"], collapse_multicolor=True)
        ws.append([
            r["set_code"],
            r["collector_number"],
            display_name,
            color,
            r["rarity"],
            treatment,
            util.fmt_mana_cost(r["mana_cost"]),
            r["cmc"],
            r["prices_usd"],
            r["prices_usd_foil"],
            qn,
            qf,
        ])
        # Force collector_number to render as text. Many CNs are pure
        # digits ('4', '210') and Excel auto-coerces them to numbers,
        # then complains with the green-triangle "Number Stored as Text"
        # warning when other CNs in the same column have letter suffixes
        # (like '212s' or '551f'). Setting the cell's number_format to '@'
        # tells Excel "this is intentional text" and the warning disappears.
        cn_cell = ws.cell(row=ws.max_row, column=2)
        cn_cell.number_format = "@"
        # Attach a clickable hyperlink to the name cell, pointing at the card's
        # Scryfall page. Falls through silently if scryfall_uri is missing for
        # this row (older DB rows from V1.2 might not have one — re-sync fixes).
        uri = r["scryfall_uri"]
        if uri:
            name_cell = ws.cell(row=ws.max_row, column=3)
            name_cell.hyperlink = uri
            name_cell.font = link_font
    last_row = ws.max_row

    # Tint qty columns and apply integer validation. With `color` (col 4),
    # treatment (col 6), and mana_cost (col 7) inserted, qty_normal/qty_foil
    # are now columns 11/12.
    for col_idx in (11, 12):
        col_letter = get_column_letter(col_idx)
        rng = f"{col_letter}2:{col_letter}{last_row}"
        int_validator.add(rng)
        for r in range(2, last_row + 1):
            ws.cell(row=r, column=col_idx).fill = qty_fill

    # Sensible widths. Column 4 is color (WUBRGM code, narrow). Column 6 is
    # treatment — sized for "b|shw|ext|sm|ff" worst case. Column 7 is mana_cost
    # — sized for "2(W|U)U"-style strings. Column 3 (name) holds long reskin
    # pairs like "Knights of San d'Oria / Ranger-Captain of Eos" so it gets
    # generous room.
    widths = {1: 6, 2: 8, 3: 48, 4: 7, 5: 10, 6: 14, 7: 10, 8: 6, 9: 9, 10: 9, 11: 11, 12: 9}
    for col_idx, w in widths.items():
        ws.column_dimensions[get_column_letter(col_idx)].width = w

    # Format USD columns as currency with two decimals so prices line up
    # ($3.00 / $0.43 instead of $3.0 / $0.43). usd/usd_foil are now cols 9/10.
    for col_idx in (9, 10):
        for row_idx in range(2, last_row + 1):
            ws.cell(row=row_idx, column=col_idx).number_format = '"$"#,##0.00'

    ws.freeze_panes = "A2"

    # Hidden _meta sheet: lets `mm set ingest` recover scope without trusting
    # the filename. Two columns (key, value) so the format stays human-readable
    # in case someone unhides the sheet for debugging.
    meta_ws = wb.create_sheet("_meta")
    meta_ws.sheet_state = "hidden"
    meta_ws.append(["key", "value"])
    meta_ws["A1"].font = Font(bold=True)
    meta_ws["B1"].font = Font(bold=True)

    rarity_value = ",".join(sorted(rarity_set)) if rarity_set else ""
    meta = {
        # `kind` distinguishes this artifact from `mm query missing-set`'s output
        # (which writes `kind: "missing"` to its own _meta sheet). Inventory
        # checklists round-trip through `mm set ingest`; missing checklists
        # never do. See feedback_checklist_artifacts memory for the full split.
        "kind": "inventory",
        # `mode` declares the intended ingest semantics — read by `mm set
        # ingest` and applied automatically. 'modify' → replace ingest (each
        # in-partition row is SET to its cell value — a signed change vs
        # current; absent rows are left alone unless the user opts into zeroing
        # at ingest time); 'add' → additive ingest (qty>0 cells sum into
        # existing inventory). Also encoded in the filename for on-disk clarity,
        # and surfaced in the visible README banner sheet.
        "mode": mode,
        "anchor_code": (anchor_code or codes[0]).lower(),
        "set_codes": ",".join(codes),
        "rarity_filter": rarity_value,
        "slug": slug or out_path.stem,
        "include_tokens": "1" if include_tokens else "0",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "magic_manager_version": __version__,
    }
    for k, v in meta.items():
        meta_ws.append([k, v])

    # Hidden _legend sheet: documents the treatment-column keyword space so
    # users can unhide it for reference without leaving the workbook.
    from .treatments import LEGEND
    legend_ws = wb.create_sheet("_legend")
    legend_ws.sheet_state = "hidden"
    legend_ws.append(["code", "meaning"])
    legend_ws["A1"].font = Font(bold=True)
    legend_ws["B1"].font = Font(bold=True)
    for code, meaning in LEGEND:
        legend_ws.append([code, meaning])
    legend_ws.column_dimensions["A"].width = 6
    legend_ws.column_dimensions["B"].width = 90

    _add_mode_banner_sheet(wb, mode)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    for _ws in wb.worksheets:
        util.apply_base_font_size(_ws)
    wb.save(out_path)
    return (last_row - 1, cells_prefilled)


def read_master_list_meta(path: Path) -> dict | None:
    """Read the ``_meta`` sheet (XLSX) or YAML frontmatter (MD) from a
    checklist file. Returns the dict of key/value strings, or ``None`` if no
    metadata is present.

    Works for both inventory checklists and Jumpstart checklists — the meta
    shape differs but the read is the same.
    """
    suffix = path.suffix.lower()
    if suffix == ".md":
        text = path.read_text(encoding="utf-8")
        if not (text.startswith("---\n") or text.startswith("---\r\n")):
            return None
        end = text.find("\n---\n", 4)
        if end == -1:
            end = text.find("\n---\r\n", 4)
        if end == -1:
            return None
        out: dict[str, str] = {}
        for line in text[4:end].splitlines():
            if ":" not in line:
                continue
            k, _, v = line.partition(":")
            out[k.strip()] = v.strip()
        return out or None

    from openpyxl import load_workbook

    wb = load_workbook(filename=str(path), data_only=True)
    if "_meta" not in wb.sheetnames:
        return None
    ws = wb["_meta"]
    out: dict[str, str] = {}
    rows = ws.iter_rows(values_only=True)
    next(rows, None)  # skip header
    for row in rows:
        if not row or row[0] is None:
            continue
        key = str(row[0]).strip()
        val = "" if (len(row) < 2 or row[1] is None) else str(row[1]).strip()
        out[key] = val
    return out


# ---------- V2 inventory ingest ----------

def _meta_generated_at_utc(path: Path) -> tuple[str, str] | None:
    """The checklist's ``_meta.generated_at`` as ``(utc_iso_seconds, raw)`` —
    the form ``inventory_events.at`` uses — or ``None`` when the file carries no
    readable timestamp (legacy file). A naive timestamp is read as local time."""
    meta = read_master_list_meta(path) or {}
    raw = (meta.get("generated_at") or "").strip()
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds"), raw


def _stale_rows(conn, writes: list[tuple[str, str, int, int]], since_iso: str) -> list[dict]:
    """Planned writes ``(scryfall_id, finish, new_qty, current_qty)`` whose row
    moved in the ledger after ``since_iso`` AND that would actually change.
    ``expected`` is the count when the sheet was generated (current − Σ delta
    since)."""
    moved = {
        (r["scryfall_id"], r["finish"]): r["d"]
        for r in conn.execute(
            "SELECT scryfall_id, finish, SUM(delta) AS d FROM inventory_events "
            "WHERE at > ? GROUP BY scryfall_id, finish", (since_iso,))
    }
    # A card listed twice is written sequentially (the later SET wins, its
    # ``current_qty`` is the projection of the earlier one), so judge each key
    # once by its NET effect: the first write's ``current_qty`` is the real stored
    # count, the last write's ``new_qty`` is where the ingest leaves it.
    first: dict[tuple[str, str], int] = {}
    last: dict[tuple[str, str], int] = {}
    for sid, finish, new_qty, current_qty in writes:
        first.setdefault((sid, finish), current_qty)
        last[(sid, finish)] = new_qty
    rows: list[dict] = []
    for (sid, finish), current_qty in first.items():
        d = moved.get((sid, finish)) or 0
        if d != 0 and last[(sid, finish)] != current_qty:
            rows.append({"scryfall_id": sid, "finish": finish,
                         "expected": current_qty - d, "current": current_qty})
    return rows


def ingest_inventory_from_xlsx(path: Path, *, mode: str = "replace",
                               zero_untouched: bool = False,
                               label: str | None = None,
                               source_sha256: str | None = None,
                               allow_stale: bool = False) -> dict:
    """Parse a filled-in master-list XLSX/MD and write qty cells to inventory.

    Per-cell semantics by ``mode``:
      - 'replace' (from a ``modify`` checklist): each row's quantity is SET to
        the cell value. Prefilled cells left as-is are no-ops; editing a number
        moves the collection by the difference; a cell explicitly set to 0
        zeroes THAT row. This is a signed transaction, not a history rewrite.
      - 'additive' (from an ``add`` checklist): only cells with qty>0 add to
        existing inventory; nothing is zeroed.

    ``zero_untouched`` (replace mode only): when True, in-partition rows that
    are ABSENT from the file are also zeroed — the full-audit "the file is
    authoritative" behavior. Default False: untouched/absent rows are left
    alone (we don't rewrite history the user didn't record). No effect in
    additive mode.

    Partition is derived from the file's _meta sheet (definitive) or
    inferred from the rows present (fallback). Cards in the file that
    aren't in the partition's set codes are flagged as 'extras' (the user
    pasted unrelated cards into a set's checklist).

    ``allow_stale`` (replace mode only): a ``modify`` checklist is prefilled from
    inventory when it is generated. If the ledger shows a row this ingest would
    change moved since the file's ``_meta.generated_at``, ingesting would silently
    set it back, so the whole ingest is refused with :class:`StaleCounts` (rows =
    ``{scryfall_id, finish, expected, current}``; nothing is written). Pass
    ``allow_stale=True`` to apply it anyway. Files with no readable
    ``generated_at`` (legacy) skip the check.

    Provenance: the write happens under a single ``checklist`` ingest event
    (``ingest`` module). Every per-cell change appends a SIGNED delta to
    ``inventory_events`` in the SAME transaction, so the ledger and the
    ``inventory`` cache can't diverge. ``label``/``source_sha256`` are passed
    from the CLI caller (which computed them for dedup); the returned
    ``ingest_id`` lets the caller finalize ``archived_path`` after renaming.

    Returns ``{"added": N, "updated": N, "zeroed": N, "ingest_id": int,
    "warnings": [...], "not_found": [...], "extras": [...]}``.
    """
    from . import db, ingest as ingest_mod, parsers
    if mode not in ("replace", "additive"):
        raise ValueError(f"unknown mode {mode!r}; expected 'replace' or 'additive'")

    fmt = parsers.detect_format(path)
    if fmt == "xlsx":
        result = parsers.parse_master_list_xlsx(path)
    elif fmt == "md":
        result = parsers.parse_master_list_md(path)
    else:
        result = parsers.parse_text(path.read_text(encoding="utf-8"))
    parsers.resolve(result)

    partition = _derive_inventory_partition(result)
    added = 0
    updated = 0
    zeroed = 0
    extras: list[dict] = []
    seen_keys: set[tuple[str, str]] = set()

    with db.connect() as conn:
        # Pre-pass: plan every write as (scryfall_id, finish, new_qty,
        # current_qty) so the staleness check can refuse BEFORE the event is
        # created or anything is written. ``projected`` keeps a repeated key
        # (the same card listed twice) accumulating like sequential writes.
        writes: list[tuple[str, str, int, int]] = []
        projected: dict[tuple[str, str], int] = {}
        with db.catalog_first(conn):  # §25.3: cards commit before the user writes below
            for entry in result.entries:
                if entry.card is not None:
                    db.upsert_card(conn, entry.card)
        for entry in result.entries:
            if entry.card is None:
                continue
            scry_id = entry.card["id"]
            finish = "foil" if entry.foil else "nonfoil"
            card_set = (entry.card.get("set") or "").lower()

            # Out-of-partition cards are 'extras' (file tried to set qty for
            # a card outside the file's declared scope).
            if partition and card_set not in partition.set_codes:
                extras.append({
                    "raw": entry.raw,
                    "reason": (
                        f"card {entry.card['name']} ({card_set}) "
                        f"{entry.card.get('collector_number')} is outside the "
                        f"file's partition (set codes: {partition.set_codes})"
                    ),
                })
                continue

            seen_keys.add((scry_id, finish))

            key = (scry_id, finish)
            if key in projected:
                current_qty = projected[key]
            else:
                row = conn.execute(
                    "SELECT quantity FROM inventory WHERE scryfall_id = ? AND finish = ?",
                    (scry_id, finish),
                ).fetchone()
                current_qty = row["quantity"] if row else 0

            if mode == "replace":
                new_qty = entry.qty
            else:
                if entry.qty <= 0:
                    continue
                new_qty = current_qty + entry.qty

            projected[key] = new_qty
            writes.append((scry_id, finish, new_qty, current_qty))

        # Replace mode, opt-in only: zero out in-partition inventory rows not
        # seen in the file (full-audit "file is authoritative"). Off by default
        # so a modify ingest is a signed per-row transaction that never wipes
        # rows the user didn't touch.
        if mode == "replace" and zero_untouched and partition is not None:
            in_partition_rows = conn.execute(
                f"""
                SELECT inv.scryfall_id, inv.finish, inv.quantity
                FROM inventory inv
                JOIN cards c ON c.scryfall_id = inv.scryfall_id
                WHERE LOWER(c.set_code) IN ({",".join("?" for _ in partition.set_codes)})
                """ + (
                    f" AND LOWER(c.rarity) IN ({','.join('?' for _ in partition.rarities)})"
                    if partition.rarities else ""
                ),
                partition.set_codes + (partition.rarities or []),
            ).fetchall()
            for r in in_partition_rows:
                key = (r["scryfall_id"], r["finish"])
                if key in seen_keys:
                    continue
                writes.append((r["scryfall_id"], r["finish"], 0, r["quantity"]))

        if mode == "replace" and not allow_stale:
            since = _meta_generated_at_utc(path)
            if since is not None:
                stale = _stale_rows(conn, writes, since[0])
                if stale:
                    raise StaleCounts(
                        f"{len(stale)} row(s) changed since this checklist was "
                        f"generated ({since[1]}); ingesting it would set them back "
                        f"to the sheet's values",
                        stale,
                    )

        # One checklist event spans every per-cell delta below, in this same
        # transaction — the ledger append and the inventory mutation commit
        # together (or roll back together).
        ingest_id = ingest_mod.create_event(
            conn, "checklist",
            label=label or f"checklist:{path.stem}",
            source_path=str(path),
            source_sha256=source_sha256,
            mode=mode,
        )
        for scry_id, finish, new_qty, _current in writes:
            outcome = _write_count(conn, ingest_id, scry_id, finish, new_qty)
            if outcome == "added":
                added += 1
            elif outcome == "updated":
                updated += 1
            elif outcome == "zeroed":
                zeroed += 1

        if added + updated + zeroed == 0:
            # No-op ingest (empty/unresolved file, or a modify file whose cells
            # all equal current qty). Delete the dangling event rather than leave
            # a status='success' row stamped with the file SHA — otherwise a later
            # legitimate re-ingest of the same file is falsely refused as a
            # duplicate (find_events_by_sha → prior_success). No inventory_events
            # were recorded, so the DELETE can't violate the FK. Mirrors
            # open_ingest_event's no-op handling.
            conn.execute("DELETE FROM ingest_events WHERE ingest_id = ?", (ingest_id,))
            ingest_id = None
        else:
            ingest_mod.finalize_event(conn, ingest_id, rows_added=added,
                                      rows_updated=updated, rows_zeroed=zeroed)
        db.record_import(conn,
                         command=f"ingest_inventory_from_xlsx mode={mode}",
                         source_path=str(path),
                         rows_changed=added + updated + zeroed)

    return {
        "added": added,
        "updated": updated,
        "zeroed": zeroed,
        "ingest_id": ingest_id,
        "warnings": result.warnings,
        "not_found": result.not_found,
        "extras": extras,
    }


def _write_count(conn, ingest_id: int, scryfall_id: str, finish: str, qty: int) -> str | None:
    """SET one ``(scryfall_id, finish)`` to ``qty`` under ``ingest_id`` — the
    shared per-row write of every checklist path (XLSX ingest + web checklist).
    Delegates to :func:`inventory.inventory_set` (inventory row + signed ledger
    delta in the caller's transaction). Returns ``'added'`` / ``'updated'`` /
    ``'zeroed'``, or ``None`` when nothing changed."""
    from . import inventory
    r = inventory.inventory_set(scryfall_id, finish, qty, conn=conn, ingest_id=ingest_id)
    if r["action"] == "inserted":
        return "added"
    if r["action"] == "deleted":
        return "zeroed"
    if r["action"] == "updated" and r["old_qty"] != r["new_qty"]:
        return "updated"
    return None


@dataclass(frozen=True)
class CountChange:
    """One edited checklist cell. Exactly one of:

    * ``qty`` — SET ``(scryfall_id, finish)`` to ``qty`` (modify semantics).
      ``expected`` is the count the editor started from; when given, the write is
      refused if the collection moved underneath (another write since loading).
    * ``add`` — add ``add`` copies to whatever is owned when the write happens
      (add-mode checklist semantics: never stale, so ``expected`` is ignored).
    """
    scryfall_id: str
    finish: str
    qty: int | None = None
    expected: int | None = None
    add: int | None = None


class StaleCounts(ValueError):
    """The collection changed since the checklist was loaded (``expected`` ≠ current).
    ``rows`` lists every stale cell: ``{scryfall_id, finish, expected, current}``."""

    def __init__(self, message: str, rows: list[dict]):
        super().__init__(message)
        self.rows = rows


class BelowPledged(ValueError):
    """A count would drop below the copies pledged to built decks.
    ``rows`` lists every such cell: ``{scryfall_id, finish, name, qty, pledged, decks}``."""

    def __init__(self, message: str, rows: list[dict] | None = None):
        super().__init__(message)
        self.rows = rows or []


def _validate_changes(items: list[CountChange]) -> None:
    """Request-shape checks (raise ValueError): finish, exactly one of qty/add,
    whole non-negative numbers, no cell listed twice."""
    seen: set[tuple[str, str]] = set()
    for ch in items:
        if ch.finish not in ("nonfoil", "foil"):
            raise ValueError(f"finish must be nonfoil or foil, got {ch.finish!r}")
        if (ch.qty is None) == (ch.add is None):
            raise ValueError(f"{ch.scryfall_id} ({ch.finish}): give exactly one of a count or copies to add")
        if ch.qty is not None and (not isinstance(ch.qty, int) or ch.qty < 0):
            raise ValueError(f"count must be a whole number ≥ 0, got {ch.qty!r}")
        if ch.add is not None and (not isinstance(ch.add, int) or ch.add < 1):
            raise ValueError(f"copies to add must be a whole number ≥ 1, got {ch.add!r}")
        key = (ch.scryfall_id, ch.finish)
        if key in seen:
            raise ValueError(f"{ch.scryfall_id} ({ch.finish}) is listed twice")
        seen.add(key)


def plan_counts(changes: Iterable[CountChange], *, conn=None) -> dict:
    """What :func:`apply_counts` would do, without writing anything — the review
    step of the web Edit counts mode, and the first half of ``apply_counts``.

    Raises ``ValueError`` only for a malformed request (see ``_validate_changes``).
    Per-row problems are RETURNED, not raised, so a reviewer sees all of them:

    ``{"rows": [{scryfall_id, finish, name, set_code, collector_number, kind
    ('add'|'set'), old, new, delta, pledged, unit_usd}], "unknown": [scryfall_id],
    "stale": [{scryfall_id, finish, expected, current}], "below_pledged":
    [{scryfall_id, finish, name, qty, pledged, decks}], "copies_added",
    "copies_removed", "value_change", "unpriced", "mode" ('additive'|'replace'),
    "ok"}``. ``rows`` lists only cells that would change; ``value_change`` sums
    delta × the finish's market price (unpriced copies count $0 and are tallied
    in ``unpriced``). ``mode`` is the ingest-event mode the write would use
    (additive = every row only goes up, so the event is revertible).
    """
    items = list(changes)
    _validate_changes(items)
    with db.transaction(conn) as c:
        ids = list({ch.scryfall_id for ch in items})
        cards: dict[str, tuple] = {}
        owned: dict[tuple[str, str], int] = {}
        pledged: dict[tuple[str, str], int] = {}
        for i in range(0, len(ids), 300):
            part = ids[i:i + 300]
            ph = ",".join("?" * len(part))
            for sid, name, sc, cn, usd, usd_foil in c.execute(
                    f"SELECT scryfall_id, name, set_code, collector_number, prices_usd, prices_usd_foil "
                    f"FROM cards WHERE scryfall_id IN ({ph})", part).fetchall():
                cards[sid] = (name, sc, cn, usd, usd_foil)
            for sid, fin, q in c.execute(
                    f"SELECT scryfall_id, finish, quantity FROM inventory WHERE scryfall_id IN ({ph})",
                    part).fetchall():
                owned[(sid, fin)] = q
            for sid, fin, q in c.execute(
                    f"SELECT scryfall_id, finish, SUM(count) FROM deck_assignments "
                    f"WHERE scryfall_id IN ({ph}) GROUP BY scryfall_id, finish", part).fetchall():
                pledged[(sid, fin)] = q or 0

        unknown = sorted({ch.scryfall_id for ch in items if ch.scryfall_id not in cards})
        rows: list[dict] = []
        stale: list[dict] = []
        low: list[dict] = []
        plus = minus = unpriced = 0
        value = 0.0
        for ch in items:
            if ch.scryfall_id not in cards:
                continue
            key = (ch.scryfall_id, ch.finish)
            name, sc, cn, usd, usd_foil = cards[ch.scryfall_id]
            old = owned.get(key, 0)
            if ch.add is not None:
                kind, new = "add", old + ch.add
            else:
                kind, new = "set", ch.qty
                if ch.expected is not None and old != ch.expected:
                    stale.append({"scryfall_id": ch.scryfall_id, "finish": ch.finish,
                                  "expected": ch.expected, "current": old})
            floor = pledged.get(key, 0)
            if new < floor:
                low.append({"scryfall_id": ch.scryfall_id, "finish": ch.finish, "name": name,
                            "qty": new, "pledged": floor, "decks": []})
            if new == old:
                continue
            unit = (usd_foil if usd_foil is not None else usd) if ch.finish == "foil" else usd
            delta = new - old
            plus += max(0, delta)
            minus += max(0, -delta)
            if unit is None:
                unpriced += abs(delta)
            else:
                value += delta * unit
            rows.append({"scryfall_id": ch.scryfall_id, "finish": ch.finish, "name": name,
                         "set_code": sc, "collector_number": cn, "kind": kind,
                         "old": old, "new": new, "delta": delta, "pledged": floor,
                         "unit_usd": unit})
        if low:
            want = {(r["scryfall_id"], r["finish"]) for r in low}
            sids = sorted({k[0] for k in want})
            ph = ",".join("?" * len(sids))
            by_key: dict[tuple[str, str], list[str]] = {}
            for sid, fin, dname in c.execute(
                    f"SELECT a.scryfall_id, a.finish, d.name FROM deck_assignments a "
                    f"JOIN decks d ON d.deck_id = a.deck_id WHERE a.scryfall_id IN ({ph}) "
                    f"ORDER BY d.name", sids).fetchall():
                if (sid, fin) in want:
                    by_key.setdefault((sid, fin), []).append(dname)
            for r in low:
                r["decks"] = by_key.get((r["scryfall_id"], r["finish"]), [])
    additive = all(r["delta"] > 0 for r in rows)
    return {"rows": rows, "unknown": unknown, "stale": stale, "below_pledged": low,
            "copies_added": plus, "copies_removed": minus,
            "value_change": round(value, 2), "unpriced": unpriced,
            "mode": "additive" if additive else "replace",
            "ok": not (unknown or stale or low)}


def apply_counts(changes: Iterable[CountChange], *, label: str, conn=None) -> dict:
    """Apply checklist counts as ONE ``checklist`` ingest event: a ``qty``
    change SETS its row, an ``add`` change adds to the live count; rows not
    listed are never touched. All-or-nothing — :func:`plan_counts` validates
    every change (known card, valid finish, no duplicates, ``expected`` still
    current, not below pledged copies) before anything is written, inside the
    same transaction.

    Returns ``{"ingest_id", "added", "updated", "zeroed", "copies_added",
    "copies_removed", "rows": [{scryfall_id, finish, old_qty, new_qty}]}``;
    ``ingest_id`` is None when nothing changed (no event is left behind).
    """
    from . import ingest as ingest_mod

    items = list(changes)
    with db.transaction(conn) as c:
        plan = plan_counts(items, conn=c)
        if plan["unknown"]:
            raise LookupError(f"unknown printing(s): {', '.join(plan['unknown'][:5])}")
        if plan["stale"]:
            n = len(plan["stale"])
            first = next(r for r in plan["stale"])
            name = c.execute("SELECT name FROM cards WHERE scryfall_id = ?",
                             (first["scryfall_id"],)).fetchone()[0]
            raise StaleCounts(
                f"{n} {'count' if n == 1 else 'counts'} changed since you started counting "
                f"(e.g. {name}) — check the flagged "
                f"{'cell' if n == 1 else 'cells'} and save again", plan["stale"])
        if plan["below_pledged"]:
            r = plan["below_pledged"][0]
            raise BelowPledged(
                f"{r['name']} ({r['finish']}) has {r['pledged']} copies in built decks — "
                f"break those decks down before counting fewer", plan["below_pledged"])
        db.require_cards(c, {r["scryfall_id"] for r in plan["rows"]})

        tally = {"added": 0, "updated": 0, "zeroed": 0}
        rows: list[dict] = []
        plus = minus = 0
        with ingest_mod.open_ingest_event("checklist", label=label, mode=plan["mode"], conn=c) as rec:
            for r in plan["rows"]:
                outcome = _write_count(c, rec.ingest_id, r["scryfall_id"], r["finish"], r["new"])
                if outcome is None:
                    continue
                tally[outcome] += 1
                plus += max(0, r["delta"])
                minus += max(0, -r["delta"])
                rows.append({"scryfall_id": r["scryfall_id"], "finish": r["finish"],
                             "old_qty": r["old"], "new_qty": r["new"]})
            rec.rows_added, rec.rows_updated, rec.rows_zeroed = (
                tally["added"], tally["updated"], tally["zeroed"])
            ingest_id = rec.ingest_id
        if not rows:
            ingest_id = None
    return {"ingest_id": ingest_id, **tally, "copies_added": plus,
            "copies_removed": minus, "rows": rows}


@dataclass
class _InventoryPartition:
    set_codes: list[str]
    rarities: list[str] | None


def _derive_inventory_partition(result) -> "_InventoryPartition | None":
    """Same partition logic as lists._derive_partition but parameterized
    against the inventory table (no label scoping)."""
    meta = result.meta or {}
    if meta:
        codes = [c.strip().lower() for c in (meta.get("set_codes") or "").split(",") if c.strip()]
        rar = [r.strip().lower() for r in (meta.get("rarity_filter") or "").split(",") if r.strip()]
        if codes:
            return _InventoryPartition(set_codes=codes, rarities=(rar or None))

    seen_codes: set[str] = set()
    seen_rarities: set[str] = set()
    for entry in result.entries:
        if entry.card:
            seen_codes.add((entry.card.get("set") or "").lower())
            r = (entry.card.get("rarity") or "").lower()
            if r:
                seen_rarities.add(r)
    if not seen_codes:
        return None
    return _InventoryPartition(
        set_codes=sorted(seen_codes),
        rarities=sorted(seen_rarities) if len(seen_rarities) == 1 else None,
    )


def _summarize_deck_checklist(path: Path, meta: dict) -> dict:
    """Pre-ingest preview for a deck checklist (kind=precon | jumpstart).

    The inventory summarizer's qty_normal/qty_foil model doesn't fit these
    files (they use keep_qty/deconstructed_qty), so this reports the
    deck-shaped stats the ``/ingest-new-inventory-list`` command needs:
    which decks are filled, how many will be constructed vs deconstructed.

    Returns a dict sharing the inventory summary's key names where they carry
    over (``rows_total``, ``rows_with_qty``, ``total_qty``, ``estimated_value``,
    ``warnings``) plus a ``kind`` discriminator and deck-specific fields:
    ``decks_to_construct``, ``loose_copies``, and ``filled``.

    Each ``filled[]`` entry speaks the SAME absolute-count vocabulary as the
    ingest's ``per_row[]`` so the preview matches what ingest will do:
    ``{file_name, label, acquired_qty, count_before [built,decon],
    count_after [built,decon], delta (Δbuilt,Δdecon), set, usd_total}``.
    ``count_after`` is the RESULTING per-state count and ``delta`` the signed
    change — so a modify row that keeps an existing built copy and adds a
    deconstructed one shows ``count_before=[1,0] count_after=[1,1] delta=[0,1]``
    (never a bare "0 constructed" that reads as the delta).
    For a precon ``modify`` file the entered numbers are absolute targets
    prefilled from the live deck counts, so a row is "acted on" only when it
    differs from its current count; ``decks_to_construct``/``loose_copies`` are
    the positive deltas (what this ingest would build/tear down).
    ``estimated_value`` sums ``usd_total`` over rows that build a new copy.
    """
    from . import parsers
    kind = meta.get("kind") or "precon"
    suffix = path.suffix.lower()
    if suffix == ".xlsx":
        parsed = parsers.parse_jumpstart_list_xlsx(path)
    else:
        parsed = parsers.parse_jumpstart_list_md(path)

    # The deck-checklist parser keeps only file_name/keep_qty/deconstructed_qty.
    # Pull the descriptive set/usd_total columns straight from the XLSX cells so
    # the preview can show per-deck set + value without a network round-trip.
    extra: dict[str, dict] = {}
    if suffix == ".xlsx":
        from openpyxl import load_workbook
        wb = load_workbook(filename=str(path), data_only=True)
        ws = wb["checklist"] if "checklist" in wb.sheetnames else wb.active
        rows_iter = ws.iter_rows(values_only=True)
        header = next(rows_iter, None) or ()
        hidx = {str(h).strip().lower(): i for i, h in enumerate(header) if h is not None}
        fn_i = hidx.get("file_name")
        set_i = hidx.get("set")
        usd_i = hidx.get("usd_total")
        if fn_i is not None:
            for row in rows_iter:
                if fn_i >= len(row) or row[fn_i] is None:
                    continue
                fn = str(row[fn_i]).strip()
                usd = row[usd_i] if (usd_i is not None and usd_i < len(row)) else None
                setc = row[set_i] if (set_i is not None and set_i < len(row)) else None
                extra[fn] = {
                    "set": (str(setc).lower() if setc else ""),
                    "usd_total": (float(usd) if isinstance(usd, (int, float)) else None),
                }

    # Decide which rows count as "acted on", and how the states split, per mode:
    #   - ADD (jumpstart always; precon add): one ``acquired_qty`` split
    #     deterministically the same way ingest will (net-new buildable → 1 built
    #     + rest deconstructed; already-built → all deconstructed; no real
    #     decklist → all deconstructed).
    #   - MODIFY (precon): the entered per-state numbers are absolute targets
    #     prefilled from the real counts, so a row acts only on a nonzero delta.
    file_mode = (meta.get("mode") or "add").lower()
    is_modify = kind == "precon" and file_mode == "modify"
    from . import decks as decks_mod
    # One bulk snapshot of current (built, deconstructed) counts for ALL precons,
    # used by both modes — the add branch used to do a per-row DB query (one
    # connection per row → hundreds for the all-sets catalog); this is a single
    # GROUP BY. `precon_unit_counts` keys on the same fileNames, so a `.get`
    # lookup is a drop-in for the old `precon_unit_counts_for(fn)`.
    counts = decks_mod.precon_unit_counts()

    filled: list[dict] = []
    decks_to_construct = 0
    loose_copies = 0    # deconstructed copies (loose-card copies)
    total_qty = 0
    estimated_value = 0.0
    for r in parsed.rows:
        before = counts.get(r.file_name, (0, 0))
        if is_modify:
            entered = (r.keep_qty, r.deconstructed_qty)  # (c, d)
            delta = tuple(e - b for e, b in zip(entered, before))
            acts = any(x != 0 for x in delta)
        else:
            n = r.acquired_qty
            acts = n > 0
            if acts:
                # Same split as ingest — via the shared plan_precon_split so the
                # preview can't diverge from _apply_acquired_checklist.
                delta = plan_precon_split(
                    r.file_name, name=(r.theme or None), n=n,
                    existing_built=before[0])
            else:
                delta = (0, 0)
        if not acts:
            continue
        delta_c, delta_d = delta
        # Report in the SAME absolute-count vocabulary as the ingest's per_row
        # (count_before / count_after), so the preview can't be misread as
        # "constructed=0" when a row keeps an existing built copy and only ADDS a
        # deconstructed one. `delta` carries the signed change this ingest applies.
        after_c, after_d = (before[0] + delta_c, before[1] + delta_d)
        info = extra.get(r.file_name, {})
        usd = info.get("usd_total")
        filled.append({
            "file_name": r.file_name,
            "label": r.theme or r.file_name,
            "acquired_qty": r.acquired_qty,
            "count_before": list(before),       # (built, deconstructed) before this ingest
            "count_after": [after_c, after_d],  # resulting (built, deconstructed)
            "delta": delta,                     # signed change applied (Δbuilt, Δdecon)
            "set": info.get("set", ""),
            "usd_total": usd,
        })
        total_qty += max(0, delta_c) + max(0, delta_d)
        decks_to_construct += max(0, delta_c)
        loose_copies += max(0, delta_d)
        if usd is not None and delta_c > 0:
            estimated_value += usd

    return {
        "path": str(path),
        "meta": meta,
        "kind": kind,
        # Inventory-shape keys kept for the shared text printer / skill.
        "anchor_code": "",
        "set_codes": [],
        "rarity_filter": [],
        "rows_total": len(parsed.rows),
        "rows_with_qty": len(filled),
        "total_qty": total_qty,
        "estimated_value": estimated_value,
        "top_value": [],
        # Deck-specific fields.
        "mode": file_mode,
        "decks_to_construct": decks_to_construct,
        "loose_copies": loose_copies,
        "filled": filled,
        "warnings": parsed.warnings,
    }


def summarize_intake_file(path: Path) -> dict:
    """Pre-ingest preview for the slash command. Handles both XLSX and md.

    For inventory checklists (``kind=inventory`` or untagged) returns a dict
    with: ``path``, ``meta`` (or ``None``), ``kind``, ``anchor_code``,
    ``set_codes``, ``rarity_filter``, ``rows_total``, ``rows_with_qty``,
    ``total_qty``, ``estimated_value``, ``top_value`` (top 5 rows by line
    value), ``warnings`` (parser warnings). Deck checklists (``kind=precon`` /
    ``kind=jumpstart``) are routed to ``_summarize_deck_checklist``, which
    returns the same key names where they carry over plus deck-specific fields.

    Doesn't hit the network beyond what the parser already does (the
    rate-limited /cards/collection lookup for resolution).
    """
    from . import parsers
    # Kind-dispatch: deck checklists don't fit the inventory qty model.
    file_meta = read_master_list_meta(path) or {}
    if file_meta.get("kind") in ("precon", "jumpstart"):
        return _summarize_deck_checklist(path, file_meta)

    fmt = parsers.detect_format(path)
    if fmt == "md":
        result = parsers.parse_master_list_md(path)
    else:
        result = parsers.parse_master_list_xlsx(path)
    parsers.resolve(result)
    meta = result.meta
    rows_with_qty = 0
    total_qty = 0
    estimated_value = 0.0
    rows_for_top: list[tuple[float, dict]] = []
    for e in result.entries:
        if not e.card or e.qty <= 0:
            continue
        rows_with_qty += 1
        total_qty += e.qty
        prices = e.card.get("prices") or {}
        unit_str = prices.get("usd_foil") if e.foil else prices.get("usd")
        try:
            unit = float(unit_str) if unit_str is not None else None
        except (TypeError, ValueError):
            unit = None
        line_value = (unit or 0.0) * e.qty
        if unit is not None:
            estimated_value += line_value
        oracle_name = e.card.get("name") or ""
        flavor_name = e.card.get("flavor_name") or (
            ((e.card.get("card_faces") or [{}])[0] or {}).get("flavor_name")
        )
        display_name = f"{flavor_name} / {oracle_name}" if flavor_name else oracle_name
        rows_for_top.append((line_value, {
            "qty": e.qty,
            "name": display_name,
            "set": (e.card.get("set") or "").lower(),
            "collector_number": e.card.get("collector_number"),
            "finish": "foil" if e.foil else "nonfoil",
            "unit_usd": unit,
            "line_value": line_value if unit is not None else None,
        }))
    rows_for_top.sort(key=lambda x: x[0], reverse=True)
    top_value = [r[1] for r in rows_for_top[:5]]
    anchor = (meta or {}).get("anchor_code") or ""
    set_codes = (meta or {}).get("set_codes") or ""
    rarity_filter = (meta or {}).get("rarity_filter") or ""
    return {
        "path": str(path),
        "meta": meta,
        "kind": (meta or {}).get("kind") or "inventory",
        "anchor_code": anchor,
        "set_codes": [c for c in set_codes.split(",") if c],
        "rarity_filter": [r for r in rarity_filter.split(",") if r],
        "rows_total": len(result.entries),
        "rows_with_qty": rows_with_qty,
        "total_qty": total_qty,
        "estimated_value": estimated_value,
        "top_value": top_value,
        "warnings": result.warnings,
    }


# ---------- markdown intake format ----------

def write_master_list_md(set_codes: Iterable[str], out_path: Path,
                         include_tokens: bool = False,
                         prepopulate_from_inventory: bool = True,
                         rarity_filter: Iterable[str] | None = None,
                         anchor_code: str | None = None,
                         slug: str | None = None,
                         include_variants: bool | None = False,
                         mode: str = "add") -> tuple[int, int]:
    """Markdown twin of ``write_master_list_xlsx()``.

    File shape:

        ---
        anchor_code: fca
        set_codes: fin,fic,...
        rarity_filter: rare        # blank when no rarity slice
        slug: final-fantasy-...
        include_tokens: 0
        generated_at: 2026-...
        magic_manager_version: 0.1.0
        ---

        # <set name> — <slice description>

        ## Mythic (15 cards)

        - (FCA) 2 [N:0 F:0] — [<displayed name>](<scryfall_uri>) — $4.66 / $164.18
        - (FCA) 5 [N:0 F:0] — ...

    Returns ``(rows_written, cells_prefilled)`` to mirror the XLSX writer.
    The user edits the ``[N:k F:k]`` brackets to record their inventory; the
    parser keys on ``(SET) CN`` so display changes don't affect ingest.
    """
    codes = [c.lower() for c in set_codes]
    if not codes:
        raise ValueError("no set codes provided")

    rarity_set: set[str] | None = None
    if rarity_filter is not None:
        rarity_set = {r.lower() for r in rarity_filter if r and str(r).strip()}
        if not rarity_set:
            rarity_set = None

    placeholders = ",".join("?" for _ in codes)
    with db.connect() as conn:
        rows = conn.execute(
            f"""
            SELECT scryfall_id, set_code, collector_number, name, flavor_name,
                   rarity, mana_cost, prices_usd, prices_usd_foil, is_token,
                   scryfall_uri, frame_effects, promo_types, border_color,
                   full_art, color_identity
            FROM cards
            WHERE set_code IN ({placeholders})
            ORDER BY 1, 2
            """,
            codes,
        ).fetchall()

        prepop: dict[tuple[str, str], int] = {}
        if prepopulate_from_inventory:
            for r in conn.execute(
                "SELECT scryfall_id, finish, quantity FROM inventory"
            ).fetchall():
                prepop[(r["scryfall_id"], r["finish"])] = r["quantity"]

    if not include_tokens:
        rows = [r for r in rows if not r["is_token"]]
    rows = _drop_variants(rows, include_variants)
    if rarity_set is not None:
        rows = [r for r in rows if (r["rarity"] or "").lower() in rarity_set]

    # Sort: set code, then rarity, then CN (which already runs in color order
    # natively). See the XLSX writer for the full rationale.
    def cn_sortkey(cn: str) -> tuple:
        m = re.match(r"^(\d+)(.*)$", cn or "")
        if m:
            return (int(m.group(1)), m.group(2))
        return (10**9, cn or "")

    rows = sorted(
        rows,
        key=lambda r: (
            r["set_code"],
            RARITY_ORDER.get((r["rarity"] or "").lower(), 99),
            cn_sortkey(r["collector_number"]),
        ),
    )

    rarity_value = ",".join(sorted(rarity_set)) if rarity_set else ""
    from . import __version__
    meta = {
        # `kind` distinguishes inventory checklists (this writer) from missing
        # checklists (`mm query missing-set`). See feedback_checklist_artifacts.
        "kind": "inventory",
        # `mode` declares ingest semantics. See the XLSX writer for the full
        # rationale; same field, same semantics in markdown form.
        "mode": mode,
        "anchor_code": (anchor_code or codes[0]).lower(),
        "set_codes": ",".join(codes),
        "rarity_filter": rarity_value,
        "slug": slug or out_path.stem,
        "include_tokens": "1" if include_tokens else "0",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "magic_manager_version": __version__,
    }

    out_lines: list[str] = []
    out_lines.append("---")
    for k, v in meta.items():
        out_lines.append(f"{k}: {v}")
    out_lines.append("---")
    out_lines.append("")

    title = anchor_code.upper() if anchor_code else codes[0].upper()
    if rarity_value:
        title += f" — {rarity_value}"
    out_lines.append(f"# {title}")
    out_lines.append("")
    if mode == "modify":
        out_lines.append(
            "> ⚠ **MODIFY checklist.** Ingest SETS each row to the quantity shown; "
            "the pre-filled numbers are your current collection. Editing a number "
            "changes your collection by the difference (`3`→`5` adds 2; `3`→`1` "
            "removes 2; `0` zeroes that row). Rows you don't touch are left alone — "
            "not a wipe. At ingest you'll be asked whether to also zero in-partition "
            "rows absent from the file (say yes only for a full audit)."
        )
    else:
        out_lines.append(
            "> **ADD checklist.** Cells start blank. Ingest ADDS the quantities you "
            "enter to your existing collection — it only increases, never overwrites "
            "or removes. Safe for new acquisitions."
        )
    out_lines.append("")
    out_lines.append(
        "Edit the `[N:k F:k]` brackets to record quantities. Save, then run "
        "`/ingest-new-inventory-list` (or `mm set ingest`) to apply."
    )
    out_lines.append("")

    cells_prefilled = 0
    current_set = None
    set_counts: dict[str, int] = {}
    for r in rows:
        set_counts[r["set_code"]] = set_counts.get(r["set_code"], 0) + 1

    from .treatments import compute_treatment, LEGEND
    for r in rows:
        set_code = r["set_code"]
        if set_code != current_set:
            current_set = set_code
            out_lines.append("")
            out_lines.append(f"## {set_code.upper()} ({set_counts[set_code]} cards)")
            out_lines.append("")

        flavor = r["flavor_name"]
        display_name = f"{flavor} / {r['name']}" if flavor else r["name"]
        # Escape pipes / brackets that would otherwise interfere with markdown
        # link/table syntax. ``[`` and ``]`` in a link's display text need to
        # be escaped; flavor and oracle names rarely contain them but a few
        # split-card names do (e.g. "Fire // Ice" wouldn't, but
        # "[Battlefield Forge]" hypothetically would).
        safe_name = display_name.replace("[", "\\[").replace("]", "\\]")
        uri = r["scryfall_uri"] or ""
        link = f"[{safe_name}]({uri})" if uri else safe_name

        qn = prepop.get((r["scryfall_id"], "nonfoil"), 0)
        qf = prepop.get((r["scryfall_id"], "foil"), 0)
        if qn > 0:
            cells_prefilled += 1
        if qf > 0:
            cells_prefilled += 1

        usd = r["prices_usd"]
        usd_foil = r["prices_usd_foil"]
        price_segment = f"${usd if usd is not None else '—'} / ${usd_foil if usd_foil is not None else '—'}"

        treatment = compute_treatment(r)
        # Treatment is rendered in `[...]` after the qty bracket; empty for
        # standard prints. Parser keys on `(SET) CN` so the position doesn't
        # affect ingest.
        treatment_seg = f" [{treatment}]" if treatment else ""

        # Single-card color identity (WUBRGM: multicolor → 'M').
        color = util.format_color_identity(r["color_identity"], collapse_multicolor=True)

        # Mana cost symbols (e.g. "2UU"), rendered in braces after treatment;
        # empty for costless cards (lands) so those lines stay clean. The parser
        # anchors on the leading "(SET) CN [N:k F:k]", so trailing text is free.
        mc = util.fmt_mana_cost(r["mana_cost"])
        mc_seg = f" {{{mc}}}" if mc else ""

        out_lines.append(
            f"- ({r['set_code'].upper()}) {r['collector_number']} "
            f"[N:{qn} F:{qf}]{treatment_seg}{mc_seg} — {link} — {color} — {price_segment}"
        )

    # Legend at the bottom — informational, ignored by the parser.
    out_lines.append("")
    out_lines.append("## Treatment legend")
    out_lines.append("")
    for code, meaning in LEGEND:
        out_lines.append(f"- `{code}` — {meaning}")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    return (len(rows), cells_prefilled)


# ---------- Jumpstart pack-level checklist (kind=jumpstart) ----------

# A "jumpstart variant" is one MTGJSON deck file describing a sealed pack's
# 15-card content list (e.g. ``Toph_TLE``). Sets like TLE/J25/JMP/J22 publish
# 50+ variants. The user fills in one qty column + a deconstruct flag per row:
#   - ``qty``         → how many copies of this pack were opened
#   - ``deconstruct`` → bool; if False (default) one `pack:*` recipe is created
#                       and qty copies' worth of cards land in inventory. If
#                       True, NO recipe is created and all qty copies go to
#                       loose inventory.
#
# There is no per-copy kept/deconstructed split. V5 semantics write a pack's
# recipe exactly once regardless of copies (import_precon copies= only scales
# the inventory add, not the deck composition), so "kept 2, deconstructed 1"
# was indistinguishable in the DB from "kept 3": the recipe exists either way
# and 3 copies' cards are in inventory either way. The only representable
# distinction is "does a recipe exist for this pack" — hence a boolean, not a
# second qty column. (This is also why keeping qty>=2 leaves the extra copies
# as `available` in `mm deck find`: one pack's worth is pledged to the recipe,
# the rest are loose. That's expected, not a bug.)

def set_names() -> dict[str, str]:
    """``{set code (lowercase): set name}`` from Scryfall's (memoized) set list;
    empty when Scryfall is unreachable."""
    try:
        return {s["code"].lower(): s.get("name") for s in scryfall.all_sets()}
    except scryfall.ScryfallError:
        return {}


def card_price_map(scryfall_ids: Iterable[str], *, conn=None) -> dict[str, dict]:
    """Fetch identity + local Scryfall prices for a set of ``scryfall_id``s.

    Returns ``{scryfall_id: {name, set_code, collector_number, prices_usd,
    prices_usd_foil, color_identity, prices_updated_at}}`` for every id present
    in the local ``cards`` table (ids absent from the table are simply omitted —
    the caller treats them as unpriced/unresolved). ``prices_updated_at`` lets
    callers surface a "prices as of" basis / flag stale runs. Deduplicates the
    input, so passing a board with repeated printings costs one row each. This is
    the single source of truth for "price a printing by id", shared by
    ``_rollup_deck_prices`` and the ``construct`` module so both agree on the
    price basis and card metadata.
    """
    ids = list(dict.fromkeys(s for s in scryfall_ids if s))  # dedupe, preserve order
    if not ids:
        return {}

    def _q(c):
        placeholders = ",".join("?" for _ in ids)
        return {
            r["scryfall_id"]: {
                "name": r["name"],
                "set_code": r["set_code"],
                "collector_number": r["collector_number"],
                "prices_usd": r["prices_usd"],
                "prices_usd_foil": r["prices_usd_foil"],
                "color_identity": r["color_identity"],
                "prices_updated_at": r["prices_updated_at"],
            }
            for r in c.execute(
                f"SELECT scryfall_id, name, set_code, collector_number, "
                f"prices_usd, prices_usd_foil, color_identity, prices_updated_at "
                f"FROM cards WHERE scryfall_id IN ({placeholders})",
                ids,
            ).fetchall()
        }

    if conn is not None:
        return _q(conn)
    with db.connect() as c:
        return _q(c)


def lowest_price_by_oracle(oracle_ids: Iterable[str], *, conn=None) -> dict[str, dict]:
    """Enriched per-oracle metadata + the CHEAPEST USD across all local printings.

    EDHREC (and any oracle-level view) keys on the functional card, not a
    printing — so "how much does this card cost" is best answered by the cheapest
    printing the user could buy. Returns ``{oracle_id: {name, type_line, cmc,
    mana_cost, color_identity, rarity, lowest_usd, lowest_usd_foil,
    prices_updated_at, scryfall_id, image_uri, set_code, collector_number}}``
    for every ``oracle_id`` present in the local ``cards`` table (ids absent are
    omitted — the caller treats them as unpriced). The metadata columns
    (name/type_line/cmc/… plus the representative printing's ``scryfall_id`` /
    ``image_uri`` / ``set_code`` / ``collector_number``, for callers that need an
    image or a card link) are taken from the cheapest-nonfoil printing so a card's
    face data comes from a single coherent row; ``lowest_usd`` / ``lowest_usd_foil``
    are the ``MIN`` across every printing of that oracle (so the min price may
    come from a *different* printing than the representative-row metadata).

    Complements :func:`card_price_map` (price a specific printing by id) — this is
    the oracle-grain sibling, the single source of truth for "lowest USD for a
    functional card". ``prices_updated_at`` is the newest stamp across the printings
    so callers can surface a freshness basis.
    """
    ids = list(dict.fromkeys(o for o in oracle_ids if o))  # dedupe, preserve order
    if not ids:
        return {}

    def _q(c):
        placeholders = ",".join("?" for _ in ids)
        # One pass: MIN prices per oracle_id, plus the identity/type of the
        # cheapest-nonfoil printing (NULLs sort last so a priced printing wins;
        # if none is priced, any printing's metadata is used).
        rows = c.execute(
            f"""
            WITH ranked AS (
                SELECT
                    oracle_id, name, type_line, cmc, mana_cost,
                    color_identity, rarity,
                    scryfall_id, image_uri, set_code, collector_number,
                    MIN(prices_usd)        OVER (PARTITION BY oracle_id) AS lowest_usd,
                    MIN(prices_usd_foil)   OVER (PARTITION BY oracle_id) AS lowest_usd_foil,
                    MAX(prices_updated_at) OVER (PARTITION BY oracle_id) AS newest_stamp,
                    ROW_NUMBER() OVER (
                        PARTITION BY oracle_id
                        ORDER BY (prices_usd IS NULL), prices_usd, collector_number
                    ) AS rn
                FROM cards
                WHERE oracle_id IN ({placeholders})
            )
            SELECT
                oracle_id, name, type_line, cmc, mana_cost,
                color_identity, rarity, lowest_usd, lowest_usd_foil, newest_stamp,
                scryfall_id, image_uri, set_code, collector_number
            FROM ranked
            WHERE rn = 1
            """,
            ids,
        ).fetchall()
        return {
            r["oracle_id"]: {
                "name": r["name"],
                "type_line": r["type_line"],
                "cmc": r["cmc"],
                "mana_cost": r["mana_cost"],
                "color_identity": r["color_identity"],
                "rarity": r["rarity"],
                "lowest_usd": r["lowest_usd"],
                "lowest_usd_foil": r["lowest_usd_foil"],
                "prices_updated_at": r["newest_stamp"],
                # Representative (cheapest-nonfoil) printing — for callers that
                # need an image or a Scryfall link at the oracle grain.
                "scryfall_id": r["scryfall_id"],
                "image_uri": r["image_uri"],
                "set_code": r["set_code"],
                "collector_number": r["collector_number"],
            }
            for r in rows
        }

    if conn is not None:
        return _q(conn)
    with db.connect() as c:
        return _q(c)


def _standard_printing_rank(row) -> tuple:
    """Sort key for "the chronologically-first STANDARD printing" of a card.

    Earlier tiers dominate: physical before digital-only; plain frame before any
    treatment (``treatments.compute_treatment(..., "nonfoil") == ""`` is the
    canonical "is standard" predicate, plus a non-black/white border — borderless,
    gold, silver — which that predicate doesn't read); a nonfoil-available
    printing before foil-only; non-reskin before reskin (UB renames); non-promo
    before promo; then oldest ``released_at`` (unknown dates last), then CN."""
    from . import selectors, treatments  # local: avoid import cycles

    finishes = util.decode_json_list(row["finishes"])
    return (
        1 if selectors._is_digital_only(dict(row)) else 0,
        0 if treatments.is_standard_frame(row) else 1,
        0 if "nonfoil" in finishes else 1,
        1 if row["is_reskin"] else 0,
        1 if row["is_promo"] else 0,
        row["released_at"] is None,
        row["released_at"] or "",
        util.cn_sort_key(row["collector_number"]),
    )


def standard_printing_by_oracle(oracle_ids: Iterable[str], *, conn=None) -> dict[str, dict]:
    """The chronologically-first STANDARD local printing of each oracle card.

    The display-printing sibling of :func:`lowest_price_by_oracle`: oracle-grain
    views that show card art (the EDHREC commander compare) should not surface a
    random showcase/borderless/foil-only printing just because it is cheapest.
    Ranking is :func:`_standard_printing_rank` — falls back to a treated printing
    only when no standard one exists locally. Returns ``{oracle_id: {scryfall_id,
    image_uri, set_code, collector_number, released_at, scryfall_uri}}`` for
    every oracle present in ``cards`` (absent ids omitted). Prices are NOT
    included — the displayed floor price stays :func:`lowest_price_by_oracle`'s
    cheapest-across-printings, independent of which printing's art is shown.
    """
    ids = list(dict.fromkeys(o for o in oracle_ids if o))
    if not ids:
        return {}

    def _q(c):
        best: dict[str, tuple] = {}
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            placeholders = ",".join("?" for _ in chunk)
            for r in c.execute(
                f"""
                SELECT oracle_id, scryfall_id, image_uri, scryfall_uri, set_code,
                       collector_number, released_at, finishes, border_color,
                       frame_effects, promo_types, full_art, security_stamp,
                       is_promo, is_reskin
                FROM cards
                WHERE oracle_id IN ({placeholders}) AND is_token = 0
                """,
                chunk,
            ):
                key = _standard_printing_rank(r)
                cur = best.get(r["oracle_id"])
                if cur is None or key < cur[0]:
                    best[r["oracle_id"]] = (key, r)
        return {
            oid: {
                "scryfall_id": r["scryfall_id"],
                "image_uri": r["image_uri"],
                "scryfall_uri": r["scryfall_uri"],
                "set_code": r["set_code"],
                "collector_number": r["collector_number"],
                "released_at": r["released_at"],
            }
            for oid, (_, r) in best.items()
        }

    if conn is not None:
        return _q(conn)
    with db.connect() as c:
        return _q(c)


def backfill_released_at(*, conn=None) -> int:
    """Fill NULL ``cards.released_at`` from SET-level release dates.

    Rows synced since V27 carry their own per-printing date; older rows are NULL
    until re-synced. One cached ``scryfall.all_sets()`` call supplies each set's
    ``released_at`` as a close proxy (a promo may differ from its set by days),
    so chronology works offline immediately. Returns rows updated. Never
    overwrites a per-printing date."""
    dates = {
        (s.get("code") or "").lower(): s.get("released_at")
        for s in scryfall.all_sets()
        if s.get("code") and s.get("released_at")
    }

    def _do(c) -> int:
        n = 0
        for code, date in dates.items():
            n += c.execute(
                "UPDATE cards SET released_at = ? WHERE set_code = ? AND released_at IS NULL",
                (date, code),
            ).rowcount
        return n

    with db.transaction(conn) as c:
        return _do(c)


_TCGPLAYER_IDS_KEY = "tcgplayer_ids.backfilled"


def unfilled_tcgplayer_count(*, conn=None) -> int:
    """Cards with neither TCGplayer id yet."""
    with db.transaction(conn) as c:
        return c.execute(
            "SELECT COUNT(*) FROM cards WHERE tcgplayer_id IS NULL AND tcgplayer_etched_id IS NULL"
        ).fetchone()[0]


def tcgplayer_ids_backfilled(*, conn=None) -> bool:
    """True once :func:`backfill_tcgplayer_ids` has completed (the skip guard:
    sync projects ids for new cards, so old rows are filled exactly once —
    cards the bulk file has no id for stay NULL forever and don't count)."""
    with db.transaction(conn) as c:
        return db.catalog_setting(c, _TCGPLAYER_IDS_KEY) is not None


def backfill_tcgplayer_ids(*, refresh: bool = False, progress=None) -> int:
    """Fill NULL ``cards.tcgplayer_id`` / ``tcgplayer_etched_id`` from Scryfall's
    ``default_cards`` bulk file (streamed). Only NULL columns are touched;
    returns rows changed and records the run in ``catalog_settings``."""
    say = progress or (lambda _m: None)
    say("Resolving Scryfall default_cards bulk file…")
    path = scryfall.bulk_file("default_cards", refresh=refresh)

    def row(card: dict) -> tuple | None:
        tid, eid = card.get("tcgplayer_id"), card.get("tcgplayer_etched_id")
        return (tid, eid, card["id"]) if (tid or eid) and card.get("id") else None

    n = scryfall.backfill_from_bulk(
        "UPDATE cards SET tcgplayer_id = COALESCE(tcgplayer_id, ?), "
        "tcgplayer_etched_id = COALESCE(tcgplayer_etched_id, ?) "
        "WHERE scryfall_id = ? AND (tcgplayer_id IS NULL OR tcgplayer_etched_id IS NULL)",
        row, progress=progress, path=path)
    with db.transaction() as c:
        db.set_catalog_setting(c, _TCGPLAYER_IDS_KEY, path.name)
    return n


def _rollup_deck_prices(
    deck_data: dict,
) -> tuple[int, float | None, str | None, float | None, set[str]]:
    """Sum card_count + local-market USD across a precon/Jumpstart deck JSON,
    identify the single most expensive gameplay card, and union the deck's
    color identity.

    Walks the commander/main/side boards, pulling Scryfall USD per scryfall_id
    from the local cards table (foil price for foil cards, nonfoil otherwise)
    via :func:`card_price_map`. Printings missing from the cards table are
    skipped silently — the totals just under-report, and the user can still
    ingest. Returns ``(total_count, usd_total, top_card, top_card_usd,
    color_identity)`` where ``usd_total`` is ``None`` when nothing priced;
    ``top_card``/``top_card_usd`` name the priciest single card at its shipped
    finish (same price basis as ``usd_total``), both ``None`` when nothing priced
    (ties keep the first card seen, board order commander → main → side); and
    ``color_identity`` is the set of WUBRG letters unioned across EVERY resolved
    card (independent of price — an unpriced card still contributes its colors),
    empty for an all-colorless deck.
    """
    import json as _json

    sids: list[tuple[str, int, bool]] = []  # (scryfall_id, count, is_foil)
    total_count = 0
    for board_key in ("commander", "mainBoard", "sideBoard"):
        for entry in deck_data.get(board_key) or []:
            sid = (entry.get("identifiers") or {}).get("scryfallId")
            count = int(entry.get("count", 1) or 1)
            total_count += count
            if sid:
                sids.append((sid, count, bool(entry.get("isFoil"))))

    usd_total = 0.0
    top_card: str | None = None
    top_card_usd: float | None = None
    color_identity: set[str] = set()
    if sids:
        rows = card_price_map(s[0] for s in sids)
        for sid, count, is_foil in sids:
            meta = rows.get(sid)
            if not meta:
                continue
            name = meta["name"]
            nonfoil, foil = meta["prices_usd"], meta["prices_usd_foil"]
            ci = meta["color_identity"]
            # Color identity: union across every resolved card, regardless of
            # price (a $0/unpriced card still contributes its colors).
            if ci:
                try:
                    color_identity.update(
                        c for c in _json.loads(ci) if c in util.WUBRG_ORDER
                    )
                except (ValueError, TypeError):
                    pass
            price = foil if is_foil else nonfoil
            if price is not None:
                price = float(price)
                usd_total += price * count
                # Track the priciest single card at its shipped finish (unit
                # price, not ×count). Strict '>' keeps the first card on ties.
                if top_card_usd is None or price > top_card_usd:
                    top_card, top_card_usd = name, price
    return (
        total_count,
        (round(usd_total, 2) if usd_total else None),
        top_card,
        (round(top_card_usd, 2) if top_card_usd is not None else None),
        color_identity,
    )


def _jumpstart_variant_summary(variant_meta: dict, *, anchor: str) -> dict:
    """Fetch one variant's MTGJSON deck file and roll up displayable stats.

    Returns ``{"file_name", "theme", "card_count", "usd_total"}``. Pulls
    Scryfall USD per scryfall_id from the local cards table to compute
    ``usd_total`` (nonfoil price × count); printings missing from cards are
    skipped silently — user can still ingest, the totals just under-report.

    ``usd_total`` also folds in the pack's front/title card price (looked up
    from the quarantined ``front_cards`` table by name match) — value-only;
    the front card is never counted toward ``card_count`` since it isn't a
    gameplay card and never lands in inventory.
    """
    from . import front_cards as _fc
    from . import mtgjson as mtgjson_mod
    file_name = variant_meta["fileName"]
    deck_data = mtgjson_mod.deck(file_name)
    total_count, usd_total, top_card, top_card_usd, color_ci = _rollup_deck_prices(deck_data)
    theme = variant_meta.get("name") or file_name
    fc = _fc.front_card_for_theme(anchor, theme)
    if fc is not None and fc["prices_usd"] is not None:
        usd_total = round((usd_total or 0.0) + float(fc["prices_usd"]), 2)
    return {
        "file_name": file_name,
        "theme": theme,
        # Combined color identity across the pack's gameplay cards, as actual
        # WUBRG letters (deck convention — no 'M' collapse). 'C' = colorless.
        "color": util.format_color_identity(color_ci, collapse_multicolor=False),
        # top_card is the priciest gameplay card only — the front card folds into
        # usd_total (above) but never competes for top_card (it's not a gameplay
        # card and isn't part of _rollup_deck_prices' scan).
        "top_card": top_card,
        "top_card_usd": top_card_usd,
        "card_count": total_count,
        "usd_total": usd_total,
    }


def _build_jumpstart_rows(set_code: str) -> list[dict]:
    """Enumerate Jumpstart variants for ``set_code`` and roll each one up."""
    from . import front_cards as _fc
    from . import mtgjson as mtgjson_mod
    variants = mtgjson_mod.jumpstart_variants(set_code)
    if not variants:
        return []
    _fc.sync_front_cards(set_code)  # best-effort; front cards fold into usd_total below
    return [_jumpstart_variant_summary(v, anchor=set_code) for v in
            sorted(variants, key=lambda d: d.get("name") or d.get("fileName") or "")]


def _precon_variant_summary(variant_meta: dict) -> dict:
    """Fetch one precon's MTGJSON deck file and roll up displayable stats.

    Precon twin of ``_jumpstart_variant_summary``, carrying the extra
    descriptive columns a precon checklist surfaces: ``type`` (product type,
    e.g. "Commander Deck"), ``release_date`` (from the DeckList entry), and
    ``commander`` (the commander-board card name(s), joined with "; "; blank
    for non-commander products). ``card_count``/``usd_total`` share the
    ``_rollup_deck_prices`` core with Jumpstart.
    """
    from . import mtgjson as mtgjson_mod
    file_name = variant_meta["fileName"]
    deck_data = mtgjson_mod.deck(file_name)
    # Precon checklists don't surface a top-card column; ignore those two.
    total_count, usd_total, _top_card, _top_card_usd, color_ci = _rollup_deck_prices(deck_data)
    commander = "; ".join(
        (c.get("name") or "") for c in (deck_data.get("commander") or [])
    )
    return {
        "file_name": file_name,
        # DeckList's ``code`` is the product's own set code (uppercase); lower
        # it for consistency with the rest of the codebase's code handling.
        "set": (variant_meta.get("code") or "").lower(),
        "deck_name": variant_meta.get("name") or file_name,
        # Combined color identity across the deck's cards, actual WUBRG letters
        # (deck convention — no 'M'). 'C' = colorless.
        "color": util.format_color_identity(color_ci, collapse_multicolor=False),
        "type": variant_meta.get("type") or "",
        "release_date": variant_meta.get("releaseDate") or "",
        "commander": commander,
        "card_count": total_count,
        "usd_total": usd_total,
    }


# Sentinel: default ``types`` for _build_precon_rows means "the modern-precon
# allow-set". We can't reference mtgjson.PRECON_MODERN_TYPES as a default arg
# because mtgjson is imported lazily (function-local) to avoid an import cycle.
_PRECON_TYPES_DEFAULT = object()


# Printings added by a LOOKUP (search fallback, art look-up, live floor, cart)
# instead of a full ``sync``. A set whose first rows came that way holds only a
# few of its printings, so it stays "unsynced" until ``sync`` pulls it whole.
# A ``catalog_settings`` key (V36): JSON list of lowercased set codes.
PARTIAL_SETS_KEY = "sets.partial"


def _partial_codes(conn) -> set[str]:
    value = db.catalog_setting(conn, PARTIAL_SETS_KEY)
    return set(json.loads(value)) if value else set()


def _save_partial_codes(conn, codes: set[str]) -> None:
    db.set_catalog_setting(conn, PARTIAL_SETS_KEY, json.dumps(sorted(codes)) if codes else None)


def upsert_lookup_cards(conn, cards: Iterable[dict]) -> int:
    """Upsert printings found by a lookup (not a full set sync). Sets that had
    no local rows before are marked partial, so ``unsynced_set_codes`` still
    reports them. Returns rows upserted."""
    cards = list(cards)
    if not cards:
        return 0
    codes = sorted({(c.get("set") or "").lower() for c in cards} - {""})
    present = {r[0] for r in conn.execute(
        f"SELECT DISTINCT set_code FROM cards WHERE set_code IN ({','.join('?' * len(codes))})", codes)} if codes else set()
    n = db.upsert_cards(conn, cards)
    if new := set(codes) - present:
        _save_partial_codes(conn, _partial_codes(conn) | new)
    return n


def _stale_cutoff(today: str | None, days: int) -> str:
    """ISO date ``days`` before ``today`` (``YYYY-MM-DD``; default: the current UTC date)."""
    from datetime import date, timedelta
    return (date.fromisoformat((today or db._utcnow_iso())[:10]) - timedelta(days=days)).isoformat()


def refresh_printing_prices(scryfall_ids: Iterable[str], *, older_than_days: int | None = None,
                            today: str | None = None) -> dict:
    """Re-read the prices of specific printings from Scryfall when they are stale
    (fetched more than ``older_than_days`` ago, default :data:`STALE_AFTER_DAYS`) or
    were fetched BEFORE the printing's release (a preorder price, which usually
    falls once product ships). Targeted — one ``/cards/collection`` batch per 75
    printings, not a whole-set sync. Upserted through :func:`upsert_lookup_cards`.

    Returns ``{"refreshed": n, "prices_at": oldest stamp, "preorder": bool}`` over
    the given printings after the read (``preorder`` = some price is still dated
    before its printing's release — Scryfall had nothing newer)."""
    ids = list(dict.fromkeys(i for i in scryfall_ids if i))
    if not ids:
        return {"refreshed": 0, "prices_at": None, "preorder": False}
    days = STALE_AFTER_DAYS if older_than_days is None else older_than_days
    cutoff = _stale_cutoff(today, days)

    def _state() -> list[tuple[str, str | None, str | None]]:
        with db.connect() as conn:
            return [(r[0], r[1], r[2]) for r in conn.execute(
                f"SELECT scryfall_id, prices_updated_at, released_at FROM cards WHERE scryfall_id IN ({','.join('?' * len(ids))})",
                ids)]

    def _preorder(stamp: str | None, released: str | None) -> bool:
        return bool(stamp and released and stamp[:10] < released[:10])

    due = [sid for sid, stamp, released in _state()
           if not stamp or stamp[:10] < cutoff or _preorder(stamp, released)]
    refreshed = 0
    if due:
        found, _missing = scryfall.collection([{"id": sid} for sid in due], live=True)   # never a cached body
        if found:
            with db.connect() as conn:
                with db.catalog_first(conn):
                    refreshed = upsert_lookup_cards(conn, found)
                conn.commit()
    after = _state()
    stamps = [stamp for _, stamp, _ in after if stamp]
    return {"refreshed": refreshed, "prices_at": min(stamps) if stamps else None,
            "preorder": any(_preorder(stamp, released) for _, stamp, released in after)}


def unsynced_set_codes(codes: Iterable[str]) -> list[str]:
    """Return the subset of ``codes`` (lowercased) with zero rows in ``cards``,
    or only the few printings a lookup added (see ``upsert_lookup_cards``).

    Used to decide which sets still need a Scryfall pull before a price
    rollup can see them.
    """
    wanted = sorted({c.lower() for c in codes if c})
    if not wanted:
        return []
    with db.connect() as conn:
        placeholders = ",".join("?" for _ in wanted)
        present = {
            row[0]
            for row in conn.execute(
                f"SELECT DISTINCT set_code FROM cards WHERE set_code IN ({placeholders})",
                wanted,
            ).fetchall()
        }
        present -= _partial_codes(conn)
    return [c for c in wanted if c not in present]


# Sets a full read left short (no or few English printings, e.g. Renaissance /
# Rinascimento): read, so ``unread_set_codes`` stops asking for them — for
# STALE_AFTER_DAYS, so a set still in preview is read again once it has released.
READ_SHORT_KEY = "sets.read_short"


def unread_set_codes(codes: Iterable[str]) -> list[str]:
    """``unsynced_set_codes`` plus the sets holding fewer than half of Scryfall's
    ``card_count`` locally — rows an old lookup added before V36 tracked partial
    sets (e.g. 33 of Lorwyn's 301). A synced set sits within a few printings of
    its count (English prints only), so half is a safe line. A set a full read
    already left short (``mark_read_short``) is never unread again."""
    wanted = sorted({c.lower() for c in codes if c})
    if not wanted:
        return []
    out = set(unsynced_set_codes(wanted))
    counts = {s["code"].lower(): s.get("card_count") or 0 for s in scryfall.all_sets()}
    with db.connect() as conn:
        ph = ",".join("?" for _ in wanted)
        local = dict(conn.execute(
            f"SELECT set_code, COUNT(*) FROM cards WHERE set_code IN ({ph}) GROUP BY set_code", wanted).fetchall())
        read_short = _read_short_codes(conn)
    out.update(c for c in wanted if local.get(c, 0) * 2 < counts.get(c, 0))
    return sorted(out - read_short)


def _read_short_at(conn) -> dict[str, str]:
    """{code: when a full read left it short} — entries older than STALE_AFTER_DAYS dropped."""
    try:
        marks = json.loads(db.catalog_setting(conn, READ_SHORT_KEY) or "{}")
    except ValueError:
        return {}
    if not isinstance(marks, dict):
        return {}
    cutoff = datetime.now(timezone.utc).timestamp() - STALE_AFTER_DAYS * 86400
    out = {}
    for code, at in marks.items():
        try:
            if datetime.fromisoformat(at).timestamp() >= cutoff:
                out[code] = at
        except (TypeError, ValueError):
            continue
    return out


def _read_short_codes(conn) -> set[str]:
    return set(_read_short_at(conn))


def mark_read_short(codes: Iterable[str]) -> None:
    """Remember sets a full read could not fill, so they are not read again for a while."""
    new = {c.lower() for c in codes if c}
    if not new:
        return
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with db.connect() as conn:
        marks = _read_short_at(conn) | {c: now for c in new}
        db.set_catalog_setting(conn, READ_SHORT_KEY, json.dumps(dict(sorted(marks.items()))))
        conn.commit()


# Prices older than this many days are considered stale and trigger a re-sync
# (or a warning under --no-refresh). MTG singles move week to week, so a week is
# the freshness budget.
STALE_AFTER_DAYS = 7


def stale_set_codes(codes: Iterable[str], *, today: str | None = None,
                    max_age_days: int = STALE_AFTER_DAYS) -> list[str]:
    """Return the subset of ``codes`` (lowercased) whose NEWEST local price is
    older than ``max_age_days``.

    Freshness is judged by ``MAX(prices_updated_at)`` per set_code — the most
    recently fetched price in that set. A set with zero local rows is NOT
    returned here (that's ``unsynced_set_codes``' job); this only flags sets that
    are present but stale. ``today`` (``YYYY-MM-DD``) is injectable for
    deterministic tests; it defaults to the current UTC date.
    """
    wanted = sorted({c.lower() for c in codes if c})
    if not wanted:
        return []
    cutoff = _stale_cutoff(today, max_age_days)
    with db.connect() as conn:
        placeholders = ",".join("?" for _ in wanted)
        rows = conn.execute(
            f"SELECT set_code, MAX(prices_updated_at) AS newest FROM cards "
            f"WHERE set_code IN ({placeholders}) GROUP BY set_code",
            wanted,
        ).fetchall()
    newest = {r["set_code"]: (r["newest"] or "") for r in rows}
    # Present-but-stale: has a row, and its newest price predates the cutoff.
    return [c for c in wanted if c in newest and newest[c][:10] < cutoff]


def plan_sync(codes: Iterable[str], *, today: str | None = None) -> dict[str, list[str]]:
    """Split ``codes`` into ``{"missing": [...], "stale": [...]}``.

    ``missing`` = sets with no local rows (always need syncing before pricing);
    ``stale`` = present-but-outdated sets (newest price older than
    ``STALE_AFTER_DAYS``), with missing sets excluded so they aren't double-counted.
    Always reports both; the CALLER decides whether to sync stale (auto-refresh)
    or merely warn about it (--no-refresh). The single source of truth for the
    sync-or-warn decision, shared by the value scripts (DRY)."""
    missing = unsynced_set_codes(codes)
    missing_set = set(missing)
    stale = [c for c in stale_set_codes(codes, today=today) if c not in missing_set]
    return {"missing": missing, "stale": stale}


def stale_warning(codes: Iterable[str], *, list_codes: bool = False) -> str | None:
    """The ONE wording seam for the stale-prices advisory, shared by every
    ``warn=``/``log=`` consumer (``mm query card-diff``, ``set_status``,
    ``card_diff_html``, ``ensure_priced``). Returns the message for a collected
    list of stale set codes, or ``None`` when the list is empty (nothing to warn).

    ``list_codes=True`` appends the sorted codes (what ``ensure_priced`` wants);
    the terse form (count only) is what the collection reports use. Uses
    ``STALE_AFTER_DAYS`` so the freshness budget lives in one place."""
    uniq = sorted(set(codes))
    if not uniq:
        return None
    msg = (f"{len(uniq)} set(s) have stale prices (>{STALE_AFTER_DAYS}d); "
           f"showing local — pass --refresh to re-sync")
    return f"{msg}: {', '.join(uniq)}" if list_codes else f"{msg}."


def ensure_priced(codes: Iterable[str], *, refresh_stale: bool = False,
                  today: str | None = None, log=None) -> dict[str, list[str]]:
    """Make sure ``codes`` have usable local prices before a valuation.

    **Local-first (the repo convention).** ALWAYS syncs genuinely MISSING sets
    (zero local rows — can't price what isn't there). Stale sets (newest price
    older than ``STALE_AFTER_DAYS``) are **left as-is and WARNED about by
    default** (``refresh_stale=False``); pass ``refresh_stale=True`` (the
    explicit ``--refresh`` opt-in) to additionally re-sync them. ``log`` (a
    ``print``-like callable) receives human progress lines; pass ``None`` to stay
    silent. Best-effort — a sync failure is logged and swallowed (the valuation
    just under-reports). Returns the ``plan_sync`` dict (``{"missing", "stale"}``)
    so the caller can render a stale-prices warning. The single DRY seam for
    "price from local, fetch only what's missing/explicitly-refreshed" shared by
    the value scripts; the id-keyed sibling is :func:`priced_map`.

    NOTE (2026-10): the default flipped from ``True`` to ``False`` — price
    commands are now local-first with an opt-in ``--refresh``, not
    auto-refresh-stale with an opt-out ``--no-refresh``. See CLAUDE.md
    § Price freshness."""
    plan = plan_sync(codes, today=today)
    to_sync = list(plan["missing"]) + (list(plan["stale"]) if refresh_stale else [])
    if to_sync and log:
        bits = []
        if plan["missing"]:
            bits.append(f"{len(plan['missing'])} missing")
        if refresh_stale and plan["stale"]:
            bits.append(f"{len(plan['stale'])} stale (>{STALE_AFTER_DAYS}d)")
        log(f"Syncing {len(to_sync)} set(s) [{', '.join(bits)}]: {', '.join(sorted(to_sync))}…")
    if to_sync:
        try:
            sync(to_sync)
        except Exception as e:  # noqa: BLE001 — a sync failure just under-reports
            if log:
                log(f"  ! sync failed: {e} (prices may under-report)")
    if not refresh_stale and plan["stale"] and log:
        log(f"  ! {stale_warning(plan['stale'], list_codes=True)}")
    return plan


def priced_map(scryfall_ids: Iterable[str], *, refresh: bool = False,
               today: str | None = None, warn=None, log=None, conn=None) -> dict[str, dict]:
    """Local-first ``{scryfall_id: prices-dict}`` — the id-keyed pricing seam.

    The convention entry point for "price these printings": read prices from the
    local ``cards`` table (never a blanket live fetch), and touch the network
    ONLY to fill genuine gaps. Steps:

    1. Read local prices via :func:`card_price_map` (identity + prices + each
       id's ``set_code`` + ``prices_updated_at``).
    2. **Unresolved** ids (no local ``cards`` row at all) → their set codes are
       unknown locally, so they can't be priced OR synced here; they're absent
       from the result (the caller treats them as unpriced). The collection-
       scoped callers (card_diff / set_status) pass ids materialized FROM
       ``cards``, so this set is empty by construction — but if any ever reach
       here (a future caller feeding a non-local id), they are reported via
       ``log`` rather than silently dropped to $0 (the old blanket live fetch
       would have priced them; local-first can't, so it says so loudly).
    3. **Stale** sets among the resolved ids (``MAX(prices_updated_at) >
       STALE_AFTER_DAYS``): if ``refresh`` → ``sync`` them and re-read; else →
       ``warn([codes])`` (if a callable was given) and use local as-is.

    Returns ``{scryfall_id: {"usd", "usd_foil", "prices_updated_at"}}`` for every
    id resolvable locally (post-refresh). ``warn`` is a callable receiving the
    list of STALE set codes (for the stale-not-refreshed notice); ``log`` is a
    ``print``-like callable for DIAGNOSTICS (a sync failure, unresolved ids) —
    kept distinct from ``warn`` so an error never pollutes the stale-codes tally.
    Both ``None`` stay silent. ``refresh=False`` is the local-first default (the
    ``--refresh`` opt-in flips it True).

    This replaces the blanket ``scryfall.collection`` live fetch that
    ``family_status._local_prices`` used to do — prices are already local, so
    re-fetching them every run was redundant network work. See CLAUDE.md
    § Price freshness."""
    ids = list(dict.fromkeys(s for s in scryfall_ids if s))  # dedupe, preserve order
    pm = card_price_map(ids, conn=conn)

    # F5 guard: ids with no local row can't be priced or synced here. Report them
    # via `log` (loud, not silent $0) rather than dropping — the old live fetch
    # would have priced them; local-first can't, so a future non-local caller
    # fails visibly instead of silently under-reporting.
    unresolved = [s for s in ids if s not in pm]
    if unresolved and log:
        log(f"  ! {len(unresolved)} id(s) have no local price row and were skipped "
            f"(not in the cards table; run `mm set sync` for their set).")

    if not pm:
        return {}

    referenced = {m["set_code"].lower() for m in pm.values() if m.get("set_code")}
    stale = stale_set_codes(referenced, today=today)
    if stale:
        if refresh:
            try:
                sync(sorted(stale))
            except Exception as e:  # noqa: BLE001 — a sync failure just leaves local prices
                if log:
                    log(f"  ! sync failed: {e} (prices may under-report)")
            pm = card_price_map(ids, conn=conn)  # re-read post-sync
        elif warn:
            warn(sorted(stale))

    return {
        sid: {
            "usd": m.get("prices_usd"),
            "usd_foil": m.get("prices_usd_foil"),
            "prices_updated_at": m.get("prices_updated_at"),
        }
        for sid, m in pm.items()
    }


def prices_as_of(scryfall_ids: Iterable[str]) -> tuple[str | None, str | None]:
    """Return ``(newest, oldest)`` ``prices_updated_at`` (date part) across the
    given printings' local rows — the price-freshness basis for a valuation.
    Both ``None`` when nothing resolves. Lets a report print a "prices fetched"
    footer so a stale run is visible even when auto-refresh was skipped."""
    pm = card_price_map(scryfall_ids)
    stamps = sorted(m["prices_updated_at"][:10] for m in pm.values()
                    if m.get("prices_updated_at"))
    if not stamps:
        return None, None
    return stamps[-1], stamps[0]


def prices_fetched_note(
    scryfall_ids: Iterable[str],
    *,
    prefix: str = "Prices fetched",
    oldest_style: str = "parenthetical",
    period: bool = False,
    local_fallback: str | None = None,
) -> str | None:
    """Render the one-line price-freshness footer every value report prints.

    Wraps :func:`prices_as_of` + the newest/oldest branch that
    ``construct_value``, ``sealed_value``, and ``edhrec_report`` each
    hand-rolled. The two existing shapes are both reproducible:

    - ``oldest_style="parenthetical"`` (construct/sealed): ``"Prices fetched: NEW"``,
      or ``"Prices fetched: NEW (oldest referenced: OLD)"`` when they differ.
    - ``oldest_style="range"`` (edhrec): ``"Prices fetched: OLD–NEW"`` when they
      differ, else ``"Prices fetched: NEW"``.

    ``period=True`` appends a trailing ``.``. When nothing resolves, returns
    ``local_fallback`` (``None`` → caller omits the line entirely, matching
    construct/sealed; a string → edhrec's ``"Prices: local (best-effort)."``).
    """
    newest, oldest = prices_as_of(scryfall_ids)
    dot = "." if period else ""
    if not newest:
        return local_fallback
    if not oldest or oldest == newest:
        return f"{prefix}: {newest}{dot}"
    if oldest_style == "range":
        return f"{prefix}: {oldest}–{newest}{dot}"
    return f"{prefix}: {newest} (oldest referenced: {oldest}){dot}"


def _build_precon_rows(
    set_code: str | None = None,
    *,
    only_type: str | None = None,
    types=_PRECON_TYPES_DEFAULT,
    include_collector: bool = False,
    sync_all: bool = False,
    prepopulate_from_counts: bool = False,
    progress=None,
) -> list[dict]:
    """Enumerate physical precon products and roll each up.

    ``set_code=None`` (the default) spans every set — the precon catalog is
    global. ``types`` defaults to ``mtgjson.PRECON_MODERN_TYPES``; pass
    ``types=None`` for every physical type. Rolling up
    ``card_count``/``commander`` fetches each precon's per-deck JSON from
    MTGJSON (cached forever), so a first all-sets run makes one request per
    precon.

    ``usd_total`` is best-effort: it prices only cards already present in the
    local ``cards`` table, so it's blank for sets not yet synced. With
    ``sync_all=True``, every set referenced by the catalog's cards is synced
    from Scryfall first (batched), so all totals populate — slower, and it
    grows the local cards table with sets you may not own. ``progress`` is an
    optional ``callable(str)`` for status lines.

    With ``prepopulate_from_counts=True`` (the ``modify`` flavor) each row's
    ``constructed_qty``/``deconstructed_qty`` are filled from the REAL deck
    collection via ``decks.precon_unit_counts()`` (0 when the precon isn't
    owned) — the writer emits the two-column layout. Otherwise (the ``add``
    flavor) those are ``None`` and the writer emits a single ``acquired_qty``
    column instead (ingest splits the states). Sorted newest-first, then by
    ``(type, deck_name)``.
    """
    from . import mtgjson as mtgjson_mod
    if types is _PRECON_TYPES_DEFAULT:
        types = mtgjson_mod.PRECON_MODERN_TYPES
    variants = mtgjson_mod.precon_variants(
        set_code, only_type=only_type, types=types,
        include_collector=include_collector,
    )
    if not variants:
        return []

    if sync_all:
        # Pre-pass: fetch each deck once (cached after) to collect every set its
        # cards belong to — including cross-set reprints (a FIC deck's FIN
        # cards) — then sync only the sets not already local, in one batched
        # call. The rollup below re-reads the same cached deck JSON for free.
        referenced: set[str] = set()
        for v in variants:
            deck_data = mtgjson_mod.deck(v["fileName"])
            for board_key in ("commander", "mainBoard", "sideBoard"):
                for entry in deck_data.get(board_key) or []:
                    sc = entry.get("setCode")
                    if sc:
                        referenced.add(sc.lower())
        missing = unsynced_set_codes(referenced)
        if progress:
            progress(f"{len(referenced)} sets referenced; {len(missing)} not yet local — syncing…")
        if missing:
            n = sync(missing)
            if progress:
                progress(f"synced {len(missing)} sets → {n} cards upserted")

    from . import mtgjson as _mtg
    summaries = [_precon_variant_summary(v) for v in variants]

    # Fill columns: prefilled from the real deck collection for the `modify`
    # flavor, blank (None) for `add`. Derive all counts in one query, join by
    # fileName. Each row also carries a `suggested_state` (built|deconstructed)
    # so the writer/summary can steer pool-shaped products (Starter Collection,
    # Scene Box) to default to deconstructed.
    counts = {}
    if prepopulate_from_counts:
        from . import decks as decks_mod
        counts = decks_mod.precon_unit_counts()
    for s in summaries:
        s["suggested_state"] = _mtg.default_precon_state(
            s["file_name"], name=s.get("deck_name"))
        if prepopulate_from_counts:
            c, d = counts.get(s["file_name"], (0, 0))
            s["constructed_qty"] = c
            s["deconstructed_qty"] = d
            s["acquired_qty"] = None  # add-mode column, unused in modify
        else:
            # add mode: single acquired_qty column; per-state columns unused.
            s["constructed_qty"] = None
            s["deconstructed_qty"] = None
            s["acquired_qty"] = None

    # Newest first (release_date is an ISO date string, so reverse-lex works),
    # then cluster like product types, then name.
    summaries.sort(key=lambda r: (r["release_date"], r["type"], r["deck_name"]),
                   reverse=True)
    return summaries


def write_jumpstart_list_xlsx(set_code: str, out_path: Path,
                              *, slug: str | None = None) -> int:
    """Emit a fillable XLSX of every Jumpstart pack variant for ``set_code``.

    Row schema: file_name | theme | color | top_card | top_card_usd |
    card_count | usd_total | acquired_qty

    ``acquired_qty`` = how many copies of that pack you acquired. Ingest SPLITS
    it deterministically: if the pack is net-new to your collection, the first
    copy is kept *constructed* (a ``pack:*`` recipe + one auto-composed physical
    copy) and any remaining copies are recorded as *deconstructed* (tracked deck
    rows, cards loose); if you already own a built copy, every acquired copy is
    deconstructed. You never pre-declare states. Hidden ``_meta`` sheet declares
    ``kind=jumpstart`` so ingest can dispatch the correct branch. Returns
    ``rows_written``.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    from . import __version__

    rows = _build_jumpstart_rows(set_code)
    if not rows:
        raise ValueError(
            f"no Jumpstart variants found for set {set_code!r}. "
            f"Check `mm mtgjson decks --set {set_code}` for available decks."
        )

    wb = Workbook()
    ws = wb.active
    ws.title = "checklist"

    headers = ["file_name", "theme", "color", "top_card", "top_card_usd",
               "card_count", "usd_total", "acquired_qty"]
    ws.append(headers)
    for col, _ in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col)
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal="left")

    qty_fill = PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid")

    # acquired_qty is a non-negative integer (blank = 0): how many copies you
    # opened. Ingest decides built vs deconstructed.
    acquired_validator = DataValidation(type="whole", operator="greaterThanOrEqual",
                                        formula1=0, allow_blank=True)
    acquired_validator.error = "Enter a non-negative integer (copies acquired; blank = 0)."
    acquired_validator.errorTitle = "Invalid acquired_qty"
    ws.add_data_validation(acquired_validator)

    for r in rows:
        ws.append([
            r["file_name"],
            r["theme"],
            r["color"],
            r["top_card"],
            r["top_card_usd"],
            r["card_count"],
            r["usd_total"],
            None,
        ])
    last_row = ws.max_row

    # col 8 = acquired_qty (non-negative int)
    acquired_letter = get_column_letter(8)
    acquired_validator.add(f"{acquired_letter}2:{acquired_letter}{last_row}")
    for r in range(2, last_row + 1):
        ws.cell(row=r, column=8).fill = qty_fill

    # Currency format: col 5 = top_card_usd (unit price), col 7 = usd_total (pack).
    for row_idx in range(2, last_row + 1):
        ws.cell(row=row_idx, column=5).number_format = '"$"#,##0.00'
        ws.cell(row=row_idx, column=7).number_format = '"$"#,##0.00'

    # cols: 3 = color (narrow), 4 = top_card (name, wide).
    widths = {1: 22, 2: 24, 3: 7, 4: 24, 5: 11, 6: 11, 7: 11, 8: 13}
    for col_idx, w in widths.items():
        ws.column_dimensions[get_column_letter(col_idx)].width = w

    ws.freeze_panes = "A2"

    meta_ws = wb.create_sheet("_meta")
    meta_ws.sheet_state = "hidden"
    meta_ws.append(["key", "value"])
    meta_ws["A1"].font = Font(bold=True)
    meta_ws["B1"].font = Font(bold=True)

    code = set_code.lower()
    meta = {
        # `kind` is the dispatch key for `mm set ingest`. New value 'jumpstart'
        # routes to the Jumpstart importer; existing values 'inventory' and
        # 'missing' route to their own paths.
        "kind": "jumpstart",
        "anchor_code": code,
        "set_codes": code,
        "slug": slug or out_path.stem,
        "mode": "add",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "magic_manager_version": __version__,
    }
    for k, v in meta.items():
        meta_ws.append([k, v])

    out_path.parent.mkdir(parents=True, exist_ok=True)
    for _ws in wb.worksheets:
        util.apply_base_font_size(_ws)
    wb.save(out_path)
    return last_row - 1


def write_jumpstart_list_md(set_code: str, out_path: Path,
                            *, slug: str | None = None) -> int:
    """Markdown twin of ``write_jumpstart_list_xlsx``.

    Line shape (after YAML frontmatter):

        - Toph_TLE — Toph — Sokka, Master Strategist ($12.50) — 15 cards — $4.20 [A:0]

    The segment after the theme is the pack's most expensive gameplay card and
    its (shipped-finish) value. Parser keys on the leading file_name token and
    the trailing bracket, so this middle prose doesn't break ingest. The
    ``[A:n]`` bracket holds ``acquired_qty`` — how many copies you opened; ingest
    splits them into constructed vs deconstructed automatically.
    """
    from . import __version__

    rows = _build_jumpstart_rows(set_code)
    if not rows:
        raise ValueError(
            f"no Jumpstart variants found for set {set_code!r}. "
            f"Check `mm mtgjson decks --set {set_code}` for available decks."
        )

    code = set_code.lower()
    meta = {
        "kind": "jumpstart",
        "anchor_code": code,
        "set_codes": code,
        "slug": slug or out_path.stem,
        "mode": "add",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "magic_manager_version": __version__,
    }

    out_lines: list[str] = ["---"]
    for k, v in meta.items():
        out_lines.append(f"{k}: {v}")
    out_lines.append("---")
    out_lines.append("")
    out_lines.append(f"# {code.upper()} Jumpstart variants ({len(rows)} packs)")
    out_lines.append("")
    out_lines.append(
        "Edit the `[A:n]` bracket per row: `A` = how many copies of that pack "
        "you acquired. Ingest keeps the first copy of a net-new pack *constructed* "
        "(creates a `pack:*` recipe + auto-composes one physical copy) and records "
        "the rest as *deconstructed* (tracked rows, cards loose); if you already "
        "own a built copy, every copy is deconstructed. "
        "Save, then run `mm set ingest` to apply."
    )
    out_lines.append("")
    for r in rows:
        usd = r["usd_total"]
        usd_seg = f"${usd:.2f}" if usd is not None else "—"
        top_card = r.get("top_card")
        top_usd = r.get("top_card_usd")
        top_seg = f"{top_card} (${top_usd:.2f})" if top_card and top_usd is not None else "—"
        color = r.get("color") or "C"
        out_lines.append(
            f"- {r['file_name']} — {r['theme']} — {color} — {top_seg} — "
            f"{r['card_count']} cards — {usd_seg} [A:0]"
        )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    return len(rows)


def _precon_list_meta(slug: str, out_stem: str, *, mode: str,
                      only_type: str | None,
                      all_physical: bool, include_collector: bool) -> dict:
    """Shared ``_meta`` for the (global, all-sets) precon catalog.

    No ``anchor_code``/``set_codes`` — the catalog spans every set, so ingest
    derives each row's set from its ``Words_CODE`` fileName and syncs on demand.
    ``mode`` is ``add`` (blank fill columns; ingest adds the entered counts) or
    ``modify`` (columns prefilled from the live deck counts; ingest applies the
    signed delta vs the prefilled value).
    """
    from . import __version__
    return {
        # `kind` is the dispatch key for `mm set ingest`. 'precon' routes to
        # the shared deck-checklist engine (as 'jumpstart' does); 'inventory'
        # and 'missing' route to their own paths.
        "kind": "precon",
        "mode": mode,
        "slug": slug or out_stem,
        # Provenance: which slice of Magic's precons this catalog covers.
        "only_type": only_type or "",
        "all_physical": "1" if all_physical else "0",
        "include_collector": "1" if include_collector else "0",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "magic_manager_version": __version__,
    }


def _add_precon_banner_sheet(wb, mode: str) -> None:
    """Visible ``README`` sheet for the precon catalog, stating its ingest
    semantics — the precon twin of ``_add_mode_banner_sheet``."""
    from openpyxl.styles import Alignment, Font, PatternFill

    banner = wb.create_sheet("README", 0)
    if mode == "modify":
        color = "C00000"
        lines = [
            "⚠  MODIFY precon catalog — read before editing",
            "",
            "constructed_qty / deconstructed_qty are prefilled with your",
            "current precon units (counted live from your collection).",
            "",
            "Ingest applies the DIFFERENCE as a new transaction:",
            "  constructed 1 → 2  builds another copy (adds its cards + a deck).",
            "  constructed 2 → 1  is NOT applied here — removing a copy is an",
            "                     explicit action: run `mm deck delete <slug>`.",
            "                     The count updates automatically once you do.",
            "Untouched rows are left alone.",
        ]
    else:
        color = "548235"
        lines = [
            "ADD precon catalog — record copies you acquired",
            "",
            "acquired_qty = how many copies of each product you got. That's all",
            "  you enter — ingest decides the states for you:",
            "",
            "  • net-new buildable precon → 1st copy kept CONSTRUCTED (a deck +",
            "    its cards), any remaining copies recorded DECONSTRUCTED (tracked",
            "    rows, cards loose).",
            "  • you already own a built copy → every acquired copy DECONSTRUCTED.",
            "  • products with no real decklist (Starter Collection, Scene Box)",
            "    → all copies DECONSTRUCTED (cards loose, a marker deck row per",
            "    copy).",
            "",
            "Built vs deconstructed counts stay derivable from your decks, so you",
            "never have to know your prior collection when filling this in.",
            "Ingest ADDS these; it never removes.",
        ]
    title_font = Font(bold=True, size=13, color="FFFFFF")
    title_fill = PatternFill(start_color=color, end_color=color, fill_type="solid")
    for i, text in enumerate(lines, start=1):
        cell = banner.cell(row=i, column=1, value=text)
        if i == 1:
            cell.font = title_font
            cell.fill = title_fill
        cell.alignment = Alignment(horizontal="left", vertical="center")
    banner.column_dimensions["A"].width = 72
    banner.sheet_properties.tabColor = color
    if "checklist" in wb.sheetnames:
        wb.active = wb.sheetnames.index("checklist")


def write_precon_list_xlsx(out_path: Path, *,
                           slug: str | None = None,
                           mode: str = "add",
                           only_type: str | None = None,
                           all_physical: bool = False,
                           include_collector: bool = False,
                           sync_all: bool = False,
                           progress=None) -> int:
    """Emit a fillable XLSX cataloging preconstructed products across ALL sets.

    The precon catalog is global — there are only a handful of precons per set,
    so this is one master list you populate once, not a per-set file. Scope
    defaults to the modern-constructed product types (``PRECON_MODERN_TYPES``);
    ``only_type`` narrows to one type, ``all_physical=True`` opens it to every
    physical product. ``… Collector's Edition`` twins are excluded unless
    ``include_collector=True``.

    Row schema (add mode): file_name | set | deck_name | color | type |
    release_date | commander | card_count | usd_total | acquired_qty
    Row schema (modify mode): … | constructed_qty | deconstructed_qty

    In ``mode=add`` (default) a single ``acquired_qty`` column records how many
    copies of each product you got; ingest SPLITS it deterministically (net-new
    buildable → 1 built + rest deconstructed; already-built → all deconstructed;
    products with no real decklist → all deconstructed). In ``mode=modify`` the
    two per-state columns track built vs torn-down copies AS UNITS, prefilled
    from the live deck counts (your current collection); ingest applies the
    SIGNED DELTA vs the prefilled value — a new transaction, not a history
    rewrite. ``usd_total`` is best-effort — blank for sets not yet in the local
    cards table; pass ``sync_all=True`` to sync every referenced set first
    (slower; ``progress`` is a status callback). Hidden ``_meta`` declares
    ``kind=precon`` + ``mode``. Returns ``rows_written``.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    rows = _build_precon_rows(
        only_type=only_type,
        types=(None if all_physical else _PRECON_TYPES_DEFAULT),
        include_collector=include_collector,
        sync_all=sync_all,
        prepopulate_from_counts=(mode == "modify"),
        progress=progress,
    )
    if not rows:
        raise ValueError(
            "no precon variants found"
            + (f" of type {only_type!r}" if only_type else "")
            + ". Check `mm mtgjson decks` for available decks."
        )

    wb = Workbook()
    ws = wb.active
    ws.title = "checklist"

    is_modify = mode == "modify"
    base_headers = ["file_name", "set", "deck_name", "color", "type",
                    "release_date", "commander", "card_count", "usd_total"]
    fill_headers = (["constructed_qty", "deconstructed_qty"]
                    if is_modify else ["acquired_qty"])
    headers = base_headers + fill_headers
    ws.append(headers)
    for col, _ in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col)
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal="left")

    qty_fill = PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid")

    # Fill columns are non-negative counts (copies acquired, or per-state units).
    count_validator = DataValidation(type="whole", operator="greaterThanOrEqual",
                                     formula1=0, allow_blank=True)
    count_validator.error = "Enter a non-negative integer (or leave blank for 0)."
    count_validator.errorTitle = "Invalid count"
    ws.add_data_validation(count_validator)

    n_base = len(base_headers)  # 9
    for r in rows:
        base_cells = [
            r["file_name"], r["set"].upper(), r["deck_name"], r["color"],
            r["type"], r["release_date"], r["commander"], r["card_count"],
            r["usd_total"],
        ]
        if is_modify:
            fill_cells = [r.get("constructed_qty"), r.get("deconstructed_qty")]
        else:
            fill_cells = [r.get("acquired_qty")]
        ws.append(base_cells + fill_cells)
    last_row = ws.max_row

    # Fill columns start right after the base columns.
    fill_col_idxs = range(n_base + 1, n_base + 1 + len(fill_headers))
    for col_idx in fill_col_idxs:
        letter = get_column_letter(col_idx)
        count_validator.add(f"{letter}2:{letter}{last_row}")
        for r in range(2, last_row + 1):
            ws.cell(row=r, column=col_idx).fill = qty_fill

    # usd_total is col 9.
    for row_idx in range(2, last_row + 1):
        ws.cell(row=row_idx, column=9).number_format = '"$"#,##0.00'

    # col 4 = color (WUBRG letters, narrow). Fill-column widths follow the base.
    widths = {1: 34, 2: 6, 3: 30, 4: 7, 5: 18, 6: 13, 7: 26, 8: 11, 9: 11}
    if is_modify:
        widths.update({10: 15, 11: 17})
    else:
        widths[10] = 13
    for col_idx, w in widths.items():
        ws.column_dimensions[get_column_letter(col_idx)].width = w

    ws.freeze_panes = "A2"

    meta_ws = wb.create_sheet("_meta")
    meta_ws.sheet_state = "hidden"
    meta_ws.append(["key", "value"])
    meta_ws["A1"].font = Font(bold=True)
    meta_ws["B1"].font = Font(bold=True)

    meta = _precon_list_meta(slug, out_path.stem, mode=mode, only_type=only_type,
                             all_physical=all_physical,
                             include_collector=include_collector)
    for k, v in meta.items():
        meta_ws.append([k, v])

    _add_precon_banner_sheet(wb, mode)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    for _ws in wb.worksheets:
        util.apply_base_font_size(_ws)
    wb.save(out_path)
    return last_row - 1


def write_precon_list_md(out_path: Path, *,
                         slug: str | None = None,
                         mode: str = "add",
                         only_type: str | None = None,
                         all_physical: bool = False,
                         include_collector: bool = False,
                         sync_all: bool = False,
                         progress=None) -> int:
    """Markdown twin of ``write_precon_list_xlsx`` (global, all-sets catalog).

    Line shape (after YAML frontmatter):

        add:    - CounterBlitzFinalFantasyX_FIC — FIC — Counter Blitz — … — $142.50 [A:0]
        modify: - CounterBlitzFinalFantasyX_FIC — FIC — Counter Blitz — … — $142.50 [C:0 D:0]

    In ``mode=add`` the ``[A:n]`` bracket holds ``acquired_qty`` (copies you got;
    ingest splits the states). In ``mode=modify`` the ``[C:c D:d]`` bracket
    holds the per-state absolute counts, prefilled from the live deck counts.
    ``sync_all``/``progress`` behave as on ``write_precon_list_xlsx``.
    """
    rows = _build_precon_rows(
        only_type=only_type,
        types=(None if all_physical else _PRECON_TYPES_DEFAULT),
        include_collector=include_collector,
        sync_all=sync_all,
        prepopulate_from_counts=(mode == "modify"),
        progress=progress,
    )
    if not rows:
        raise ValueError(
            "no precon variants found"
            + (f" of type {only_type!r}" if only_type else "")
            + ". Check `mm mtgjson decks` for available decks."
        )

    meta = _precon_list_meta(slug, out_path.stem, mode=mode, only_type=only_type,
                             all_physical=all_physical,
                             include_collector=include_collector)

    out_lines: list[str] = ["---"]
    for k, v in meta.items():
        out_lines.append(f"{k}: {v}")
    out_lines.append("---")
    out_lines.append("")
    scope = only_type if only_type else ("all physical products" if all_physical
                                         else "modern constructed precons")
    out_lines.append(f"# Precon catalog — {scope} ({len(rows)} decks, all sets)")
    out_lines.append("")
    if mode == "modify":
        out_lines.append(
            "> ⚠ **MODIFY precon catalog.** The `[C:c D:d]` brackets are prefilled "
            "with your current precon decks (counted live from your collection). "
            "Ingest applies the DIFFERENCE: raising `C` builds another copy (adds its "
            "cards + a deck); lowering `C` is NOT applied here — removing a copy is an "
            "explicit action (`mm deck delete <slug>`), and the count updates once you "
            "do. Untouched rows are left alone."
        )
    else:
        out_lines.append(
            "> **ADD precon catalog.** Edit the `[A:n]` bracket per row: `A` = how many "
            "copies of that product you acquired. Ingest SPLITS them: a net-new "
            "buildable precon keeps the first copy constructed (deck + cards) and records "
            "the rest deconstructed; if you already own a built copy, all go deconstructed; "
            "products with no real decklist (Starter Collection, Scene Box) go all "
            "deconstructed. Ingest ADDS these; it never removes anything."
        )
    out_lines.append("")
    out_lines.append("Save, then run `mm set ingest` to apply.")
    out_lines.append("")
    for r in rows:
        usd = r["usd_total"]
        usd_seg = f"${usd:.2f}" if usd is not None else "—"
        color = r.get("color") or "C"
        if mode == "modify":
            c = r.get("constructed_qty") or 0
            d = r.get("deconstructed_qty") or 0
            bracket = f"[C:{c} D:{d}]"
            hint = "  ← deconstructed" if r.get("suggested_state") == "deconstructed" else ""
        else:
            bracket = "[A:0]"
            hint = "  ← deconstructed" if r.get("suggested_state") == "deconstructed" else ""
        out_lines.append(
            f"- {r['file_name']} — {r['set'].upper()} — {r['deck_name']} — {color} — "
            f"{r['type']} — {r['card_count']} cards — {usd_seg} {bracket}{hint}"
        )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    return len(rows)


def _slug_theme(theme: str, set_code: str) -> str:
    """Build a deck slug for a Jumpstart pack: ``pack:<theme>-<setcode>``."""
    raw_theme = "".join(c if c.isalnum() else "-" for c in theme.lower())
    while "--" in raw_theme:
        raw_theme = raw_theme.replace("--", "-")
    raw_theme = raw_theme.strip("-")
    return f"pack:{raw_theme}-{set_code.lower()}"


# ---------------------------------------------------------------------------
# Deck-checklist ingest engine.
#
# Taxonomy: a *precon* (preconstructed product) is the base concept; a
# Jumpstart pack is one species of precon. So the ingest is a single engine
# both kinds share — NOT a Jumpstart path with a precon clone bolted on. The
# only per-kind differences are (a) how a deck's slug is derived and (b) which
# ``format`` the created deck gets. ``ingest_jumpstart_from_path`` below is a
# thin specialization wrapper preserved for its callers.
# ---------------------------------------------------------------------------

# What each ``kind`` contributes to the shared engine:
#   slug_fn(deck_name)  -> the deck slug to create (or None to let
#                          ``import_precon`` derive it from the deck name), and
#   deck_format         -> the ``format`` passed to ``import_precon`` (None lets
#                          it derive ``commander`` for Commander decks, else null).
def _deck_checklist_kind_config(kind: str, set_code: str):
    from . import decks as decks_mod
    if kind == "jumpstart":
        # pack:<theme>-<code> slugs; every pack is a 'jumpstart'-format deck.
        return (lambda name: _slug_theme(name, set_code)), "jumpstart"
    if kind == "precon":
        # Slug derived from the deck name (as `mm deck import-precon` does) — a
        # CONCRETE base slug so the acquired-checklist engine can number -2/-3
        # copies; format left to import_precon's type-based default.
        return decks_mod._slug, None
    raise ValueError(f"unknown deck-checklist kind: {kind!r}")


def plan_precon_split(file_name: str, *, name: str | None, n: int,
                      existing_built: int) -> tuple[int, int]:
    """Split ``n`` acquired copies into ``(built, deconstructed)`` counts — the
    single source of truth for ADD-mode state assignment.

    Rules (shared by the ingest engine :func:`_apply_acquired_checklist` and the
    pre-ingest preview :func:`_summarize_deck_checklist`, so the two can never
    disagree about what an add-mode fill will do):
      - product with no real decklist (``default_precon_state != "built"``) →
        ``(0, n)`` (all deconstructed / loose);
      - buildable & none built yet (``existing_built == 0``) → ``(1, n-1)``
        (keep one built, rest deconstructed);
      - buildable & already own a built copy → ``(0, n)``.

    ``default_precon_state`` is a best-effort MTGJSON lookup; a network failure
    falls back to buildable (the common case). Pure — no DB writes.
    """
    from . import mtgjson as mtgjson_mod  # lazy: avoids sets↔mtgjson import cycle
    try:
        buildable = mtgjson_mod.default_precon_state(file_name, name=name) == "built"
    except mtgjson_mod.MtgJsonError:
        buildable = True  # network/data failure → assume buildable (common case)
    if not buildable:
        return (0, n)
    if existing_built == 0:
        return (1, n - 1)
    return (0, n)


def _apply_acquired_checklist(parsed, *, slug_fn, deck_format) -> dict:
    """Apply an ADD-mode deck checklist: one ``acquired_qty`` per row, split
    deterministically into built / deconstructed units (the shared add-mode
    engine for BOTH jumpstart and precon).

    You record only how many copies of each product you acquired; ingest decides
    the states so you never have to know your prior collection at fill time:

      - **Products with no real decklist** (Starter Collection, Scene Box —
        ``default_precon_state != "built"``): all N copies → ``deconstructed``.
      - **Buildable, none built yet:** the 1st copy → ``built`` (recipe +
        auto-composed), the remaining N-1 → ``deconstructed``.
      - **Buildable, already own ≥1 built copy:** all N → ``deconstructed``.

    Every copy — built or deconstructed — gets a tracked ``decks`` row
    (distinct ``-2``/``-3`` slugs) via :func:`_build_precon_copies`, so built vs
    deconstructed counts stay derivable from the decks table. There is no silent
    collision skip: a redundant copy becomes a tracked deconstructed row.

    ``slug_fn(deck_name)`` yields the base slug (``pack:<theme>-<code>`` for
    jumpstart, name-derived for precon); ``deck_format`` is the created deck's
    format (``"jumpstart"`` or ``None``).

    Returns the unified summary: ``rows_total``/``rows_acted``/``built``/
    ``deconstructed``/``inv_qty_total``/``per_row``/``warnings``. Each
    ``per_row`` carries ``acquired_qty``, ``net_new`` (a copy was kept built),
    ``built``/``torn_down``, ``slug``/``slugs``, ``missing_sids``, ``error``.
    """
    from . import decks as decks_mod, mtgjson as mtgjson_mod

    summary: dict = {
        "rows_total": len(parsed.rows),
        "rows_acted": 0,
        "built": 0,
        "deconstructed": 0,
        "inv_qty_total": 0,
        "per_row": [],
        "warnings": list(parsed.warnings),
    }

    for row in parsed.rows:
        n = row.acquired_qty
        if n <= 0:
            continue
        summary["rows_acted"] += 1
        per_row: dict = {
            "file_name": row.file_name,
            "label": row.theme,
            "acquired_qty": n,
            "net_new": False,
            "built": 0,
            "torn_down": 0,
            "slug": None,
            "slugs": [],
            "missing_sids": [],
            "error": None,
        }

        # Resolve the display name (label + slug seed) from MTGJSON when the
        # parser couldn't capture it (md path, or the precon 'deck_name' column
        # the shared parser doesn't read).
        deck_name = row.theme
        if not deck_name:
            try:
                deck_name = mtgjson_mod.deck(row.file_name).get("name") or row.file_name
            except mtgjson_mod.MtgJsonError as e:
                per_row["error"] = f"could not fetch deck JSON: {e}"
                summary["per_row"].append(per_row)
                continue
            per_row["label"] = deck_name
        base_slug = slug_fn(deck_name)

        try:
            existing_built = decks_mod.precon_unit_counts_for(row.file_name)[0]
            n_built, n_decon = plan_precon_split(
                row.file_name, name=deck_name, n=n, existing_built=existing_built)
            per_row["net_new"] = n_built == 1

            if n_built:
                _build_precon_copies(base_slug=base_slug, file_name=row.file_name,
                                     n=n_built, state="built", deck_format=deck_format,
                                     summary=summary, per_row=per_row)
            if n_decon:
                _build_precon_copies(base_slug=base_slug, file_name=row.file_name,
                                     n=n_decon, state="deconstructed", deck_format=deck_format,
                                     summary=summary, per_row=per_row)
            per_row["slug"] = per_row["slugs"][0] if per_row["slugs"] else None
        except (mtgjson_mod.MtgJsonError, ValueError) as e:
            per_row["error"] = str(e)

        summary["per_row"].append(per_row)

    return summary


def _build_precon_copies(*, base_slug: str, file_name: str, n: int, state: str,
                         deck_format, summary: dict, per_row: dict) -> None:
    """Create ``n`` deck-unit copies of one precon/pack in a single ``state``,
    numbering distinct ``-2``/``-3`` slugs and tallying into ``summary``/``per_row``.

    Shared by both add-mode (:func:`_apply_acquired_checklist`) and modify-mode
    (:func:`_apply_precon_checklist`) engines. Each copy is a tracked ``decks``
    row via ``import_precon(precon_state=state)``: ``built`` also pledges one
    physical copy (``deck_assign_from_composition``); ``deconstructed`` leaves
    the cards loose. ``deck_format`` is the created deck's format
    (``"jumpstart"`` for packs, ``None`` for precons — import_precon derives it).
    Mutates ``summary`` (``built``/``deconstructed``/``inv_qty_total``) and
    ``per_row`` (``built``/``torn_down``/``slugs``/``missing_sids``).
    """
    from . import decks as decks_mod
    for _ in range(n):
        with db.connect() as conn:
            copy_slug = decks_mod.unique_slug(conn, base_slug)
        r = decks_mod.import_precon(
            file_name, slug=copy_slug, format=deck_format, copies=1,
            add_inventory=True,
            deconstruct=(state != "built"),  # loose cards for deconstructed
            precon_state=state,
        )
        per_row["slugs"].extend(r["effective_slugs"])
        per_row["missing_sids"].extend(r["missing_sids"])
        summary["inv_qty_total"] += r["inv_qty_total"]
        if state == "built":
            eff = r["effective_slugs"][0] if r["effective_slugs"] else copy_slug
            if eff:
                decks_mod.deck_assign_from_composition(eff)
            per_row["built"] += 1
            summary["built"] += 1
        else:  # deconstructed
            per_row["torn_down"] += 1
            summary["deconstructed"] += 1


def _apply_precon_checklist(parsed, *, mode: str) -> dict:
    """Apply per-state precon UNIT counts as a signed transaction against the
    ``decks`` table — the single source of truth (there is no ledger).

    Two callers use this EXPLICIT per-state engine (constructed/deconstructed
    columns, not a single acquired_qty):
      - ``mm deck add-precon`` (mode='add') — explicit ``-c``/``-d`` flags.
      - checklist ingest, ``modify`` flavor — columns prefilled from the live
        deck counts; the delta applied is (entered − current) per column.
    (The ADD-mode *checklist* — a single ``acquired_qty`` — routes to
    :func:`_apply_acquired_checklist` instead, which splits the states for you.)

    Precon rows track built (``constructed_qty`` → ``row.keep_qty``) and
    torn-down (``deconstructed_qty``) copies as UNITS. Current counts are
    DERIVED from decks via ``precon_unit_counts_for`` (built, deconstructed):

      - ``add`` mode: the entered counts ARE the delta — add that many copies of
        each state on top of what's already owned.
      - ``modify`` mode: the entered numbers are absolute targets prefilled from
        the real counts, so the delta is (entered − current) per column.

    Applying a positive delta creates that many deck rows via
    :func:`_build_precon_copies` (distinct ``-2``/``-3`` slugs) in the matching
    state: ``built`` pledges one physical copy; ``deconstructed`` leaves the
    cards loose. Any negative delta (lowering a count) is NOT applied — it warns
    and points at ``mm deck delete <slug>``; the derived count updates when the
    user actually deletes. No history rewrite via the checklist.

    Returns a summary with ``rows_total``/``rows_acted``/``built``/
    ``deconstructed``/``inv_qty_total``/``per_row``/``warnings``; each
    ``per_row`` carries ``count_before``/``count_after``/``delta`` (all 2-tuples)
    and any ``warning``/``error``.
    """
    from . import decks as decks_mod, mtgjson as mtgjson_mod

    summary: dict = {
        "rows_total": len(parsed.rows),
        "rows_acted": 0,
        "built": 0,            # decks built this ingest
        "deconstructed": 0,    # torn-down copies recorded this ingest
        "inv_qty_total": 0,
        "per_row": [],
        "warnings": list(parsed.warnings),
    }

    for row in parsed.rows:
        entered = (row.keep_qty, row.deconstructed_qty)  # (c, d)
        before = decks_mod.precon_unit_counts_for(row.file_name)  # (c, d)

        # Compute target absolute counts + the delta to apply, per state.
        if mode == "modify":
            target = entered
        else:  # add: entered values stack on top of what's already owned
            target = tuple(b + e for b, e in zip(before, entered))
        delta = tuple(t - b for t, b in zip(target, before))

        if all(x == 0 for x in delta):
            continue  # untouched row — leave it alone (no history rewrite)
        summary["rows_acted"] += 1

        per_row: dict = {
            "file_name": row.file_name,
            "label": row.theme or row.file_name,
            "count_before": before,
            "count_after": target,
            "delta": delta,
            "built": 0,
            "torn_down": 0,
            "slugs": [],
            "missing_sids": [],
            "warning": None,
            "error": None,
        }

        # Resolve deck name for slug derivation + label.
        deck_name = row.theme
        if not deck_name:
            try:
                deck_name = mtgjson_mod.deck(row.file_name).get("name") or row.file_name
            except mtgjson_mod.MtgJsonError as e:
                per_row["error"] = f"could not fetch deck JSON: {e}"
                summary["per_row"].append(per_row)
                continue
            per_row["label"] = deck_name
        base_slug = decks_mod._slug(deck_name)

        try:
            delta_c, delta_d = delta
            if delta_c > 0:
                _build_precon_copies(base_slug=base_slug, file_name=row.file_name,
                                     n=delta_c, state="built", deck_format=None,
                                     summary=summary, per_row=per_row)
            if delta_d > 0:
                _build_precon_copies(base_slug=base_slug, file_name=row.file_name,
                                     n=delta_d, state="deconstructed", deck_format=None,
                                     summary=summary, per_row=per_row)

            if any(x < 0 for x in delta):
                per_row["warning"] = (
                    f"lowered counts (Δbuilt={delta_c}, Δdeconstructed={delta_d}) "
                    f"were NOT applied — removing a precon copy is an explicit "
                    f"deck action: run `mm deck delete <slug>` (see `mm deck ls`). "
                    f"The count updates automatically once you do."
                )
        except (mtgjson_mod.MtgJsonError, ValueError) as e:
            per_row["error"] = str(e)

        summary["per_row"].append(per_row)

    return summary


def ingest_deck_checklist_from_path(path: Path, *, kind: str) -> dict:
    """Apply a filled-in deck checklist (precon or Jumpstart) to the local DB.

    The general (precon-level) entry point: parse the file, read its ``_meta.mode``,
    and route to the right engine. ``kind`` is one of ``"precon"`` or
    ``"jumpstart"``.

    Two engines, chosen by mode:
      - **add** (jumpstart always; precon add) → :func:`_apply_acquired_checklist`
        — a single ``acquired_qty`` per row, split deterministically into
        built/deconstructed.
      - **modify** (precon only) → :func:`_apply_precon_checklist` — explicit
        per-state absolute targets, applied as a signed delta.

    A ``set_code`` is only meaningful for Jumpstart (it seeds the ``pack:*``
    slug). The precon catalog is global — every row can be from a different set,
    so no single ``set_code`` applies; the precon slug is derived per-row from
    the deck name instead, and each ``import_precon`` call self-syncs the sets
    its own cards reference. Returns the unified summary described on
    ``_apply_acquired_checklist``.
    """
    from . import parsers
    from pathlib import Path as _Path

    path = _Path(path)
    suffix = path.suffix.lower()
    if suffix == ".xlsx":
        parsed = parsers.parse_jumpstart_list_xlsx(path)
    elif suffix == ".md":
        parsed = parsers.parse_jumpstart_list_md(path)
    else:
        raise ValueError(f"unsupported deck-checklist extension: {suffix!r}")

    meta = parsed.meta or {}
    file_mode = (meta.get("mode") or "add").lower()

    # Precon modify: a signed transaction over the explicit per-state columns.
    # Everything else (precon add, jumpstart) is the single-acquired_qty engine.
    if kind == "precon" and file_mode == "modify":
        return _apply_precon_checklist(parsed, mode="modify")

    set_code = (meta.get("set_codes") or meta.get("anchor_code") or "").lower()
    if not set_code:
        # Fall back to inferring from a fileName like ``Toph_TLE``.
        for r in parsed.rows:
            if "_" in r.file_name:
                set_code = r.file_name.rsplit("_", 1)[1].lower()
                break
    # Only Jumpstart needs a set_code (for its slug).
    if not set_code and kind == "jumpstart":
        raise ValueError("could not determine set_code from checklist _meta or rows")

    slug_fn, deck_format = _deck_checklist_kind_config(kind, set_code)
    return _apply_acquired_checklist(
        parsed, slug_fn=slug_fn, deck_format=deck_format
    )


def ingest_jumpstart_from_path(path: Path) -> dict:
    """Apply a filled-in Jumpstart checklist to the local DB.

    Thin specialization of ``ingest_deck_checklist_from_path`` (Jumpstart is a
    species of precon): ``pack:*`` slugs and ``format='jumpstart'``. Behavior
    is unchanged from before the shared-engine refactor.
    """
    return ingest_deck_checklist_from_path(path, kind="jumpstart")
