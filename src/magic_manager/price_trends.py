"""Price trends: how a basket of printings moved over a window.

Read-only and offline — it reads ``card_price_history`` (see
:mod:`price_history`) and never fetches. The basket is any selector's rows
(``basket``): in ``owned`` mode each position is weighted by the copies you hold,
otherwise every printing counts once. Start/end/checkpoint values are computed
over the items priced at BOTH ends (a constant basket), so a change reflects
price movement, not what was bought or sold. All arithmetic lives here; the
CLI and ``scripts/price_trends.py`` only relay :func:`render_markdown`.
"""
from __future__ import annotations

import bisect
import re
import statistics
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Iterable

from . import all_printings, db, price_history, selectors, treatments, util

WINDOW_RE = re.compile(r"^(\d+)([dwmy])$")
TOLERANCE_DAYS = 10
FLAT_PCT = 0.005          # |pct| below this counts as flat
BREAKDOWNS = (None, "rarity", "set", "finish", "treatment")
# Anchors before the end day, shown as checkpoints when they fall inside the window.
_ANCHORS = (("90d", 90), ("30d", 30), ("7d", 7))
# An anchor (checkpoint / weekly point) is shown only when at least this share of
# the constant basket has a real price near it; below that it would read as
# "unchanged" because the missing items keep their start price.
ANCHOR_MIN_COVERAGE = 0.9
# ``settle_start``: a window opens no earlier than the first Monday at least this
# share of the basket's currently priced items had a price (a set released halfway
# through would otherwise leave almost nothing to follow).
SETTLED_START_SHARE = 0.5
_UNIT_DAYS = {"d": 1, "w": 7, "m": 30, "y": 365}
_SOURCE_LABEL = {"tcgplayer": "TCGplayer market", "scryfall": "Scryfall"}


def parse_since(s: str, *, today: date, first_day: date | None) -> date:
    """``<n>d|w|m|y`` (months = 30 days, years = 365) back from ``today``, a
    ``YYYY-MM-DD`` date, or ``all`` (the first loaded day; ``today`` when none)."""
    s = (s or "").strip().lower()
    if s == "all":
        return first_day or today
    m = WINDOW_RE.match(s)
    if m:
        return today - timedelta(days=int(m.group(1)) * _UNIT_DAYS[m.group(2)])
    try:
        return date.fromisoformat(s)
    except ValueError:
        raise ValueError(f"bad window {s!r}: use <n>d|w|m|y, YYYY-MM-DD or all") from None


@dataclass(frozen=True)
class Item:
    scryfall_id: str
    finish: str
    weight: int
    name: str
    set_code: str
    collector_number: str
    rarity: str | None
    treatment: str | None


@dataclass(frozen=True)
class Mover:
    item: Item
    start: float
    end: float

    @property
    def delta_usd(self) -> float:
        return (self.end - self.start) * self.item.weight

    @property
    def pct(self) -> float:
        return self.end / self.start - 1


@dataclass
class Group:
    key: str
    items: int
    priced: int
    start_value: float
    end_value: float
    change_usd: float
    change_pct: float | None
    median_pct: float | None
    up: int
    down: int
    flat: int
    checkpoints: list[tuple[str, float]] = field(default_factory=list)


@dataclass
class TrendResult:
    selector: str
    owned: bool
    source: str
    start_day: str
    end_day: str
    total: Group
    breakdown: list[Group]
    risers: list[Mover]
    fallers: list[Mover]
    unpriced: list[Item]
    weekly: list[tuple[str, float]]
    notes: list[str]
    by: str | None = None
    history_since: str | None = None
    start_moved: bool = False  # `settle_start` opened the window later than asked
    title: str | None = None   # display name (e.g. a card name) in place of the selector


# ---------- basket ----------

