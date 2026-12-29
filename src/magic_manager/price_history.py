"""Card price history: a per-printing, per-finish price series over time.

**Sources.** ``tcgplayer`` rows come from the tcgcsv.com daily archive
(``prices-<day>.ppmd.7z``, available from :data:`FIRST_ARCHIVE_DAY`): each
archive holds every TCGplayer price for that day; Magic is category 1 and each
row is keyed by TCGplayer ``productId`` + ``subTypeName`` (Normal | Foil). The
join to a printing is ``cards.tcgplayer_id`` / ``tcgplayer_etched_id`` (V38,
:func:`sets.backfill_tcgplayer_ids`). ``scryfall`` rows are the prices every
``sets.sync`` already fetches, recorded going forward by
:func:`record_sync_prices`.

**Universe.** Every printing, owned or not (owner decision, 2026-12-28), so any
card can be looked up: ``all_printings`` (V42, :mod:`all_printings`) lists
all of Scryfall's, whether or not the card is in the local ``cards`` table. A day
loaded for everything carries ``universe_hash`` = :data:`ALL_PRINTINGS`; a day
from when only owned families were kept carries another value, so ``backfill``
loads it again from the kept files.

**Density** (``config/price_history.toml``): every day from ``daily_from`` on —
the first archive there is. (A later date would ask only for Mondays before it.)
Nothing ever deletes a stored price.

**Storage.** Compact: ``price_series`` maps ``(printing, finish, source)`` to a
small integer id and ``card_price_history`` holds ``(series_id, day, cents)``
(``day`` = days since 1970-01-01, ``cents`` = round(price * 100)). The encoding
lives in :func:`day_num` / :func:`day_iso` / :func:`to_cents` /
:func:`series_ids`; readers and writers go through them and public values stay
in dollars and ISO dates.

**Files.** Archives are cached under :func:`archive_dir` (``MM_PRICE_ARCHIVE``
or ``<db dir>/price-archive/tcgcsv``) so a reload never re-downloads. Keep them
forever, like the stored prices: they are the only copy we control (the site
could close), and the prices can be reloaded from them.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable, Iterator

from . import all_printings, config as config_mod, db, scryfall, sets, tcgcsv, util

EPOCH_ORDINAL = date(1970, 1, 1).toordinal()
FIRST_ARCHIVE_DAY = "2024-02-08"
DAILY_FROM = FIRST_ARCHIVE_DAY
SOURCE_ARCHIVE = "tcgplayer"
SOURCE_SYNC = "scryfall"
# A day this recent that has no archive yet may simply not be published: its
# 'missing' record is retried instead of trusted.
_RECENT_RETRY_DAYS = 2
_MAX_FAILED_STREAK = 3
ALL_PRINTINGS = "all"
# Days written together by a long load. A day touches nearly every series, so
# writing them one at a time would rewrite most of the table once per day.
_DAYS_PER_WRITE = 20


def daily_from() -> date:
    """The first day every day is wanted from (``config/price_history.toml``
    ``[archive] daily_from``), else the baked-in default."""
    value = (config_mod.load_toml("price_history.toml").get("archive") or {}).get("daily_from", DAILY_FROM)
    try:
        return date.fromisoformat(str(value))
    except ValueError:  # bad config shouldn't break the run
        print(f"  warn: bad daily_from {value!r} in price_history.toml; using {DAILY_FROM}", file=sys.stderr)
        return date.fromisoformat(DAILY_FROM)


def archive_dir() -> Path:
    env = os.environ.get("MM_PRICE_ARCHIVE")
    return Path(env) if env else db.db_dir() / "price-archive" / "tcgcsv"


# ---------- encoding seam ----------

def day_num(d: date | str) -> int:
    """Days since 1970-01-01 for a date or ISO ``YYYY-MM-DD`` string."""
    if isinstance(d, str):
        d = date.fromisoformat(d)
    return d.toordinal() - EPOCH_ORDINAL


def day_iso(n: int) -> str:
    return date.fromordinal(n + EPOCH_ORDINAL).isoformat()


def to_cents(p: float) -> int:
    return int(round(p * 100))


def series_ids(conn, keys: Iterable[tuple[str, str, str]], *, create: bool) -> dict[tuple[str, str, str], int]:
    """``{(scryfall_id, finish, source): series_id}`` for the given keys. With
    ``create`` the missing series are inserted first; otherwise they are simply
    absent from the result."""
    wanted = list(dict.fromkeys(keys))
    if create:
        for chunk in util.chunks(wanted, 500):
            conn.executemany("INSERT OR IGNORE INTO price_series (scryfall_id, finish, source) VALUES (?, ?, ?)",
                             chunk)
    out: dict[tuple[str, str, str], int] = {}
    # Look up per (finish, source) so the ids can be batched with a single IN list.
    by_kind: dict[tuple[str, str], list[str]] = {}
    for sid, fin, src in wanted:
        by_kind.setdefault((fin, src), []).append(sid)
    for (fin, src), sids in by_kind.items():
        for chunk in util.chunks(sids, 500):
            marks = ",".join("?" * len(chunk))
            for series_id, sid in conn.execute(
                    f"SELECT series_id, scryfall_id FROM price_series WHERE finish = ? AND source = ? "
                    f"AND scryfall_id IN ({marks})", (fin, src, *chunk)):
                out[(sid, fin, src)] = series_id
    return out


def write_prices(conn, rows: Iterable[tuple[str, str, str, str, float]]) -> int:
    """Upsert ``(scryfall_id, finish, source, day_iso, price)`` rows. Returns rows written."""
    rows = list(rows)
    ids = series_ids(conn, ((sid, fin, src) for sid, fin, src, _d, _p in rows), create=True)
    # in key order, so each page is written once
    conn.executemany(_UPSERT, sorted((ids[(sid, fin, src)], day_num(d), to_cents(p)) for sid, fin, src, d, p in rows))
    return len(rows)


def _archive_path(day: str) -> Path:
    return archive_dir() / f"prices-{day}.ppmd.7z"


def _today() -> date:
    return datetime.now(timezone.utc).date()


def wanted_days(start: date, end: date, *, daily: date) -> list[date]:
    """The days to load in ``[start, end]``: every day from ``daily`` on, only
    Mondays before it."""
    days = (start + timedelta(days=i) for i in range((end - start).days + 1))
    return [d for d in days if d >= daily or d.weekday() == 0]


# ---------- universe ----------

def universe(*, families: Iterable[str] | None = None,
             conn=None) -> dict[tuple[int, str], list[tuple[str, str]]]:
    """``{(tcgplayer productId, subTypeName): [(scryfall_id, finish), …]}`` for
    every known printing (``all_printings`` plus the local ``cards``), or only
    those of the given family roots, using ALL of each family's set codes (not
    narrowed by "what counts" prefs). Several printings can share a productId; all
    are kept."""
    codes = None if families is None else {
        c.lower() for root in families for c in sets.resolve(root.lower()).all_codes}
    uni: dict[tuple[int, str], list[tuple[str, str]]] = {}

    def add(pid, sub: str, sid: str, finish: str) -> None:
        targets = uni.setdefault((int(pid), sub), [])
        if (sid, finish) not in targets:
            targets.append((sid, finish))

    with db.transaction(conn) as c:
        # One source per printing: Scryfall moves an id now and then, and a local card
        # still on the old one would mix another product's price in.
        for table, more in (("all_printings", ""), ("cards", "AND scryfall_id NOT IN (SELECT scryfall_id FROM "
                            "all_printings WHERE tcgplayer_id IS NOT NULL OR tcgplayer_etched_id IS NOT NULL)")):
            for sid, code, tid, eid, fin in c.execute(
                    f"SELECT scryfall_id, lower(set_code), tcgplayer_id, tcgplayer_etched_id, finishes FROM {table} "
                    f"WHERE (tcgplayer_id IS NOT NULL OR tcgplayer_etched_id IS NOT NULL) {more}"):
                if codes is not None and code not in codes:
                    continue
                finishes = set(json.loads(fin or "[]"))
                if tid is not None:
                    if "nonfoil" in finishes:
                        add(tid, "Normal", sid, "nonfoil")
                    if "foil" in finishes:
                        add(tid, "Foil", sid, "foil")
                if eid is not None and "etched" in finishes:
                    add(eid, "Foil", sid, "etched")
                    add(eid, "Normal", sid, "etched")
    return uni


# ---------- archive ----------

def read_archive(path: Path) -> Iterator[dict]:
    """Yield every Magic (category 1) price row of one archive. Members are
    ``<day>/<categoryId>/<groupId>/prices`` JSON; only category 1 is extracted."""
    import py7zr

    with tempfile.TemporaryDirectory(prefix="mm-prices-") as tmp:
        with py7zr.SevenZipFile(path, "r") as z:
            members = [n for n in z.getnames()
                       if (parts := n.replace("\\", "/").split("/")) and len(parts) >= 4
                       and parts[1] == str(tcgcsv.MAGIC_CATEGORY_ID) and parts[-1] == "prices"]
            z.extract(path=tmp, targets=members)
        for name in members:
            f = Path(tmp) / name
            if not f.is_file():
                continue
            try:
                body = json.loads(f.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                continue
            yield from body.get("results") or []


# ---------- loading ----------

@dataclass
class DayResult:
    day: str
    status: str            # loaded | missing | failed
    rows: int = 0
    detail: str | None = None


@dataclass
class BackfillResult:
    days_loaded: int = 0
    days_skipped: int = 0
    days_missing: int = 0
    days_failed: int = 0
    rows: int = 0
    failures: list[tuple[str, str]] = field(default_factory=list)
    note: str | None = None
    rate_limited: bool = False

    def as_dict(self) -> dict:
        return asdict(self)


# An unchanged price isn't rewritten: loading a day again costs no disk writes.
_UPSERT = ("INSERT INTO card_price_history (series_id, day, cents) VALUES (?, ?, ?) "
           "ON CONFLICT(series_id, day) DO UPDATE SET cents = excluded.cents WHERE cents <> excluded.cents")


def _record_day(conn, day: str, status: str, rows: int, detail: str | None) -> None:
    conn.execute(
        "INSERT INTO price_history_days (source, day, status, rows, universe_hash, detail, loaded_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(source, day) DO UPDATE SET status = excluded.status, "
        "rows = excluded.rows, universe_hash = excluded.universe_hash, detail = excluded.detail, "
        "loaded_at = excluded.loaded_at",
        (SOURCE_ARCHIVE, day, status, rows, ALL_PRINTINGS, detail, db._utcnow_iso()))


Prices = dict[tuple[str, str], float]   # (scryfall_id, finish) -> dollars


def load_day(day: date, *, uni: dict, download: bool = True) -> DayResult:
    """Load one archive day into ``card_price_history`` and record it (one transaction)."""
    r, prices = _read_day(day, uni=uni, download=download)
    if r.status == "loaded":
        _write_days([(r.day, prices)])
    return r


def _read_day(day: date, *, uni: dict, download: bool = True, record: bool = True) -> tuple[DayResult, Prices]:
    """One archive day's prices for ``uni``, for :func:`_write_days`. Never raises on a
    missing or bad archive: that is a ``missing`` / ``failed`` result, recorded here
    unless ``record`` is False (a top-up for some families must not claim the day)."""
    ds = day.isoformat()
    path = _archive_path(ds)

    def settle(status: str, rows: int = 0, detail: str | None = None) -> tuple[DayResult, Prices]:
        if record:
            with db.transaction() as c:
                _record_day(c, ds, status, rows, detail)
        return DayResult(ds, status, rows, detail), {}

    if not path.exists():
        if not download:
            return DayResult(ds, "missing", 0, "not downloaded"), {}
        try:
            archive_dir().mkdir(parents=True, exist_ok=True)
            path = tcgcsv.archive_day(ds, archive_dir())
        except tcgcsv.NoArchive as e:
            return settle("missing", 0, str(e))
        except tcgcsv.RateLimited:
            raise  # not this day's fault: the caller stops the run, the day stays unrecorded
        except tcgcsv.TcgcsvError as e:
            return settle("failed", 0, str(e))
    try:
        prices: Prices = {}
        for row in read_archive(path):
            targets = uni.get((row.get("productId"), row.get("subTypeName")))
            if not targets:
                continue
            price = row.get("marketPrice")
            if price is None:
                price = row.get("midPrice")
            if price is None or price <= 0:
                continue
            for sid, finish in targets:
                prices[(sid, finish)] = float(price)
    except Exception as e:  # noqa: BLE001 — corrupt/unreadable archive: a failed day, not a crash
        # A bad file is set aside, never deleted, and the next run downloads it again.
        # A problem on this machine (disk full, no memory) says nothing about the file.
        if path.exists() and not isinstance(e, (OSError, ImportError, MemoryError)):
            path.replace(path.with_name(f"{path.name}.{datetime.now():%Y%m%d%H%M%S%f}.bad"))
        return settle("failed", 0, f"{type(e).__name__}: {e}")
    return DayResult(ds, "loaded", len(prices)), prices


def _write_days(batch: list[tuple[str, Prices]], *, record: bool = True) -> None:
    """Write some days' prices and their ``loaded`` records in one transaction."""
    if not batch:
        return
    with db.transaction() as c:
        write_prices(c, ((sid, fin, SOURCE_ARCHIVE, ds, p) for ds, prices in batch for (sid, fin), p in prices.items()))
        if record:
            for ds, prices in batch:
                _record_day(c, ds, "loaded", len(prices), None)


