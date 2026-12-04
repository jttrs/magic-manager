"""Find cards by what their text does.

Thin driver over :func:`magic_manager.card_functions.search`: every card in the
``oracle_cards`` corpus tagged with ALL of the named functions (or ANY with
``--any``), filtered by colour identity / Commander legality / mana value /
type, most played (EDHREC rank) first. ``--scryfall`` adds each function's
Scryfall search terms, ``--list`` prints the catalog with the ids to use.
A group id (``dies.trigger``) matches every card with any function below it.

Usage:
    uv run python scripts/function_search.py --list
    uv run python scripts/function_search.py dies.trigger.opponent --ci b --limit 20
    uv run python scripts/function_search.py sacrifice.outlet land.landfall.yours --any --scryfall

The corpus is the ``oracle_cards`` bulk file (fetched once a day and cached by
the Scryfall wrapper); ``--bulk PATH`` reads a local copy instead. Writes the
markdown + JSON to ``output/card-functions/reports/``.

Exit codes: 0 ok; 2 bad invocation (unknown function, no functions and no
--list); 3 the bulk file couldn't be fetched or read.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import function_common as fc  # noqa: E402
from magic_manager import card_functions as cf  # noqa: E402


def _list(a: argparse.Namespace) -> int:
    tagged = cf.load_tagged(a.bulk)
    counts = {f: 0 for f in tagged.catalog.functions}
    for tags in tagged.tags.values():
        for f in tags:
            counts[f] += 1
    rows = []
    lines = ["## Card functions", "", f"{len(tagged.catalog.functions)} functions · "
             f"{len(tagged.cards)} cards", ""]
    for fam in tagged.catalog.families.values():
        lines += [f"### {fam.label} — `{fam.id}`", "",
                  "| Function | Role | Label | Cards tagged |", "|---|---|---|---|"]
        for fn in tagged.catalog.in_family(fam.id):
            lines.append(f"| `{fn.id}` | {fn.role} | {fc.cell(fn.label)} | {counts[fn.id]} |")
            rows.append({"id": fn.id, "family": fam.id, "role": fn.role,
                         "label": fn.label, "cards": counts[fn.id]})
        lines.append("")
    fc.emit("list", "catalog", "\n".join(lines), {"functions": rows}, a.json)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("functions", nargs="*", metavar="FUNCTION",
                    help="function ids (see --list); a group id covers its members")
    ap.add_argument("--any", action="store_true",
                    help="cards with ANY listed function (default: ALL)")
    fc.add_filter_args(ap)
    ap.add_argument("--limit", type=fc.count, default=50, help="rows to list (0 = all)")
    ap.add_argument("--scryfall", action="store_true",
                    help="add each function's Scryfall search terms")
    ap.add_argument("--list", action="store_true", help="list the catalog's functions")
    ap.add_argument("--bulk", type=Path, help="a local oracle_cards bulk file")
    ap.add_argument("--json", action="store_true", help="emit JSON instead of markdown")
    a = ap.parse_args(argv)
    if a.list:
        return _list(a)
    if not a.functions:
        print("error: name at least one function (or --list to see them)", file=sys.stderr)
        return 2
    filters = fc.filters_from_args(a)
    t = cf.load_tagged(a.bulk)
    ids = cf.resolve_functions(a.functions, t.catalog)
    hits = cf.search(ids, t.tags, t.by_oid, filters, match_all=not a.any)
    labels = [t.catalog.functions[f].label for f in ids]
    joiner = " or " if a.any else " and "
    shown = hits if a.limit == 0 else hits[:a.limit]
    lines = [f"## Cards by function: {joiner.join(labels)}", "",
             "Functions: " + ", ".join(f"`{f}`" for f in ids)
             + f" · {'any' if a.any else 'all'} of them",
             f"Filters: {fc.filters_words(filters)}",
             f"{len(hits)} cards" + (f" (showing first {len(shown)})" if len(shown) < len(hits) else ""),
             "", "| # | Card | Type | MV | CI | EDHREC | Why |", "|---|---|---|---|---|---|---|"]
    for i, h in enumerate(shown, 1):
        why = "; ".join(f"`{f}`: {fc.cell(e.unit, 80)}" for f, e in h.evidence.items())
        lines.append(f"| {i} | {fc.card_link(h.card)} | {fc.cell(h.card.type_line, 60)} | "
                     f"{fc.mv_cell(h.card)} | {fc.ci_str(h.card)} | {fc.rank_cell(h.card)} | {why} |")
    if a.scryfall:
        for f in ids:
            lines += ["", f"### Scryfall: `{f}`", ""]
            for q in cf.scryfall_queries(t.catalog.functions[f]):
                lines += [f"`{q}`", "", f"[Open on Scryfall]({fc.scryfall_url(q)})", ""]
    data = {"functions": ids, "match": "any" if a.any else "all",
            "filters": fc.filters_json(filters), "total": len(hits),
            "cards": [{**fc.card_json(h.card),
                       "evidence": [fc.evidence_json(e) for e in h.evidence.values()]}
                      for h in hits]}
    fc.emit("search", " ".join(ids), "\n".join(lines), data, a.json)
    return 0


if __name__ == "__main__":
    raise SystemExit(fc.run(main))