def basket(selector: str, *, owned: bool) -> list[Item]:
    """The selector's rows as priced positions. ``owned`` adds the ``owned``
    modifier (when the term is a universe term, not already inventory-derived)
    and weights by copies held; otherwise every (printing, finish) counts once."""
    try:
        sel = selectors.parse(selector)
    except selectors.SelectorParseError as e:
        raise selectors.SelectorInputError(f"error: invalid selector: {e}") from e
    text = selector
    if (owned and sel.term.kind not in ("inventory", "free", "wishlist", "assigned")
            and not any(m.kind == "owned" for m in sel.modifiers)):
        text = selector + " owned"
    rows = selectors.materialize_or_raise(text)
    if owned and sel.term.kind == "wishlist":
        rows = selectors._modifier_owned(rows)  # copies held, not copies wanted
    merged: dict[tuple[str, str], Item] = {}
    for r in rows:
        key = (r.scryfall_id, r.finish)
        w = int(r.quantity) if owned else 1
        prev = merged.get(key)
        if prev is not None:
            if owned:
                merged[key] = Item(**{**prev.__dict__, "weight": prev.weight + w})
            continue
        c = r.card
        merged[key] = Item(
            scryfall_id=r.scryfall_id, finish=r.finish, weight=w,
            name=c.get("name") or "", set_code=c.get("set") or "",
            collector_number=c.get("collector_number") or "", rarity=c.get("rarity"),
            treatment=treatments.compute_treatment(c, finish=r.finish) or "regular")
    return list(merged.values())


def family_basket(families: Iterable[str]) -> list[Item]:
    """Every copy you own in these set families (Collection's family rule, promos
    and tokens included), weighted by copies; no families = everything you own.
    A code no family has is skipped, as Collection skips it."""
    from . import family_status
    codes: set[str] = set()
    asked = False
    for code in families:
        asked = True
        try:
            parent, _name, related = family_status.resolve_family(code)
        except LookupError:
            continue
        codes |= family_status._family_code_set(parent, related)
    items = basket("inventory", owned=True)
    return [i for i in items if i.set_code.lower() in codes] if asked else items


# ---------- history lookups ----------

def _read_rows(conn, series_ids: list[int], lo: int, hi: int,
               only: list[int] | None = None) -> dict[int, list[tuple[int, int]]]:
    """``{series_id: [(day, cents)]}`` in ``[lo, hi]``, oldest first; ``only`` = just those days."""
    # "+day" keeps SQLite scanning each series once and filtering, not seeking per day
    pick = f" AND +day IN ({','.join(map(str, only))})" if only is not None else ""
    out: dict[int, list[tuple[int, int]]] = {}
    for series_id, day, cents in conn.execute(
            f"SELECT series_id, day, cents FROM card_price_history WHERE series_id IN "
            f"({','.join('?' * len(series_ids))}) AND day BETWEEN ? AND ?{pick} ORDER BY series_id, day",
            (*series_ids, lo, hi)):
        out.setdefault(series_id, []).append((day, cents))
    return out


def _read_sampled(conn, series_ids: list[int], days: list[int], lo: int) -> dict[int, list[tuple[int, int]]]:
    """The rows that decide each series' price on ``days``: that day's own row, or —
    where it has none — every row of the ``TOLERANCE_DAYS`` before it."""
    out = _read_rows(conn, series_ids, days[0], days[-1], only=days)
    for series_id in series_ids:
        got = out.get(series_id, [])
        have = {d for d, _v in got}
        absent = [d for d in days if d not in have]
        if absent:
            near = _read_rows(conn, [series_id], max(lo, absent[0] - TOLERANCE_DAYS), absent[-1]).get(series_id)
            if near:
                out[series_id] = sorted({**dict(got), **dict(near)}.items())
    return out