def _day_records(conn) -> dict[str, tuple[str, str | None, str | None]]:
    """``{day: (status, universe hash, checked at)}``. A day recorded as loaded
    whose prices are gone (the retired thinning rule left such records) reads as
    ``emptied``, so it is loaded again instead of being trusted."""
    def held(day: str) -> bool:   # stops at the first price: the whole table has far too many to scan
        return conn.execute(
            "SELECT 1 FROM price_series s JOIN card_price_history h ON h.series_id = s.series_id AND h.day = ? "
            "WHERE s.source = ? LIMIT 1", (day_num(day), SOURCE_ARCHIVE)).fetchone() is not None

    return {d: ("emptied" if st == "loaded" and rows and not held(d) else st, h, at)
            for d, st, h, at, rows in conn.execute(
                "SELECT day, status, universe_hash, loaded_at, rows FROM price_history_days WHERE source = ?",
                (SOURCE_ARCHIVE,))}


def _still_wanted(day: date, rec: tuple[str, str | None, str | None] | None) -> bool:
    """No prices for the day yet and worth asking again: never tried, failed,
    emptied, or 'missing' when its file has turned up since (copied from GitHub) or
    when checked so soon that it may just not have been published."""
    if rec is None or rec[0] in ("failed", "emptied"):
        return True
    status, _hash, checked_at = rec
    return status == "missing" and (
        _archive_path(day.isoformat()).exists()
        or (checked_at is not None and (date.fromisoformat(checked_at[:10]) - day).days <= _RECENT_RETRY_DAYS))


