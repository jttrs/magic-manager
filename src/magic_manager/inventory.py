"""Inventory: physical-card ownership CRUD + value math.

The ``inventory`` table holds ONE row per ``(scryfall_id, finish)`` and is
the single source of truth for "do I own this card?". Pure CRUD + value
math — no CLI, no Typer, no printing.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import db, util
from . import ingest as ingest_mod


# ---------- row dataclass ----------

@dataclass
class InventoryRow:
    scryfall_id: str
    finish: str  # 'nonfoil' | 'foil'
    quantity: int
    name: str
    flavor_name: str | None
    set_code: str
    collector_number: str
    rarity: str
    prices_usd: float | None
    prices_usd_foil: float | None
    cmc: float | None
    acquired_at: str | None
    notes: str | None

    @property
    def unit_price(self) -> float | None:
        return self.prices_usd_foil if self.finish == "foil" else self.prices_usd

    @property
    def line_value(self) -> float | None:
        p = self.unit_price
        return p * self.quantity if p is not None else None

    @property
    def display_name(self) -> str:
        """Render as ``<flavor_name> / <oracle_name>`` for reskin printings,
        otherwise just the oracle name. Matches the convention used by the
        master-list XLSX writer (sets.py:369) so users see consistent names
        across `mm inventory show`, intake REPL feedback, and inventory
        checklists.
        """
        return f"{self.flavor_name} / {self.name}" if self.flavor_name else self.name


# ---------- read paths ----------

_SELECT_COLUMNS = """
    inv.scryfall_id, inv.finish, inv.quantity,
    c.name, c.flavor_name, c.set_code, c.collector_number, c.rarity,
    c.prices_usd, c.prices_usd_foil, c.cmc,
    inv.acquired_at, inv.notes
