"""Collection *Edit counts* draft, kept per user on the server.

The draft is the web sheet's unsaved cells — one entry per ``"<scryfall_id>|<finish>"``
(the shape of ``DraftEntry`` in ``web/src/core/checklist.ts``). It lives under the
user's ``settings`` key :data:`SETTING_KEY` as ``{rev, updated_at, cells}``, so it
follows the user across browsers and devices; the browser keeps a copy as its
offline cache.

Writes are per-cell patches (``set`` / ``drop``) applied under the user file's write
lock: the last edit to a cell wins, and edits to different cells from two tabs or
devices merge. Each edit may carry the time it was made (``at``, ms since the epoch,
the browser's clock); the row keeps the newest time per cell (``at``) and per dropped
cell (``dropped``), and an edit older than the one stored for its cell is ignored — so
a request that arrives late (a timed-out PATCH the server still received, a slow tab)
never overwrites a newer value. An edit without a time always applies. ``rev`` goes up
on every write; a patch made from an older ``rev`` still applies and reports
``conflict`` so the client refetches.

Not collection data: kept out of undo (``undo.KEEP_SETTINGS``) and out of the
"profile holds data" test (``userfiles._PROFILE_ONLY_SETTINGS``), like the preferences.
"""
from __future__ import annotations

import json
import logging
import time
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from typing import Any

from . import db

__all__ = ["SETTING_KEY", "MAX_CELLS", "MAX_BYTES", "get", "patch", "clear", "drop_saved"]

_log = logging.getLogger(__name__)

SETTING_KEY = "collection.checklist_draft"
MAX_CELLS = 10_000
MAX_BYTES = 2_000_000
FINISHES = ("nonfoil", "foil")
MAX_COUNT = 9999   # MAX_CELL_COUNT in web/src/core/checklist.ts
MAX_AT = 2**53     # an edit time is a JS Date.now()
#: How long a dropped cell's time is kept to refuse an older late edit of it.
DROPPED_KEEP_MS = 7 * 24 * 3600 * 1000


def now_ms() -> int:
    """The server's clock in ms since the epoch — what edits are timed on."""
    return time.time_ns() // 1_000_000


def _empty() -> dict[str, Any]:
    return {"rev": 0, "updated_at": None, "cells": {}, "at": {}, "dropped": {}}


def _times(v: Any) -> dict[str, int]:
    if not isinstance(v, dict):
        return {}
    return {k: t for k, t in v.items()
            if isinstance(k, str) and isinstance(t, int) and not isinstance(t, bool) and 0 <= t <= MAX_AT}


def _read(conn) -> dict[str, Any]:
    data = db.user_setting_json(conn, SETTING_KEY)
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
    at = _times(data.get("at"))
    return {"rev": rev if isinstance(rev, int) and rev >= 0 else 0,
            "updated_at": data.get("updated_at") if isinstance(data.get("updated_at"), str) else None,
            "cells": out,
            "at": {k: t for k, t in at.items() if k in out},
            "dropped": {k: t for k, t in _times(data.get("dropped")).items() if k not in out}}


def _write(conn, rev: int, cells: dict[str, dict], at: Mapping[str, int] | None = None,
           dropped: Mapping[str, int] | None = None) -> dict[str, Any]:
    at = {k: t for k, t in (at or {}).items() if k in cells}
    dropped = {k: t for k, t in (dropped or {}).items() if k not in cells}
    if dropped:   # forget old drops: only a late edit from the last week needs refusing
        newest = max([*dropped.values(), *at.values()])
        dropped = dict(sorted(((k, t) for k, t in dropped.items() if t >= newest - DROPPED_KEEP_MS),
                              key=lambda kv: kv[1], reverse=True)[:MAX_CELLS])
    draft = {"rev": rev, "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
             "cells": cells, "at": at, "dropped": dropped}
    text = json.dumps(draft, sort_keys=True, separators=(",", ":"))
    if len(text.encode()) > MAX_BYTES:
        raise ValueError(f"the draft is too large to keep (over {MAX_BYTES // 1_000_000} MB); save or discard some counts")
    db.set_user_setting(conn, SETTING_KEY, text)
    return draft


def _int(v: Any, field: str, key: str) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or v < 0 or v > MAX_COUNT:
        raise ValueError(f"{key}: {field} must be a whole number from 0 to {MAX_COUNT}")
    return v