def backfill(*, start: str | None = None, end: str | None = None,
             families: Iterable[str] | None = None, force: bool = False,
             days: Iterable[date] | None = None,
             progress: Callable[[str], None] | None = None) -> BackfillResult:
    """Load the wanted archive days in ``[start, end]`` (default: the first
    archive day → today, UTC). A day already loaded for every printing is
    skipped, as is a recorded-missing one, unless ``force`` (a missing day this
    recent is retried — its archive may not be published yet). With
    ``families`` only those roots' printings are (re)loaded and day records are
    left untouched. ``days`` replaces the range with exactly those days."""
    say = progress or (lambda _m: None)
    today = _today()
    first = date.fromisoformat(start or FIRST_ARCHIVE_DAY)
    last = date.fromisoformat(end) if end else today
    topup = families is not None
    res = BackfillResult()
    try:
        all_printings.refresh(progress=progress)
    except scryfall.ScryfallError as e:
        # Loading without the list would leave new printings out of these days for good.
        res.note = (f"couldn't read Scryfall's list of cards, so no prices were loaded — run it again later; "
                    f"the price files wait ({e})")
        return res
    uni = universe(families=families)
    if not uni and not topup:
        res.note = "no printing has a TCGplayer id — is Scryfall's card list empty?"
        return res
    with db.transaction() as c:
        records = _day_records(c)
    days = sorted(days) if days is not None else wanted_days(first, last, daily=daily_from())
    batch: list[tuple[str, Prices]] = []
    try:
        for read in _read_days(days, res, records, uni=uni, force=force, topup=topup, say=say):
            batch.append(read)
            if len(batch) >= _DAYS_PER_WRITE:
                _write_days(batch, record=not topup)
                batch.clear()
    finally:   # stopped part-way (Ctrl-C included): keep what was read
        _write_days(batch, record=not topup)
    return res