class _PriceIndex:
    """History for a set of ``(scryfall_id, finish)`` keys over ``[lo, hi]``,
    loaded once per source into per-series sorted day lists so any number of
    :meth:`at` lookups are in memory. Lookup rule (one place): the newest row in
    ``[day - TOLERANCE_DAYS, day]``; the requested source first, then — for
    ``tcgplayer`` only — ``scryfall``; a still-missing foil key falls back to the
    printing's ``etched`` series (inventory stores etched as foil) by the same rule."""

    def __init__(self, keys: list[tuple[str, str]], source: str,
                 series: dict[tuple[str, str, str], tuple[list[int], list[int]]]):
        self.keys = keys
        self.sources = [source] + (["scryfall"] if source == "tcgplayer" else [])
        self._series = series

    @classmethod
    def load(cls, keys: Iterable[tuple[str, str]], lo: date, hi: date, source: str, conn=None,
             sample: Iterable[date] | None = None) -> "_PriceIndex":
        """``sample``: the only days :meth:`at` will be asked for. Then a series is read
        on just those days, plus the days before any of them it has no price on — the
        same answers from a fraction of the rows (:meth:`series` needs them all)."""
        wanted = list(dict.fromkeys(keys))
        index = cls(wanted, source, {})
        lookup = list(dict.fromkeys(wanted + [(sid, "etched") for sid, fin in wanted if fin == "foil"]))
        lo_n, hi_n = price_history.day_num(lo), price_history.day_num(hi)
        with db.transaction(conn) as c:
            for src in index.sources:
                ids = price_history.series_ids(c, ((sid, fin, src) for sid, fin in lookup), create=False)
                by_series = {series_id: key for key, series_id in ids.items()}
                for chunk in util.chunks(sorted(by_series), 500):
                    if sample is None:
                        found = _read_rows(c, chunk, lo_n, hi_n)
                    else:
                        found = _read_sampled(c, chunk, sorted({price_history.day_num(d) for d in sample}), lo_n)
                    for series_id, rows in found.items():
                        index._series[by_series[series_id]] = ([d for d, _v in rows], [v for _d, v in rows])
        return index

    def drop_presale(self, conn=None, released: dict[str, str] | None = None) -> set[str]:
        """Forget prices dated before their printing's release: presale listings run
        many times the price a card settles at. Returns the printings it dropped any
        from; an unknown release date drops nothing. ``released``: the dates, when known."""
        if released is None:
            released = {}
            with db.transaction(conn) as c:
                for chunk in util.chunks(sorted({sid for sid, _fin, _src in self._series}), 500):
                    released.update((sid, day) for sid, day in c.execute(
                        f"SELECT scryfall_id, released_at FROM cards WHERE released_at IS NOT NULL "
                        f"AND scryfall_id IN ({','.join('?' * len(chunk))})", chunk))
        first = {sid: price_history.day_num(day[:10]) for sid, day in released.items() if day}
        trimmed: set[str] = set()
        for key, (days, vals) in self._series.items():
            i = bisect.bisect_left(days, first.get(key[0], 0))
            if i:
                self._series[key] = (days[i:], vals[i:])
                trimmed.add(key[0])
        return trimmed

    def _find(self, sid: str, finish: str, day_n: int) -> float | None:
        for src in self.sources:
            s = self._series.get((sid, finish, src))
            if s:
                i = bisect.bisect_right(s[0], day_n) - 1
                if i >= 0 and s[0][i] >= day_n - TOLERANCE_DAYS:
                    return s[1][i] / 100
        return None

    def series(self, sid: str, finish: str) -> list[tuple[str, float]]:
        """Every loaded price of one finish, each source's day kept only where
        :meth:`at` would read it."""
        merged: dict[int, int] = {}
        for src in self.sources:
            days, vals = self._series.get((sid, finish, src), ([], []))
            taken = sorted(merged)
            for d, cents in zip(days, vals):
                i = bisect.bisect_right(taken, d) - 1
                if i < 0 or taken[i] < d - TOLERANCE_DAYS:
                    merged[d] = cents
        return [(price_history.day_iso(d), merged[d] / 100) for d in sorted(merged)]

    def at(self, day: date, keys: Iterable[tuple[str, str]] | None = None) -> dict[tuple[str, str], float]:
        day_n = price_history.day_num(day)
        out: dict[tuple[str, str], float] = {}
        for sid, fin in (self.keys if keys is None else keys):
            p = self._find(sid, fin, day_n)
            if p is None and fin == "foil":
                p = self._find(sid, "etched", day_n)
            if p is not None:
                out[(sid, fin)] = p
        return out


