"""Small shared helpers with no domain dependencies.

Consolidates formatters/sort-keys that had drifted into 3+ ad-hoc copies across
cli.py, selectors.py, and scripts/. Kept dependency-free so both the package and
the standalone scripts can import it.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path
from typing import Any, Iterable

_CN_RE = re.compile(r"^(\d+)(.*)$")

# Ephemeral generated artifacts (reports / buy-lists / checklists) live under a
# single tree, segmented output/<type>/<category>/. This is the ONE home for that
# path — replaces the per-script ``QUERIES_DIR`` constants that had drifted into
# 8 independent definitions. Anchored to the REPO ROOT (this file is at
# src/magic_manager/util.py, so parents[2] is the repo root), NOT CWD — so
# artifacts always land in the same place regardless of the caller's working
# directory, and the writers agree with cleanup_queries' prune root (which
# imports this same constant).
OUTPUT_ROOT = Path(__file__).resolve().parents[2] / "output"


# Seconds a client waits on an external-API wrapper (.claude/skills/*/*.sh).
# The wrapper paces itself, may wait up to 30 s for its lock and retries
# transient 5xx, so 120 s covers a normal read; bulk files get far longer.
WRAPPER_TIMEOUT = 120
WRAPPER_BULK_TIMEOUT = 1800
# Seconds a deck fetch (scripts/import_deck.py) may run: it may page, wait on a rate limit or, locally only, drive a headed browser for Moxfield.
DECK_FETCH_TIMEOUT = 300


def run_wrapper(argv: list[str], *, error: type[Exception], service: str,
                timeout: int = WRAPPER_TIMEOUT, **kwargs) -> subprocess.CompletedProcess:
    """``subprocess.run`` for a wrapper script with the shared timeout rule.

    A timeout raises ``error`` (the client's own exception class) with a plain
    message — never a hang, never swallowed. ``subprocess.run`` kills the child
    on timeout (its EXIT trap may not run)."""
    kwargs.setdefault("text", True)
    kwargs.setdefault("capture_output", True)
    kwargs.setdefault("check", False)
    try:
        return subprocess.run(argv, timeout=timeout, **kwargs)
    except subprocess.TimeoutExpired as e:
        raise error(f"{service} didn't answer in time ({timeout} s)") from e


def chunks(seq, n: int = 900):
    """Consecutive slices of ``seq`` of at most ``n`` items — the shared SQLite
    ``IN (...)`` batching (SQLite caps bound parameters)."""
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def output_dir(type_: str, category: str) -> Path:
    """Return (and create) ``output/<type>/<category>/`` for a generated artifact.

    ``type_`` is the producing command/skill (``sealed-value``, ``missing-set``,
    ``cart-check``, …); ``category`` is the artifact's purpose (``reports``,
    ``buy-lists``, ``checklists``). Made on demand so callers just build a
    filename inside the returned dir. Single source of truth for artifact
    locations — see ``scripts/cleanup_queries.py`` which prunes the whole tree.
    """
    d = OUTPUT_ROOT / type_ / category
    d.mkdir(parents=True, exist_ok=True)
    return d


def sha256_file(path: str | Path) -> str:
    """Hex SHA-256 of a file's bytes, read in 64KB chunks (memory-safe for large
    collection exports). The ONE home for the file-fingerprint used by the ingest
    dedup gate (``ingest.find_events_by_sha`` via ``source_sha256``) — both
    ``cli`` and ``scripts/collection_sync`` call this so a file hashed on one path
    is recognized as a duplicate on the other (two copies could silently drift)."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


# MTG's canonical color order. Multicolor collapses to 'M', colorless to 'C'.
WUBRG_ORDER = "WUBRG"

# Scryfall `layout` values that mean "this is a token, not a real card." Single
# source of truth for the is_token classification, shared by the DB upsert
# projection (db.py) and the live-Scryfall card-dict path (selectors.py) so the
# stored `cards.is_token` and any live-materialized value can't disagree.
TOKEN_LAYOUTS = frozenset({"token", "double_faced_token", "emblem"})


def is_token_layout(layout: str | None) -> bool:
    """True when a Scryfall ``layout`` denotes a token/emblem (not a real card)."""
    return layout in TOKEN_LAYOUTS