def _read_days(days: list[date], res: BackfillResult, records: dict, *, uni: dict, force: bool, topup: bool,
               say: Callable[[str], None]) -> Iterator[tuple[str, Prices]]:
    """:func:`backfill`'s loop: ``(day, prices)`` for each day it could read, the rest counted in ``res``."""
    streak = 0  # consecutive failed days: a wall of 403/503s must not walk the whole range
    for i, d in enumerate(days, start=1):
        ds = d.isoformat()
        rec = records.get(ds)
        if not force and not topup and rec:
            status, h, _checked_at = rec
            if not _still_wanted(d, rec) and (status == "missing" or (status == "loaded" and h == ALL_PRINTINGS)):
                res.days_skipped += 1
                continue
        if streak >= _MAX_FAILED_STREAK:
            res.note = (f"stopped at {ds}: {streak} downloads failed in a row — tcgcsv.com may be "
                        f"refusing requests; run it again later (failed days are retried)")
            say(f"[{i}/{len(days)}] {ds}: stopping after {streak} failures in a row")
            break
        try:
            r, prices = _read_day(d, uni=uni, record=not topup)
        except tcgcsv.RateLimited as e:
            res.rate_limited = True
            res.note = (f"stopped at {ds}: tcgcsv.com is rate limiting downloads — run it again in a few "
                        f"minutes; loaded days are kept ({e})")
            say(f"[{i}/{len(days)}] {ds}: rate limited — stopping")
            break
        if r.status == "loaded":
            yield ds, prices
        say(f"[{i}/{len(days)}] {ds}: {r.status}" + (f" ({r.rows} rows)" if r.status == "loaded" else
                                                      f" — {r.detail}" if r.detail else ""))
        streak = streak + 1 if r.status == "failed" else 0
        if r.status == "loaded":
            res.days_loaded += 1
            res.rows += r.rows
        elif r.status == "missing":
            res.days_missing += 1
        else:
            res.days_failed += 1
            res.failures.append((ds, r.detail or ""))