def prices_at(keys: Iterable[tuple[str, str]], day: date, *, source: str, conn=None) -> dict[tuple[str, str], float]:
    """Unit price per ``(scryfall_id, finish)``: the newest row in
    ``[day - TOLERANCE_DAYS, day]``. For ``tcgplayer`` gaps are filled from
    ``scryfall`` rows by the same rule — never the reverse. A foil key with no
    foil series falls back to the printing's etched series."""
    wanted = list(dict.fromkeys(keys))
    if not wanted:
        return {}
    return _PriceIndex.load(wanted, day - timedelta(days=TOLERANCE_DAYS), day, source, conn).at(day)


def _history_bounds(conn=None) -> tuple[date | None, date | None]:
    """First/last day history covers: loaded archive days, else any stored row."""
    with db.transaction(conn) as c:
        lo, hi = c.execute("SELECT MIN(day), MAX(day) FROM price_history_days WHERE status = 'loaded'").fetchone()
        if lo is None:
            lo, hi = c.execute("SELECT MIN(day), MAX(day) FROM card_price_history").fetchone()
            lo, hi = (None, None) if lo is None else (price_history.day_iso(lo), price_history.day_iso(hi))
    return (date.fromisoformat(lo) if lo else None, date.fromisoformat(hi) if hi else None)


def _cheapest_by_day(series: list[list[tuple[str, float]]]) -> list[tuple[str, float]]:
    """The lowest price across the series on every day any of them has one. A series
    with none that day counts at its newest price within ``TOLERANCE_DAYS``, so one
    missed reading of the cheapest printing isn't drawn as a jump."""
    by_day: dict[int, list[tuple[int, float]]] = {}
    for i, points in enumerate(series):
        for day, usd in points:
            by_day.setdefault(price_history.day_num(day), []).append((i, usd))
    newest: dict[int, tuple[int, float]] = {}
    out = []
    for day in sorted(by_day):
        newest.update((i, (day, usd)) for i, usd in by_day[day])
        out.append((price_history.day_iso(day),
                    min(usd for d, usd in newest.values() if d >= day - TOLERANCE_DAYS)))
    return out


@dataclass(frozen=True)
class CardSeries:
    series: dict[str, list[tuple[str, float]]]  # finish -> [(YYYY-MM-DD, usd)], oldest first
    presale_dropped: bool
    printings: int                              # how many printings the prices come from


def card_series(scryfall_id: str, *, any_printing: bool = False) -> CardSeries:
    """One printing's stored prices per finish (``nonfoil`` / ``foil``), oldest first:
    ``[(YYYY-MM-DD, usd)]``. The basket rules apply — TCGplayer first, Scryfall only on
    days no TCGplayer price is near, a foil-less printing's etched prices as its foil.
    A finish with no prices is left out. Presale prices are dropped (``presale_dropped``)
    unless they are all there is. ``any_printing``: the cheapest printing of the card
    each day instead (English play copies), each printing by the same rules. ``LookupError`` for an unknown
    printing."""
    with db.connect() as conn:
        every = all_printings.of_card(conn, scryfall_id)
        follow = [sid for sid, p in every.items() if p["stands_in"]] if any_printing else []
        released = {sid: every[sid]["released_at"] for sid in follow or [scryfall_id]}
        idx = _PriceIndex.load([(sid, fin) for sid in released for fin in ("nonfoil", "foil")],
                               date.min, date.max, "tcgplayer", conn)

        def read() -> tuple[dict[str, list[tuple[str, float]]], int]:
            per = {sid: (idx.series(sid, "nonfoil"), idx.series(sid, "foil") or idx.series(sid, "etched"))
                   for sid in released}
            series = {finish: _cheapest_by_day([p[i] for p in per.values() if p[i]])
                      for i, finish in enumerate(("nonfoil", "foil"))}
            return {f: points for f, points in series.items() if points}, sum(any(p) for p in per.values())
        everything = read()
        dropped = bool(idx.drop_presale(conn, released))
        settled = read()
    return CardSeries(settled[0], dropped, settled[1]) if settled[0] else CardSeries(everything[0], False, everything[1])


