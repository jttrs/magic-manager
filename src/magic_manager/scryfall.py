"""Thin Python wrapper over the project's scryfall.sh script.

Every Scryfall HTTP request in this codebase MUST go through scryfall.sh — it
enforces the 500ms /cards/* rate limit, caches responses for 24h, and backs off
35s after an HTTP 429. A PreToolUse hook blocks any direct ``curl
api.scryfall.com``. Don't reimplement HTTP here; just shell out.
"""

from __future__ import annotations

import gzip
import json
import os
import time
from pathlib import Path
from typing import Callable, Iterable, Iterator
from urllib.parse import urlparse

from . import util

WRAPPER = (
    Path(__file__).resolve().parents[2]
    / ".claude" / "skills" / "scryfall-search" / "scryfall.sh"
)


class ScryfallError(RuntimeError):
    """Raised when the wrapper exits non-zero or the API returns an error object."""


def _run(args: list[str], stdin: str | None = None, *, live: bool = False) -> dict:
    """``live`` bypasses the wrapper's 24h cache for this call (a price re-read must
    not replay a cached body under a fresh stamp)."""
    if not WRAPPER.exists():
        raise ScryfallError(f"wrapper missing: {WRAPPER}")
    env = {**os.environ, "SCRYFALL_CACHE_TTL": "0"} if live else None
    res = util.run_wrapper([str(WRAPPER), *args], error=ScryfallError, service="Scryfall", input=stdin, env=env)
    if res.returncode != 0:
        raise ScryfallError(
            f"scryfall.sh {' '.join(args)} exited {res.returncode}: "
            f"{res.stderr.strip() or res.stdout.strip()}"
        )
    try:
        body = json.loads(res.stdout)
    except json.JSONDecodeError as e:
        raise ScryfallError(f"non-JSON response from scryfall.sh: {e}") from e
    if isinstance(body, dict) and body.get("object") == "error":
        raise ScryfallError(f"Scryfall error: {body.get('details') or body}")
    return body



def bulk_file(bulk_type: str, *, refresh: bool = False) -> Path:
    """Local path of a Scryfall bulk-data file (e.g. ``oracle_tags``).

    Delegates to ``scryfall.sh bulk`` — it resolves the type via the cached
    ``/bulk-data`` listing (24h TTL), downloads the daily file from
    ``data.scryfall.io`` once, and prints the cached path. ``refresh`` bypasses
    the listing cache (a new daily file is fetched only if Scryfall published one).
    """
    if not WRAPPER.exists():
        raise ScryfallError(f"wrapper missing: {WRAPPER}")
    args = [str(WRAPPER), "bulk", bulk_type] + (["--refresh"] if refresh else [])
    res = util.run_wrapper(args, error=ScryfallError, service="Scryfall",
                           timeout=util.WRAPPER_BULK_TIMEOUT)
    if res.returncode != 0:
        raise ScryfallError(
            f"scryfall.sh bulk {bulk_type} exited {res.returncode}: "
            f"{res.stderr.strip() or res.stdout.strip()}"
        )
    path = Path(res.stdout.strip().splitlines()[-1]) if res.stdout.strip() else None
    if path is None or not path.exists():
        raise ScryfallError(f"scryfall.sh bulk {bulk_type} returned no file")
    return path

def iter_bulk(path: Path) -> Iterator[dict]:
    """Stream the rows of a Scryfall bulk file — gzip'd or plain JSONL (the
    current format, one object per line) or a JSON array (the legacy
    ``download_uri`` shape, read whole). The ONE bulk reader:
    ``scryfall_tags.load_bulk`` and ``card_functions.corpus`` use it."""
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as f:
        first = f.read(1)
        while first and first.isspace():
            first = f.read(1)
        if first == "[":
            yield from json.loads(first + f.read())
            return
        head = first + f.readline()
        for line in (head, *f):
            line = line.strip().rstrip(",")
            if line and line not in "[]":
                yield json.loads(line)


def backfill_from_bulk(sql: str, row_fn: Callable[[dict], tuple | None], *, refresh: bool = False,
                       progress: Callable[[str], None] | None = None, batch: int = 2000,
                       path: Path | None = None) -> int:
    """Stream the ``default_cards`` bulk file and ``executemany`` ``sql`` with
    ``row_fn(card)`` (None skips the card) in batches. Returns rows changed. The
    ONE bulk-backfill loop (illustration ids, TCGplayer ids); pass ``path`` when
    the caller already resolved the file."""
    from . import db  # local import: the client module stays importable without the DB layer

    say = progress or (lambda _m: None)
    if path is None:
        say("Resolving Scryfall default_cards bulk file…")
        path = bulk_file("default_cards", refresh=refresh)
    updated = seen = 0
    rows: list[tuple] = []
    with db.connect() as conn:
        def flush() -> None:
            nonlocal updated
            before = conn.total_changes
            conn.executemany(sql, rows)
            updated += conn.total_changes - before
            rows.clear()

        say(f"Streaming {path.name}…")
        for card in iter_bulk(path):
            seen += 1
            row = row_fn(card)
            if row is not None:
                rows.append(row)
            if len(rows) >= batch:
                flush()
        flush()
        conn.commit()
    say(f"Scanned {seen} cards; filled {updated} rows.")
    return updated


