"""Collection *Edit counts* draft, kept per user on the server.

The draft is the web sheet's unsaved cells — one entry per ``"<scryfall_id>|<finish>"``
(the shape of ``DraftEntry`` in ``web/src/core/checklist.ts``). It lives under the
user's ``settings`` key :data:`SETTING_KEY` as ``{rev, updated_at, cells}``, so it
follows the user across browsers and devices; the browser keeps a copy as its
offline cache.

Writes are per-cell patches (``set`` / ``drop``) applied under the user file's write
lock: the last edit to a cell wins, and edits to different cells from two tabs or
devices merge. ``rev`` goes up on every write; a patch made from an older ``rev``
still applies and reports ``conflict`` so the client refetches.

Not collection data: kept out of undo (``undo.KEEP_SETTINGS``) and out of the
"profile holds data" test (``userfiles._PROFILE_ONLY_SETTINGS``), like the preferences.
"""
from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from typing import Any

from . import db

__all__ = ["SETTING_KEY", "MAX_CELLS", "MAX_BYTES", "get", "patch", "clear", "drop_saved"]

SETTING_KEY = "collection.checklist_draft"
MAX_CELLS = 10_000
MAX_BYTES = 2_000_000
FINISHES = ("nonfoil", "foil")


def _empty() -> dict[str, Any]:
    return {"rev": 0, "updated_at": None, "cells": {}}


def _read(conn) -> dict[str, Any]:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (SETTING_KEY,)).fetchone()
    if not (row and row[0]):
        return _empty()
    try:
        data = json.loads(row[0])
    except ValueError:
        return _empty()
    if not isinstance(data, dict):
        return _empty()
    cells = data.get("cells")
    out = {}
    if isinstance(cells, dict):
        for k, v in cells.items():
            try:
                out[k] = normalize(k, v)
            except ValueError:
                continue   # a cell this code no longer accepts is dropped, never fatal
    rev = data.get("rev")
    return {"rev": rev if isinstance(rev, int) and rev >= 0 else 0,
            "updated_at": data.get("updated_at") if isinstance(data.get("updated_at"), str) else None,
            "cells": out}


def _write(conn, rev: int, cells: dict[str, dict]) -> dict[str, Any]:
    draft = {"rev": rev, "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "cells": cells}
    text = json.dumps(draft, sort_keys=True, separators=(",", ":"))
    if len(text.encode()) > MAX_BYTES:
        raise ValueError(f"the draft is too large to keep (over {MAX_BYTES // 1_000_000} MB); save or discard some counts")
    conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                 "ON CONFLICT (key) DO UPDATE SET value = excluded.value", (SETTING_KEY, text))
    return draft


def _int(v: Any, field: str, key: str) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or v < 0 or v > 9999:
        raise ValueError(f"{key}: {field} must be a whole number from 0 to 9999")
    return v


def normalize(key: str, entry: Any) -> dict[str, Any]:
    """One cell, checked and reduced to the fields the sheet keeps (the rule
    ``readDraft`` applies in the browser). Raises ``ValueError``."""
    if not isinstance(entry, Mapping):
        raise ValueError(f"{key}: a cell must be an object")
    sid, finish = entry.get("id"), entry.get("finish")
    if not isinstance(sid, str) or not sid or finish not in FINISHES:
        raise ValueError(f"{key}: a cell needs an id and a finish (nonfoil or foil)")
    if key != f"{sid}|{finish}":
        raise ValueError(f"{key}: the key must be '<id>|<finish>'")
    unit = entry.get("unit")
    if unit is not None and (isinstance(unit, bool) or not isinstance(unit, (int, float)) or unit < 0):
        raise ValueError(f"{key}: unit must be a price or null")
    out: dict[str, Any] = {
        "id": sid, "finish": finish,
        "qty": _int(entry.get("qty"), "qty", key),
        "was": _int(entry.get("was"), "was", key),
        "min": _int(entry.get("min", 0), "min", key),
        "unit": float(unit) if unit is not None else None,
        "name": entry["name"] if isinstance(entry.get("name"), str) else sid,
        "family": entry["family"] if isinstance(entry.get("family"), str) else "",
    }
    if entry.get("moved") is True:
        out["moved"] = True
    if entry.get("adds") is True:
        out["adds"] = True
    return out


def get() -> dict[str, Any]:
    """The user's draft: ``{rev, updated_at, cells}`` (``rev`` 0 and no cells when none)."""
    with db.connect() as conn:
        return _read(conn)


def patch(base_rev: int, set_cells: Mapping[str, Any] | None = None,
          drop: Iterable[str] = ()) -> dict[str, Any]:
    """Apply per-cell edits: ``set_cells`` replaces those cells, ``drop`` removes those
    keys. Returns the whole draft plus ``conflict`` (another write landed since
    ``base_rev`` — the edits still applied; the caller should take the returned cells)."""
    set_cells = dict(set_cells or {})
    drop = list(drop)
    clean = {k: normalize(k, v) for k, v in set_cells.items()}
    if any(not isinstance(k, str) for k in drop):
        raise ValueError("drop lists cell keys")
    with db.connect() as conn:
        db.begin_user_write(conn)
        cur = _read(conn)
        cells = dict(cur["cells"])
        for k in drop:
            cells.pop(k, None)
        cells.update(clean)
        if len(cells) > MAX_CELLS:
            raise ValueError(f"the draft holds at most {MAX_CELLS:,} cells; save or discard some counts")
        if not set_cells and not drop:
            return {**cur, "conflict": base_rev != cur["rev"]}
        out = _write(conn, cur["rev"] + 1, cells)
    return {**out, "conflict": base_rev != cur["rev"]}


def clear() -> dict[str, Any]:
    """Discard every cell (the revision still goes up, so other tabs see the change)."""
    with db.connect() as conn:
        db.begin_user_write(conn)
        cur = _read(conn)
        if not cur["cells"]:
            return {**cur, "conflict": False}
        out = _write(conn, cur["rev"] + 1, {})
    return {**out, "conflict": False}


def drop_saved(changes: Iterable[Any]) -> None:
    """After a save: remove the cells it wrote, matched by what was saved —
    ``qty`` rows by the count, ``add`` rows by the copies added. A cell edited
    again since (a different number) stays for the next save. Never raises:
    the save already happened, and a left-over cell only comes back as moved."""
    try:
        by_key = {f"{c.scryfall_id}|{c.finish}": c for c in changes}
        if not by_key:
            return
        with db.connect() as conn:
            db.begin_user_write(conn)
            cur = _read(conn)
            cells = dict(cur["cells"])
            for k, c in by_key.items():
                e = cells.get(k)
                if e is None:
                    continue
                if getattr(c, "add", None) is not None:
                    if e.get("adds") and e["qty"] - e["was"] == c.add:
                        del cells[k]
                elif e["qty"] == c.qty:
                    del cells[k]
            if len(cells) != len(cur["cells"]):
                _write(conn, cur["rev"] + 1, cells)
    except Exception:   # noqa: BLE001 — see docstring
        import logging
        logging.getLogger(__name__).warning("could not drop saved cells from the checklist draft", exc_info=True)