def capture(*, progress: Callable[[str], None] | None = None) -> BackfillResult:
    """Top up to today: the newest loaded archive day on, plus every earlier day
    since :func:`daily_from` that still has no prices, so a day that failed or was
    published late is never left behind. Other old days are left alone (days loaded
    before every printing was kept are :func:`backfill`'s)."""
    today = _today()
    daily = daily_from()
    with db.transaction() as c:
        records = _day_records(c)
    start = max((d for d, rec in records.items() if rec[0] == "loaded"), default=daily.isoformat())
    return backfill(progress=progress, days=[
        d for d in wanted_days(min(daily, date.fromisoformat(start)), today, daily=daily)
        if d.isoformat() >= start or (d >= daily and _still_wanted(d, records.get(d.isoformat())))])


def status(*, conn=None) -> dict:
    """What is loaded: day counts by status, first/last loaded day, rows per
    source, distinct printings, days loaded before every printing was kept
    (``days_partial``: ``mm prices backfill`` completes them), archive files, wanted days not loaded (``gaps``), and
    the ones the site turned out to have no file for (``no_file``)."""
    today = _today()
    with db.transaction(conn) as c:
        by_status = dict(c.execute(
            "SELECT status, COUNT(*) FROM price_history_days WHERE source = ? GROUP BY status", (SOURCE_ARCHIVE,)))
        first_last = c.execute(
            "SELECT MIN(day), MAX(day) FROM price_history_days WHERE source = ? AND status = 'loaded'",
            (SOURCE_ARCHIVE,)).fetchone()
        rows = dict(c.execute(
            "SELECT s.source, SUM((SELECT COUNT(*) FROM card_price_history h WHERE h.series_id = s.series_id)) "
            "FROM price_series s GROUP BY s.source"))   # per series: a join looks the series up once per price
        printings = c.execute(
            "SELECT COUNT(DISTINCT s.scryfall_id) FROM price_series s WHERE EXISTS "
            "(SELECT 1 FROM card_price_history h WHERE h.series_id = s.series_id)").fetchone()[0]
        records = _day_records(c)
    files = list(archive_dir().glob("prices-*.7z")) if archive_dir().is_dir() else []
    gaps: list[str] = []
    no_file: list[str] = []
    for d in wanted_days(date.fromisoformat(FIRST_ARCHIVE_DAY), today, daily=daily_from()):
        rec = records.get(d.isoformat())
        if rec is None or rec[0] != "loaded":
            (gaps if _still_wanted(d, rec) else no_file).append(d.isoformat())
    return {
        "days_loaded": by_status.get("loaded", 0),
        "days_partial": sum(st == "loaded" and h != ALL_PRINTINGS for st, h, _at in records.values()),
        "days_missing": by_status.get("missing", 0),
        "days_failed": by_status.get("failed", 0),
        "first_day": first_last[0], "last_day": first_last[1],
        "rows": {SOURCE_ARCHIVE: rows.get(SOURCE_ARCHIVE, 0), SOURCE_SYNC: rows.get(SOURCE_SYNC, 0)},
        "printings": printings,
        "archive_files": len(files),
        "archive_bytes": sum(f.stat().st_size for f in files),
        "gaps": gaps, "no_file": no_file,
    }


# ---------- going-forward capture from sets.sync ----------

_SYNC_FINISH = (("usd", "nonfoil"), ("usd_foil", "foil"), ("usd_etched", "etched"))


def record_sync_prices(conn, cards: Iterable[dict], *, day: str) -> int:
    """Record the prices a Scryfall sync just fetched (``source='scryfall'``).
    Returns rows written."""
    out: list[tuple] = []
    for card in cards:
        if not card.get("id"):
            continue
        prices = card.get("prices") or {}
        for key, finish in _SYNC_FINISH:
            try:
                p = float(prices.get(key))
            except (TypeError, ValueError):
                continue
            if p > 0:
                out.append((card["id"], finish, SOURCE_SYNC, day, p))
    return write_prices(conn, out)