# ---------- the trend ----------

def _value(movers: list[Mover], prices: dict[tuple[str, str], float] | None) -> float:
    """Σ weight × price at an anchor over a fixed priced set; an item with no
    price at that anchor keeps its start price (so the basket stays constant)."""
    total = 0.0
    for m in movers:
        p = m.start if prices is None else prices.get((m.item.scryfall_id, m.item.finish), m.start)
        total += m.item.weight * p
    return total


def _group(key: str, items: list[Item], movers: list[Mover],
           anchors: list[tuple[str, dict]]) -> Group:
    start_v = sum(m.item.weight * m.start for m in movers)
    end_v = sum(m.item.weight * m.end for m in movers)
    pcts = [m.pct for m in movers]
    return Group(
        key=key, items=len(items), priced=len(movers),
        start_value=start_v, end_value=end_v, change_usd=end_v - start_v,
        change_pct=(end_v / start_v - 1) if start_v else None,
        median_pct=statistics.median(pcts) if pcts else None,
        up=sum(1 for p in pcts if p >= FLAT_PCT), down=sum(1 for p in pcts if p <= -FLAT_PCT),
        flat=sum(1 for p in pcts if abs(p) < FLAT_PCT),
        checkpoints=[(label, _value(movers, pm)) for label, pm in anchors] if movers else [])


def _bucket(item: Item, by: str) -> str:
    return {"rarity": item.rarity, "set": item.set_code, "finish": item.finish,
            "treatment": item.treatment}[by] or "unknown"


def as_dict(r: TrendResult) -> dict:
    """``dataclasses.asdict`` plus each mover's derived ``delta_usd`` / ``pct``."""
    d = asdict(r)
    for key in ("risers", "fallers"):
        for row, m in zip(d[key], getattr(r, key)):
            row["delta_usd"], row["pct"] = m.delta_usd, m.pct
    return d