# ---------- search (paginated) ----------

def search(query: str, **params: str) -> Iterator[dict]:
    """Yield every card row matching ``query``, transparently paginating.

    ``params`` are extra query-string keys the wrapper accepts (``order``,
    ``unique``, ``dir``, ``page``).
    """
    args = ["search", query]
    for k, v in params.items():
        args.append(f"{k}={v}")
    page = _run(args)
    yield from page.get("data", [])
    while page.get("has_more") and page.get("next_page"):
        page = _follow(page["next_page"])
        yield from page.get("data", [])


def search_total(query: str, **params: str) -> int:
    """How many cards match ``query`` (first page's ``total_cards``; 0 when none)."""
    args = ["search", query, *(f"{k}={v}" for k, v in params.items())]
    try:
        return int(_run(args).get("total_cards") or 0)
    except ScryfallError as e:
        if "HTTP 404" in str(e):
            return 0
        raise


def _follow(next_page_url: str) -> dict:
    parsed = urlparse(next_page_url)
    if parsed.netloc != "api.scryfall.com":
        raise ScryfallError(f"unexpected next_page host: {parsed.netloc}")
    return _run(["raw", parsed.path, parsed.query])


# ---------- single-resource lookups ----------

def named(exact_name: str) -> dict:
    return _run(["named", exact_name])


def random_card(query: str = "") -> dict | None:
    """GET /cards/random?q= — one random printing matching ``query`` (never
    cached by the wrapper). ``None`` when nothing matches (Scryfall's 404)."""
    try:
        return _run(["random", query])
    except ScryfallError as e:
        if "HTTP 404" in str(e) or "0 cards matched" in str(e):
            return None
        raise


def by_tcgplayer_id(product_id: int) -> dict | None:
    """GET /cards/tcgplayer/<id> — the printing behind a TCGplayer product id (used
    to identify lines of a TCGplayer order). ``None`` when Scryfall has no card for
    it (sealed products, other games)."""
    try:
        return _run(["raw", f"/cards/tcgplayer/{int(product_id)}", ""])
    except ScryfallError as e:
        if "404" in str(e) or "not_found" in str(e):
            return None
        raise


def get_set(set_code: str) -> dict:
    """GET /sets/<code>."""
    return _run(["raw", f"/sets/{set_code.lower()}", ""])


_ALL_SETS_TTL_S = 300.0
_all_sets_memo: tuple[float, list[dict]] | None = None


def all_sets() -> list[dict]:
    """GET /sets — full list of every Magic set Scryfall knows about.

    The wrapper already caches the response on disk for 24h, but every call
    still spawns it and re-parses ~1000 sets; `sets.resolve` runs once per set
    code, so family listing paid that ~90×. Memoized in-process for a few
    minutes (callers must not mutate the returned list)."""
    global _all_sets_memo
    now = time.monotonic()
    if _all_sets_memo is not None and now - _all_sets_memo[0] < _ALL_SETS_TTL_S:
        return _all_sets_memo[1]
    body = _run(["raw", "/sets", ""])
    data = body.get("data", [])
    _all_sets_memo = (now, data)
    return data


def deck_export(deck_id: str) -> dict:
    """GET /decks/<id>/export/json — a public, anonymous deck export.

    Returns the ``object:"deck"`` payload: ``name``/``format`` plus ``entries``
    keyed by section (commanders/nonlands/lands/maybeboard/outside), each a
    ``deck_entry`` carrying ``count``, ``finish``, and a nested ``card_digest``
    (id/set/collector_number/name) for full printing fidelity. This ``export/*``
    sub-route is public even though the bare ``/decks/<id>`` route is auth-gated;
    it is undocumented, so ``decksource.parse_scryfall`` localizes the shape.
    """
    return _run(["raw", f"/decks/{deck_id}/export/json", ""])


# ---------- bulk identifier lookup ----------