def owned_finishes(finishes: list[str]) -> list[str]:
    """Scryfall ``finishes`` → the finishes we record, where etched counts as foil;
    ``["nonfoil"]`` when none is listed."""
    ours = ("foil" if f == "etched" else f for f in finishes)
    return list(dict.fromkeys(f for f in ours if f in ("nonfoil", "foil"))) or ["nonfoil"]


def decode_json_list(v: Any) -> list[str]:
    """Coerce a card-row value to a list of strings.

    Card rows may carry these fields as Python lists (when fed straight from
    Scryfall) or as JSON-encoded TEXT (when read from our SQLite ``cards``
    table). Handle both transparently.
    """
    if v is None:
        return []
    if isinstance(v, str):
        s = v.strip()
        if not s:
            return []
        if s.startswith("["):
            try:
                parsed = json.loads(s)
                return [str(x) for x in parsed] if isinstance(parsed, list) else [s]
            except json.JSONDecodeError:
                return [s]
        return [s]
    if isinstance(v, Iterable):
        return [str(x) for x in v]
    return [str(v)]


def format_color_identity(identity, *, collapse_multicolor: bool) -> str:
    """Render a color identity as a WUBRG-ordered code.

    ``identity`` is a list of color letters (``["W","G"]``) or the raw JSON
    string the DB stores (``'["W","G"]'``) — both accepted so callers can pass
    ``cards.color_identity`` straight through. Letters are filtered to
    ``{W,U,B,R,G}``, deduped, and ordered W→U→B→R→G.

    - Empty / colorless → ``"C"``.
    - ``collapse_multicolor=True`` (single-card convention): any 2+ colors
      render as ``"M"`` (the WUBRGM convention); one color renders as itself.
    - ``collapse_multicolor=False`` (deck/pack convention): the actual letters,
      e.g. white+green → ``"WG"``, five-color → ``"WUBRG"``.
    """
    if isinstance(identity, str):
        try:
            identity = json.loads(identity)
        except (ValueError, TypeError):
            identity = []
    letters = {c for c in (identity or []) if c in WUBRG_ORDER}
    if not letters:
        return "C"
    if collapse_multicolor and len(letters) >= 2:
        return "M"
    return "".join(c for c in WUBRG_ORDER if c in letters)


def cn_sort_key(cn: str | None) -> tuple[int, str]:
    """Sort key for collector numbers: numeric part first, then suffix.

    Orders ``1858 < 1858a < 1859`` and ``9 < 10`` (numeric, not lexicographic).
    Non-numeric or empty CNs sort first as ``(0, <cn>)``. Tolerates ``None``.

    Canonical implementation — previously duplicated as ``selectors._cn_sort_key``,
    a local ``_cn_key`` in ``cli.query_missing_set_cmd``, and
    ``scripts/foil_price_diff._cn_sort_key`` (all three verified to produce
    identical orderings before consolidation).
    """
    m = _CN_RE.match(cn or "")
    if not m:
        return (0, cn or "")
    return (int(m.group(1)), m.group(2))


def front_face(name: str | None) -> str:
    """Front face of a double-faced card name ('Front // Back' -> 'Front');
    pass-through for single-faced. Tolerates None."""
    return (name or "").split(" // ")[0].strip()


def pick_art(cards: Iterable[tuple[bool, float, str | None]]) -> str | None:
    """A deck's representative art from ``(is_commander, unit_price, image_uri)``
    per card: the commander's, else the priciest card's. ``None`` when no card
    has an image. The one rule behind deck-recipe and Add-cards thumbnails."""
    best: tuple[bool, float, str] | None = None
    for is_commander, unit, uri in cards:
        if uri and (best is None or (is_commander, unit) > best[:2]):
            best = (is_commander, unit, uri)
    return best[2] if best else None


def fmt_usd(v: float | None) -> str:
    """Render a USD amount as ``$X.XX``, or ``—`` when ``None``."""
    return f"${v:.2f}" if v is not None else "—"


