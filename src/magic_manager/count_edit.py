"""Count editing — the engine behind Collection's *Edit counts* mode (web
checklist) and the per-row write the XLSX checklist ingest shares.

:func:`plan_counts` is the dry run (every old → new row and every problem, nothing
written); :func:`apply_counts` plans and writes ONE ``checklist`` ingest event,
all-or-nothing. Re-exported from :mod:`magic_manager.sets` for older callers.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from . import db

__all__ = ["BelowPledged", "CountChange", "StaleCounts", "apply_counts", "plan_counts", "write_count"]


def write_count(conn, ingest_id: int, scryfall_id: str, finish: str, qty: int) -> str | None:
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
    "stale": [{scryfall_id, finish, name, set_code,
    collector_number, expected, current}], "below_pledged":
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
                                  "name": name, "set_code": sc, "collector_number": cn,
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
    same transaction — holding the user file's write lock from the start
    (:func:`db.begin_user_write`) when this call owns the connection, so no other
    write can land between the plan and the write.

    Returns ``{"ingest_id", "added", "updated", "zeroed", "copies_added",
    "copies_removed", "rows": [{scryfall_id, finish, old_qty, new_qty}]}``;
    ``ingest_id`` is None when nothing changed (no event is left behind).
    """
    from . import ingest as ingest_mod

    items = list(changes)
    with db.transaction(conn) as c:
        if conn is None:
            db.begin_user_write(c)   # plan + write see one state (a borrowed conn is the caller's)
        plan = plan_counts(items, conn=c)
        if plan["unknown"]:
            raise LookupError(f"unknown printing(s): {', '.join(plan['unknown'][:5])}")
        if plan["stale"]:
            n = len(plan["stale"])
            name = plan["stale"][0]["name"]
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
                outcome = write_count(c, rec.ingest_id, r["scryfall_id"], r["finish"], r["new"])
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