def collection(identifiers: Iterable[dict], *, live: bool = False) -> tuple[list[dict], list[dict]]:
    """POST /cards/collection in batches of 75. Returns (found, not_found).

    Each ``identifier`` is one of ``{"name": ...}``, ``{"name": ..., "set": ...}``,
    ``{"set": ..., "collector_number": ...}``, or ``{"id": ...}``.

    **Error-tolerant.** Scryfall returns a clean ``not_found`` list for identifiers
    it can't match, but HTTP 400s the WHOLE request when one is MALFORMED (e.g. a
    non-existent set code — ``prm-wpn`` and other pseudo-sets). A single bad
    identifier must not sink the batch, so a page that raises :class:`ScryfallError`
    is BISECTED to isolate the offender: it splits and recurses until a singleton
    still errors, and that lone identifier is folded into ``not_found`` (semantics:
    Scryfall couldn't resolve it). Every caller of this shared seam — deck import,
    collection sync, EV, price checks — gets this tolerance for free.
    """
    ids = list(identifiers)
    found: list[dict] = []
    not_found: list[dict] = []
    for i in range(0, len(ids), 75):
        f, nf = _collection_page(ids[i : i + 75], live=live)
        found.extend(f)
        not_found.extend(nf)
    return found, not_found


def _collection_page(ids: list[dict], live: bool = False) -> tuple[list[dict], list[dict]]:
    """One ≤75 /cards/collection call, bisecting on a hard error to quarantine a
    malformed identifier. Returns ``(found, not_found)`` for this page."""
    if not ids:
        return [], []
    try:
        page = _run(["collection"], stdin=json.dumps({"identifiers": ids}), live=live)
        return page.get("data", []), page.get("not_found", [])
    except ScryfallError:
        if len(ids) == 1:
            return [], [ids[0]]  # this lone identifier is the malformed one
        mid = len(ids) // 2
        lf, lnf = _collection_page(ids[:mid], live)
        rf, rnf = _collection_page(ids[mid:], live)
        return lf + rf, lnf + rnf


def resolve_identifiers(
    id_idents: list[dict],
    setcn_idents: list[dict],
    name_idents: list[dict] | tuple = (),
) -> tuple[dict, dict, dict, list[str]]:
    """Batch-resolve pre-built identifier tiers and index the matches.

    The shared resolution core behind ``decksource._resolve_cards`` and
    ``collection_sync.resolve_rows`` (both built this inline before): runs each
    non-empty tier through the 400-tolerant :func:`collection`, folds every
    ``not_found`` into warnings, and builds the three lookup indexes callers match
    against — ``by_sid`` (``id`` → card), ``by_setcn`` (``(set.lower(), cn)`` →
    card), and ``by_name`` (lowercased oracle name AND the front face of a split/
    DFC ``"A // B" → "A"`` → card). TIER-BUILDING stays with the caller (it
    legitimately differs: decksource submits a name tier, collection_sync does
    not, and each decides whether an id-bearing row also contributes a (set,cn)
    fallback), so this helper owns only the duplicated batch+index step.

    ``/cards/collection`` knows a card only by its oracle name or front face, so a
    name is sent as its front face, and one it doesn't know is searched exactly:
    that finds a printing by its flavor name (``Pelican Town`` = Homeward Path).
    """
    warnings: list[str] = []
    found: list[dict] = []
    flavored: dict[str, dict] = {}
    fronts = [{**i, "name": i["name"].split(" // ")[0]} for i in name_idents]
    for idents in (id_idents, setcn_idents, fronts):
        if not idents:
            continue
        got, not_found = collection(idents)
        found.extend(got)
        for nf in not_found:
            card = by_flavor_name(nf["name"]) if idents is fronts and nf.get("name") else None
            if card is not None:
                flavored[nf["name"].lower()] = card
                continue
            warnings.append(f"scryfall could not resolve identifier {nf!r}")

    by_sid = {c["id"]: c for c in found if c.get("id")}
    by_setcn = {
        ((c.get("set") or "").lower(), str(c.get("collector_number") or "")): c
        for c in found
    }
    by_name: dict[str, dict] = {}
    # Tokens last: a token shares its name with the card it copies, and a bare name means the card.
    for c in sorted(found, key=lambda c: util.is_token_layout(c.get("layout"))):
        nm = (c.get("name") or "").lower()
        if nm:
            by_name.setdefault(nm, c)
            by_name.setdefault(nm.split(" // ")[0], c)
    for nm, c in flavored.items():
        by_name.setdefault(nm, c)
    return by_sid, by_setcn, by_name, warnings


def by_flavor_name(name: str) -> dict | None:
    """The printing whose flavor name is exactly ``name``, or None."""
    try:
        hits = list(search('!"' + name.replace('"', "") + '" unique:prints'))
    except ScryfallError:
        return None
    return next((c for c in hits if (c.get("flavor_name") or "").lower() == name.lower()), None)