def normalize(key: str, entry: Any) -> dict[str, Any]:
    """One cell, checked and reduced to the fields the sheet keeps. The ONE server
    check of a cell (the API model only types it); ``readDraft`` applies the same rule
    in the browser, both pinned by ``tests/fixtures/checklist/draft_cells.json``.
    Raises ``ValueError``."""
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
    """The user's draft: ``{rev, updated_at, cells, at, dropped}`` (``rev`` 0 and no
    cells when none; ``at`` / ``dropped`` are the edit times, not sent to the browser)."""
    with db.connect() as conn:
        return _read(conn)


def patch(base_rev: int, set_cells: Mapping[str, Any] | None = None,
          drop: Iterable[str] = (), at: Mapping[str, int] | None = None) -> dict[str, Any]:
    """Apply per-cell edits: ``set_cells`` replaces those cells, ``drop`` removes those
    keys. ``at`` = when each edit was made (ms; optional per key): an edit older than
    the time stored for its cell — set or dropped — is ignored, so the newest edit of a
    cell wins whatever order requests arrive in (equal times apply: a re-send is the
    same edit). Returns the whole draft plus ``conflict`` (another write landed since
    ``base_rev`` — the edits still applied; the caller should take the returned cells)."""
    set_cells = dict(set_cells or {})
    drop = list(drop)
    clean = {k: normalize(k, v) for k, v in set_cells.items()}
    if any(not isinstance(k, str) for k in drop):
        raise ValueError("drop lists cell keys")
    times = dict(at or {})
    if _times(times) != times:
        raise ValueError(f"at: edit times are whole milliseconds from 0 to {MAX_AT}")
    # No edit is made after now: a later time came from a device clock running fast
    # (stored before edits were timed on the server's clock, or an old page still open),
    # and would otherwise make the newer edits of its cell lose until real time caught up.
    now = now_ms()
    times = {k: min(t, now) for k, t in times.items()}
    with db.connect() as conn:
        db.begin_user_write(conn)
        cur = _read(conn)
        cells = dict(cur["cells"])
        cell_at = {k: min(t, now) for k, t in cur["at"].items()}
        dropped = {k: min(t, now) for k, t in cur["dropped"].items()}

        def older(k: str) -> bool:   # an edit made before the stored one for this cell
            t = times.get(k)
            return t is not None and max(cell_at.get(k, -1), dropped.get(k, -1)) > t

        changed = False
        for k in drop:
            if older(k):
                continue
            changed = True
            cells.pop(k, None)
            cell_at.pop(k, None)
            if k in times:
                dropped[k] = times[k]
        for k, v in clean.items():
            if older(k):
                continue
            changed = True
            cells[k] = v
            dropped.pop(k, None)
            if k in times:
                cell_at[k] = times[k]
            else:
                cell_at.pop(k, None)
        if len(cells) > MAX_CELLS:
            raise ValueError(f"the draft holds at most {MAX_CELLS:,} cells; save or discard some counts")
        if not changed:
            return {**cur, "conflict": base_rev != cur["rev"]}
        out = _write(conn, cur["rev"] + 1, cells, cell_at, dropped)
    return {**out, "conflict": base_rev != cur["rev"]}


def _gone(cur: dict[str, Any], keys: Iterable[str]) -> dict[str, int]:
    """The dropped-times after removing ``keys`` from the draft: each timed cell is kept
    as dropped just after its own edit, so a late re-send of that same edit can't bring
    it back while a newer edit of the cell still applies."""
    dropped = dict(cur["dropped"])
    for k in keys:
        if k in cur["at"]:
            dropped[k] = cur["at"][k] + 1
    return dropped


def clear() -> dict[str, Any]:
    """Discard every cell (the revision still goes up, so other tabs see the change)."""
    with db.connect() as conn:
        db.begin_user_write(conn)
        cur = _read(conn)
        if not cur["cells"]:
            return {**cur, "conflict": False}
        out = _write(conn, cur["rev"] + 1, {}, {}, _gone(cur, cur["cells"]))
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
                saved = [k for k in cur["cells"] if k not in cells]
                _write(conn, cur["rev"] + 1, cells, cur["at"], _gone(cur, saved))
    except Exception:   # noqa: BLE001 — see docstring
        _log.warning("could not drop saved cells from the checklist draft", exc_info=True)