def trend(selector: str, *, owned: bool = False, since: str = "90d", until: str | None = None,
          by: str | None = None, top: int = 10, source: str = "tcgplayer",
          today: date | None = None, items: list[Item] | None = None,
          settle_start: bool = False) -> TrendResult:
    """The window's trend over ``selector``'s basket (or ``items``, a ready basket
    that ``selector`` only names). ``settle_start`` ignores presale prices and moves
    the start forward to when at least half of today's priced items had a price."""
    if by not in BREAKDOWNS:
        raise ValueError(f"bad --by {by!r}: use rarity|set|finish|treatment")
    if source not in _SOURCE_LABEL:
        raise ValueError(f"bad source {source!r}: use tcgplayer|scryfall")
    today = today or datetime.now(timezone.utc).date()
    first, last = _history_bounds()
    if until:
        try:
            end = date.fromisoformat(until)
        except ValueError:
            raise ValueError(f"bad --until {until!r}: use YYYY-MM-DD") from None
    else:
        end = last or today
    start = parse_since(since, today=end, first_day=first)
    if start > end:
        raise ValueError(f"window starts {start} after it ends {end}")
    if items is None:
        items = basket(selector, owned=owned)
    notes: list[str] = []
    if not until and last is not None and last < today - timedelta(days=TOLERANCE_DAYS):
        notes.append(f"history ends {last} — run mm prices capture to bring it up to date")
    if first is None:
        notes.append("no history loaded — run mm prices backfill")
    elif start < first - timedelta(days=TOLERANCE_DAYS):
        notes.append(f"history only starts {first}; earlier prices are unavailable")

    keys = [(i.scryfall_id, i.finish) for i in items]
    mondays = [d for i in range((end - start).days + 1) if (d := start + timedelta(days=i)).weekday() == 0]
    idx = _PriceIndex.load(keys, start - timedelta(days=TOLERANCE_DAYS), end, source, sample=[
        start, end, *mondays, *(d for _label, n in _ANCHORS if start < (d := end - timedelta(days=n)) < end)])
    if settle_start:
        idx.drop_presale()
    p_start = idx.at(start)
    p_end = idx.at(end)
    start_moved = False
    if settle_start and p_end:
        def settled(prices: dict) -> bool:
            return sum(1 for k in p_end if k in prices) >= SETTLED_START_SHARE * len(p_end)
        d = start
        while not settled(p_start) and d < end:
            d = min(end, d + timedelta(days=7 - d.weekday()))
            p_start = idx.at(d, p_end)
        start_moved, start = d != start, d
    movers = [Mover(i, p_start[(i.scryfall_id, i.finish)], p_end[(i.scryfall_id, i.finish)])
              for i in items if (i.scryfall_id, i.finish) in p_start and (i.scryfall_id, i.finish) in p_end]
    unpriced = [i for i in items if (i.scryfall_id, i.finish) not in p_start
                or (i.scryfall_id, i.finish) not in p_end]
    pkeys = [(m.item.scryfall_id, m.item.finish) for m in movers]

    def covered(pm: dict) -> bool:
        return len(pm) >= ANCHOR_MIN_COVERAGE * len(pkeys)

    anchors: list[tuple[str, dict]] = []
    for label, days in _ANCHORS:
        d = end - timedelta(days=days)
        if start < d < end and pkeys:
            pm = idx.at(d, pkeys)
            if covered(pm):
                anchors.append((label, pm))
            else:
                notes.append(f"no history near {label} ago")
    tot_anchors = [("start", None), *anchors, ("end", {k: m.end for k, m in zip(pkeys, movers)})]

    def anchors_for(group_movers: list[Mover]) -> list[tuple[str, dict]]:
        return [(label, pm if pm is not None else {(m.item.scryfall_id, m.item.finish): m.start
                                                    for m in group_movers})
                for label, pm in tot_anchors]

    total = _group("All", items, movers, anchors_for(movers))

    breakdown: list[Group] = []
    if by:
        buckets: dict[str, tuple[list[Item], list[Mover]]] = {}
        for i in items:
            buckets.setdefault(_bucket(i, by), ([], []))[0].append(i)
        for m in movers:
            buckets[_bucket(m.item, by)][1].append(m)
        breakdown = [_group(k, its, mvs, anchors_for(mvs)) for k, (its, mvs) in buckets.items()]
        breakdown.sort(key=lambda g: g.end_value, reverse=True)

    ranked = sorted(movers, key=lambda m: m.delta_usd)
    fallers = [m for m in ranked if m.delta_usd < 0][:top]
    risers = [m for m in reversed(ranked) if m.delta_usd > 0][:top]

    weekly: list[tuple[str, float]] = []
    if movers:
        d = start + timedelta(days=(7 - start.weekday()) % 7)
        while d <= end:
            pm = idx.at(d, pkeys)
            if covered(pm):
                weekly.append((d.isoformat(), _value(movers, pm)))
            d += timedelta(days=7)

    return TrendResult(
        selector=selector, owned=owned, source=source, start_day=start.isoformat(), end_day=end.isoformat(),
        total=total, breakdown=breakdown, risers=risers,
        fallers=fallers, unpriced=unpriced, weekly=weekly, notes=notes,
        by=by, history_since=first.isoformat() if first else None, start_moved=start_moved)