"""


def inventory_show() -> list[InventoryRow]:
    """Every row in the inventory table, joined to cards.

    Ordered by ``set_code, collector_number, finish`` for deterministic output.
    """
    with db.connect() as conn:
        rows = conn.execute(
            f"""
            SELECT {_SELECT_COLUMNS}
            FROM inventory inv
            JOIN cards c ON c.scryfall_id = inv.scryfall_id
            ORDER BY c.set_code, c.collector_number, inv.finish
            """
        ).fetchall()
    return [InventoryRow(**dict(r)) for r in rows]


def inventory_value() -> dict:
    """Total inventory value with missing-price diagnostics.

    Returns ``{"total": float, "rows": int, "missing_price": [(display_name,
    set_code, collector_number, finish), ...]}``. Mirrors :func:`lists.list_value`.
    """
    rows = inventory_show()
    total = 0.0
    missing_price: list[tuple] = []
    for r in rows:
        if r.line_value is None and r.quantity > 0:
            # Use display_name so reskin printings show as "<flavor> / <oracle>".
            missing_price.append((r.display_name, r.set_code, r.collector_number, r.finish))
        else:
            total += r.line_value or 0.0
    return {"total": total, "rows": len(rows), "missing_price": missing_price}


def inventory_summary(*, top_n: int = 5) -> dict:
    """Snapshot of the inventory for the readout / collision UX.

    Returns ``{"distinct_rows": N, "total_qty": N, "total_value": float,
    "top_value": [InventoryRow, ...]}`` covering only rows with quantity > 0
    (the inventory table's CHECK already enforces this, but the filter keeps
    the contract stable if that ever loosens).
    """
    rows = [r for r in inventory_show() if r.quantity > 0]
    rows_by_value = sorted(
        rows, key=lambda r: (r.line_value or 0.0), reverse=True,
    )
    return {
        "distinct_rows": len(rows),
        "total_qty": sum(r.quantity for r in rows),
        "total_value": sum((r.line_value or 0.0) for r in rows),
        "top_value": rows_by_value[:top_n],
    }


# ---------- write paths ----------

_VALID_FINISHES = ("nonfoil", "foil")


def _validate_finish(finish: str) -> None:
    if finish not in _VALID_FINISHES:
        raise ValueError(
            f"finish must be one of {_VALID_FINISHES!r}, got {finish!r}"
        )


def _validate_qty_positive(qty: int) -> None:
    if not isinstance(qty, int) or qty <= 0:
        raise ValueError(f"quantity must be a positive integer, got {qty!r}")


def free_quantity(
    scryfall_id: str,
    finish: str,
    *,
    conn=None,
) -> int:
    """How many copies of ``(scryfall_id, finish)`` are NOT assigned to a deck.

    Returns ``inventory.quantity - SUM(deck_assignments.count)`` for the pair,
    or 0 if inventory has no row. Negative results are impossible when write
    paths honor the overflow check; if one ever leaks through we clamp to 0
    so callers get a sane display.

    Pass ``conn`` when calling from inside an open transaction (e.g. the
    assign/unassign write paths) so this read joins the same view of the DB;
    otherwise a fresh connection is opened.
    """
    _validate_finish(finish)

    def _q(c):
        inv = c.execute(
            "SELECT quantity FROM inventory WHERE scryfall_id = ? AND finish = ?",
            (scryfall_id, finish),
        ).fetchone()
        owned = inv["quantity"] if inv else 0
        assigned = c.execute(
            "SELECT COALESCE(SUM(count), 0) AS s FROM deck_assignments "
            "WHERE scryfall_id = ? AND finish = ?",
            (scryfall_id, finish),
        ).fetchone()["s"]
        return max(0, owned - assigned)

    if conn is not None:
        return _q(conn)
    with db.connect() as c:
        return _q(c)


def free_quantities(scryfall_ids, *, conn=None) -> dict[str, int]:
    """Batched, finish-agnostic free copies: total owned (all finishes) minus
    total pledged to every deck (all finishes), clamped at 0, per scryfall_id."""
    ids = list(dict.fromkeys(scryfall_ids))

    def _q(c):
        out: dict[str, int] = {}
        for i in range(0, len(ids), 300):
            part = ids[i:i + 300]
            ph = ",".join("?" * len(part))
            owned = dict(c.execute(
                f"SELECT scryfall_id, SUM(quantity) FROM inventory "
                f"WHERE scryfall_id IN ({ph}) GROUP BY scryfall_id", part).fetchall())
            pledged = dict(c.execute(
                f"SELECT scryfall_id, SUM(count) FROM deck_assignments "
                f"WHERE scryfall_id IN ({ph}) GROUP BY scryfall_id", part).fetchall())
            for sid in part:
                out[sid] = max(0, (owned.get(sid) or 0) - (pledged.get(sid) or 0))
        return out

    if conn is not None:
        return _q(conn)
    with db.connect() as c:
        return _q(c)


def card_quantities(oracle_ids, *, conn=None) -> dict[str, tuple[int, int]]:
    """``{oracle_id: (owned, free)}`` across every printing and finish of each card
    you own (cards you own none of are omitted) — what can fill an any-printing deck
    row, so copies that aren't legal play copies (``NOT_PLAY_SQL``) don't count."""
    from . import printing_policy  # local: keep this module import-light
    ids = list(dict.fromkeys(o for o in oracle_ids if o))

    def _q(c):
        rows = [r for part in util.chunks(ids) for r in c.execute(
            f"""SELECT c.oracle_id, i.scryfall_id, SUM(i.quantity) FROM inventory i
                JOIN cards c ON c.scryfall_id = i.scryfall_id
                WHERE i.quantity > 0 AND NOT {printing_policy.NOT_PLAY_SQL.format(a='c.')}
                  AND c.oracle_id IN ({','.join('?' * len(part))})
                GROUP BY i.scryfall_id""", part)]
        free = free_quantities([r[1] for r in rows], conn=c)
        out: dict[str, tuple[int, int]] = {}
        for oid, sid, n in rows:
            own, fr = out.get(oid, (0, 0))
            out[oid] = (own + int(n), fr + free.get(sid, 0))
        return out

    if conn is not None:
        return _q(conn)
    with db.connect() as c:
        return _q(c)


def pledged_by_finish(conn, ids: list[str]) -> dict[tuple[str, str], int]:
    """Copies pledged to built decks per (scryfall_id, finish)."""
    out: dict[tuple[str, str], int] = {}
    for chunk in util.chunks(ids):
        ph = ",".join("?" * len(chunk))
        for sid, fin, q in conn.execute(
                f"SELECT scryfall_id, finish, SUM(count) FROM deck_assignments "
                f"WHERE scryfall_id IN ({ph}) GROUP BY scryfall_id, finish", chunk):
            out[(sid, fin)] = int(q or 0)
    return out


def pledged_by_deck(conn, ids: list[str]) -> dict[int, dict[tuple[str, str], int]]:
    """Pledged copies per deck: ``{deck_id: {(scryfall_id, finish): count}}`` over
    the given printings (only decks that pledge at least one of them appear)."""
    out: dict[int, dict[tuple[str, str], int]] = {}
    for chunk in util.chunks(ids):
        ph = ",".join("?" * len(chunk))
        for deck_id, sid, fin, q in conn.execute(
                f"SELECT deck_id, scryfall_id, finish, SUM(count) FROM deck_assignments "
                f"WHERE scryfall_id IN ({ph}) GROUP BY deck_id, scryfall_id, finish", chunk):
            if q:
                out.setdefault(deck_id, {})[(sid, fin)] = int(q)
    return out


def inventory_add(
    scryfall_id: str,
    finish: str,
    qty: int,
    *,
    replace: bool = False,
    notes: str | None = None,
    conn=None,
    ingest_id: int | None = None,
    method: str = "adhoc",
) -> dict:
    """Insert or merge an inventory row.

    Default behavior (``replace=False``) sums the new ``qty`` into any
    existing quantity, mirroring V1 free-form-list semantics. With
    ``replace=True``, the existing quantity is overwritten with ``qty``.

    On first INSERT, ``acquired_at`` is set to the current UTC timestamp
    and is never updated on subsequent merges — it represents when the
    card was first added to the inventory, not the most-recent edit.

    Raises ``ValueError`` for invalid ``finish`` or non-positive ``qty``.

    Pass ``conn`` to enlist in a caller's open transaction (e.g.
    ``import_precon`` adding all precon cards atomically); omit it for a
    standalone add.

    Provenance (V19): every change appends a SIGNED delta to the ledger in the
    SAME transaction. Pass ``ingest_id`` to attribute the delta to a caller's
    already-open event (e.g. ``import_precon``'s single precon event); if
    omitted, a fresh event of ``method`` (default ``'adhoc'``) is created here so
    a bare ``mm inventory add`` is still fully logged. ``inventory.quantity``
    therefore stays equal to ``SUM(delta)``.

    Returns ``{"action": "inserted"|"updated", "old_qty": int|None,
    "new_qty": int}``.
    """
    _validate_finish(finish)
    _validate_qty_positive(qty)

    with db.transaction(conn) as conn:
        if ingest_id is None:
            ingest_id = ingest_mod.create_event(conn, method)

        existing = conn.execute(
            "SELECT quantity FROM inventory WHERE scryfall_id = ? AND finish = ?",
            (scryfall_id, finish),
        ).fetchone()

        if existing is None:
            db.require_cards(conn, (scryfall_id,))
            now = db._utcnow_iso()
            conn.execute(
                """
                INSERT INTO inventory (scryfall_id, finish, quantity, acquired_at, notes)
                VALUES (?, ?, ?, ?, ?)
                """,
                (scryfall_id, finish, qty, now, notes),
            )
            ingest_mod.record_delta(conn, ingest_id, scryfall_id, finish, qty)
            return {"action": "inserted", "old_qty": None, "new_qty": qty}

        old_qty = existing["quantity"]
        new_qty = qty if replace else old_qty + qty
        # CHECK quantity > 0 always holds here: replace path requires qty>0
        # (validated above), additive path is old_qty + qty where both are >0.
        if notes is not None:
            conn.execute(
                """
                UPDATE inventory
                SET quantity = ?, notes = ?
                WHERE scryfall_id = ? AND finish = ?
                """,
                (new_qty, notes, scryfall_id, finish),
            )
        else:
            conn.execute(
                """
                UPDATE inventory
                SET quantity = ?
                WHERE scryfall_id = ? AND finish = ?
                """,
                (new_qty, scryfall_id, finish),
            )
        # Signed delta = the change actually applied (replace can move down).
        if new_qty != old_qty:
            ingest_mod.record_delta(conn, ingest_id, scryfall_id, finish,
                                    new_qty - old_qty)
        return {"action": "updated", "old_qty": old_qty, "new_qty": new_qty}


def inventory_remove(
    scryfall_id: str,
    finish: str,
    qty: int | None = None,
    *,
    conn=None,
    ingest_id: int | None = None,
    method: str = "adhoc",
) -> dict:
    """Remove inventory: full delete (``qty=None``) or decrement.

    - ``qty=None`` deletes the row entirely.
    - ``qty>0`` subtracts from the existing quantity; if the result is
      ``<= 0``, the row is deleted (the CHECK ``quantity > 0`` would
      reject any zero-or-negative UPDATE anyway).

    Provenance (V19): the removal appends a NEGATIVE delta to the ledger in the
    same transaction (``ingest_id`` to attribute to a caller's event, else a
    fresh ``method`` event). This is what makes a manual removal that drops
    inventory below a deck's pledged count explainable after the fact.

    Returns ``{"action": "deleted"|"decremented"|"not_found", "old_qty":
    int|None, "new_qty": int}``. ``new_qty`` is 0 for delete/not_found.
    """
    _validate_finish(finish)
    if qty is not None:
        _validate_qty_positive(qty)

    with db.transaction(conn) as conn:
        existing = conn.execute(
            "SELECT quantity FROM inventory WHERE scryfall_id = ? AND finish = ?",
            (scryfall_id, finish),
        ).fetchone()

        if existing is None:
            return {"action": "not_found", "old_qty": None, "new_qty": 0}

        old_qty = existing["quantity"]
        if ingest_id is None:
            ingest_id = ingest_mod.create_event(conn, method)

        if qty is None or old_qty - qty <= 0:
            conn.execute(
                "DELETE FROM inventory WHERE scryfall_id = ? AND finish = ?",
                (scryfall_id, finish),
            )
            ingest_mod.record_delta(conn, ingest_id, scryfall_id, finish, -old_qty)
            return {"action": "deleted", "old_qty": old_qty, "new_qty": 0}

        new_qty = old_qty - qty
        conn.execute(
            """
            UPDATE inventory
            SET quantity = ?
            WHERE scryfall_id = ? AND finish = ?
            """,
            (new_qty, scryfall_id, finish),
        )
        ingest_mod.record_delta(conn, ingest_id, scryfall_id, finish, -qty)
        return {"action": "decremented", "old_qty": old_qty, "new_qty": new_qty}


def inventory_set(
    scryfall_id: str,
    finish: str,
    qty: int,
    *,
    notes: str | None = None,
    conn=None,
    ingest_id: int | None = None,
    method: str = "intake",
) -> dict:
    """Atomic replace: cell-driven set used by the intake REPL.

    - ``qty == 0`` deletes the row (matching the XLSX cell-emptied semantic).
    - ``qty > 0`` upserts the row to exactly ``qty``.

    On first INSERT, ``acquired_at`` is stamped; on update, it is preserved
    via ``COALESCE``-equivalent branch logic (we don't touch ``acquired_at``
    on the UPDATE path).

    Provenance (V19): the signed change (``qty - old_qty``) is appended to the
    ledger in the same transaction. Pass ``ingest_id`` to attribute to a
    caller's open event (the intake session opens ONE ``intake`` event and
    threads it through every line); if omitted a fresh ``method`` (default
    ``'intake'``) event is created.

    Raises ``ValueError`` for invalid ``finish`` or negative ``qty``.

    Returns the same dict shape as :func:`inventory_add`. For the delete
    path: ``{"action": "deleted", "old_qty": int|None, "new_qty": 0}``.
    """
    _validate_finish(finish)
    if not isinstance(qty, int) or qty < 0:
        raise ValueError(f"quantity must be a non-negative integer, got {qty!r}")

    with db.transaction(conn) as conn:
        existing = conn.execute(
            "SELECT quantity FROM inventory WHERE scryfall_id = ? AND finish = ?",
            (scryfall_id, finish),
        ).fetchone()

        def _event() -> int:
            return ingest_id if ingest_id is not None else ingest_mod.create_event(conn, method)

        if qty == 0:
            if existing is None:
                return {"action": "not_found", "old_qty": None, "new_qty": 0}
            old_qty = existing["quantity"]
            conn.execute(
                "DELETE FROM inventory WHERE scryfall_id = ? AND finish = ?",
                (scryfall_id, finish),
            )
            ingest_mod.record_delta(conn, _event(), scryfall_id, finish, -old_qty)
            return {"action": "deleted", "old_qty": old_qty, "new_qty": 0}

        if existing is None:
            db.require_cards(conn, (scryfall_id,))
            now = db._utcnow_iso()
            conn.execute(
                """
                INSERT INTO inventory (scryfall_id, finish, quantity, acquired_at, notes)
                VALUES (?, ?, ?, ?, ?)
                """,
                (scryfall_id, finish, qty, now, notes),
            )
            ingest_mod.record_delta(conn, _event(), scryfall_id, finish, qty)
            return {"action": "inserted", "old_qty": None, "new_qty": qty}

        old_qty = existing["quantity"]
        if notes is not None:
            conn.execute(
                """
                UPDATE inventory
                SET quantity = ?, notes = ?
                WHERE scryfall_id = ? AND finish = ?
                """,
                (qty, notes, scryfall_id, finish),
            )
        else:
            conn.execute(
                """
                UPDATE inventory
                SET quantity = ?
                WHERE scryfall_id = ? AND finish = ?
                """,
                (qty, scryfall_id, finish),
            )
        if qty != old_qty:
            ingest_mod.record_delta(conn, _event(), scryfall_id, finish, qty - old_qty)
        return {"action": "updated", "old_qty": old_qty, "new_qty": qty}