def add_price_refresh_arg(parser) -> None:
    """Add the standard local-first price `--refresh` opt-in flag (+ a hidden
    deprecated `--no-refresh` no-op alias) to an argparse parser. The single
    definition of the price-refresh CLI surface, shared by the value scripts
    (construct_value / sealed_value / review_earmarks / edhrec_report). Callers
    read `args.refresh` (local-first default False). See CLAUDE.md § Price freshness."""
    import argparse
    parser.add_argument("--refresh", action="store_true",
                        help="Re-sync sets with stale (>7d) prices before pricing; "
                             "default is local-first (use local prices, warn on stale).")
    parser.add_argument("--no-refresh", action="store_true", help=argparse.SUPPRESS)


def delta_of(value: float | None, listing: float | None) -> float | None:
    """The signed delta a cell shows: ``listing − value`` (None if either side is
    None). NEGATIVE ⇒ the listing is BELOW this measure (a discount vs it);
    POSITIVE ⇒ the listing is ABOVE it (paying a premium vs it). Exposed so
    renderers can sort by the same number the cells display."""
    if value is None or listing is None:
        return None
    return round(listing - value, 2)


def fmt_delta_cell(value: float | None, listing: float | None, *, partial: bool = False) -> str:
    """Render a price cell with an in-parens delta of the LISTING vs this value.

    Used by the sealed-value renderers so every price column reads the same: the
    value, then where the listing sits relative to it. Sign convention is
    ``listing − value`` — NEGATIVE ⇒ the listing is BELOW this measure (a discount
    vs it, e.g. sealed mkt $75 with a $60 listing → ``$75.00 (-$15.00)``);
    POSITIVE ⇒ the listing is ABOVE it (a premium vs it).

    - ``value`` is ``None`` → ``"—"`` (nothing to show).
    - ``listing`` is ``None`` → bare ``fmt_usd(value)`` (no reference to delta against).
    - else → ``"$X.XX (+$Y.YY)"`` / ``"$X.XX (-$Y.YY)"`` with ``Y = listing − value``
      (``(+$0.00)`` when exactly equal).

    ``partial`` marks the value a lower bound (``"$X.XX+"``: some of it is unpriced).

    Pure arithmetic on numbers already shown elsewhere — introduces no new data.
    """
    if value is None:
        return "—"
    shown = fmt_usd(value) + ("+" if partial else "")
    if listing is None:
        return shown
    d = delta_of(value, listing)
    sign = "+" if d >= 0 else "-"
    return f"{shown} ({sign}${abs(d):.2f})"


def fmt_mana_cost(raw: str | None) -> str:
    """Render a Scryfall mana_cost string (``'{2}{U}{U}'``) as a compact symbol
    string (``'2UU'``).

    Single-character symbols are concatenated bare; multi-character symbols
    (hybrid/Phyrexian like ``'{W/U}'`` or ``'{U/P}'``) are wrapped in parens
    with ``/`` shown as ``|`` — so ``'{2}{W/U}{U}'`` → ``'2(W|U)U'``. ``None``
    or empty (lands and other costless cards) → ``''``.
    """
    if not raw:
        return ""
    out: list[str] = []
    for sym in re.findall(r"\{([^}]+)\}", raw):
        if len(sym) == 1:
            out.append(sym)
        else:
            out.append("(" + sym.replace("/", "|") + ")")
    return "".join(out)


# Default point size for all generated XLSX artifacts. openpyxl's built-in
# default (Calibri 11) renders too small; every worksheet writer calls
# apply_base_font_size() before save so cells inherit this.
XLSX_FONT_SIZE = 16


def apply_base_font_size(ws, size: int = XLSX_FONT_SIZE) -> None:
    """Bump every populated cell's font to ``size`` points, preserving all other
    font attributes (bold/italic/color/underline/strike/vertAlign).

    openpyxl won't let us change the effective default font on save (the Normal
    style mutation is ignored), so we set the size explicitly per cell. Idempotent
    and style-preserving — safe to call once on each worksheet just before
    ``wb.save(...)``. The ``openpyxl`` import is local so ``util`` stays
    dependency-free for the standalone scripts that only need the sort/format
    helpers.
    """
    from openpyxl.styles import Font
    for row in ws.iter_rows():
        for cell in row:
            if cell.value is None:
                continue
            f = cell.font
            cell.font = Font(
                name=f.name, size=size, bold=f.bold, italic=f.italic,
                color=f.color, underline=f.underline, strike=f.strike,
                vertAlign=f.vertAlign,
            )