def card_selector(name: str, *, conn=None) -> str:
    """An ``ids:`` selector for every local printing named ``name`` (or whose
    front face is ``name`` for a double-faced ``A // B`` card), case-insensitive.
    Offline. ``LookupError`` when no local printing has that name."""
    needle = name.strip().lower()
    front = needle.split(" // ")[0].strip()
    prefix = front + " // "
    with db.transaction(conn) as c:
        ids = [r[0] for r in c.execute(
            "SELECT scryfall_id FROM cards WHERE lower(name) = ? OR lower(name) = ? "
            "OR substr(lower(name), 1, ?) = ? ORDER BY set_code, collector_number",
            (needle, front, len(prefix), prefix))]
    if not ids:
        raise LookupError(f"no local printing named {name!r} (sync its set first)")
    return "ids:" + ",".join(ids)


# ---------- presentation ----------

def _usd(v: float) -> str:
    return f"${v:,.2f}"


def _signed_usd(v: float) -> str:
    return f"{'+' if v >= 0 else '-'}${abs(v):,.2f}"


def _pct(v: float | None, digits: int = 1) -> str:
    return "—" if v is None else f"{v * 100:+.{digits}f}%"


def _label(i: Item) -> str:
    foil = " foil" if i.finish != "nonfoil" else ""
    return f"{i.name} ({i.set_code.upper()} {i.collector_number}){foil}"


def _mover_table(title: str, movers: list[Mover]) -> list[str]:
    lines = [f"**{title}**", "", "| Card | Start | End | Δ$ | % |", "|---|---|---|---|---|"]
    for m in movers:
        w = f" ×{m.item.weight}" if m.item.weight > 1 else ""
        lines.append(f"| {_label(m.item)}{w} | {_usd(m.start)} | {_usd(m.end)} | "
                     f"{_signed_usd(m.delta_usd)} | {_pct(m.pct)} |")
    return lines


def render_markdown(r: TrendResult) -> str:
    t = r.total
    what = "owned copies" if r.owned else "every printing"
    out = [f"### Price trend — {r.title or r.selector} ({what}) · {r.start_day} → {r.end_day} · "
           f"{_SOURCE_LABEL.get(r.source, r.source)}", "", "| Metric | Value |", "|---|---|"]
    out.append(f"| Value | {_usd(t.start_value)} → {_usd(t.end_value)} "
               f"({_signed_usd(t.change_usd)}, {_pct(t.change_pct)}) |")
    out.append(f"| Typical card | median {_pct(t.median_pct)} · ↑ {t.up} up / ↓ {t.down} down / = {t.flat} flat |")
    out.append(f"| Priced | {t.priced} of {t.items} ({len(r.unpriced)} unpriced) |")
    cps = [f"{label} ago {_usd(v)}" for label, v in t.checkpoints if label not in ("start", "end")]
    if cps:
        out.append(f"| Checkpoints | {' · '.join(cps)} |")
    if r.by and r.breakdown:
        out += ["", f"| {r.by.capitalize()} | Items | Start | End | Change | % | Median % |",
                "|---|---|---|---|---|---|---|"]
        for g in r.breakdown:
            out.append(f"| {g.key} | {g.priced}/{g.items} | {_usd(g.start_value)} | {_usd(g.end_value)} | "
                       f"{_signed_usd(g.change_usd)} | {_pct(g.change_pct)} | {_pct(g.median_pct)} |")
    if r.fallers:
        out += [""] + _mover_table("Biggest fallers", r.fallers)
    if r.risers:
        out += [""] + _mover_table("Biggest risers", r.risers)
    tail = f"Prices through: {r.end_day}"
    if r.history_since:
        tail += f" (history since {r.history_since})"
    out += ["", tail + "." + ("  " + "; ".join(r.notes) if r.notes else "")]
    return "\n".join(out)
