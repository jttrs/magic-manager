"""Cards of interest for a commander, by what its text does.

Thin driver over :func:`magic_manager.card_functions.commander_interest`: one
section per function the commander performs (**same** — more of what it does)
and per function linked to those by ``pairs_with`` in either direction
(**payoff** — pays off what it does; **enabler** — feeds what it does),
limited to the commander's colour identity and Commander-legal cards. Cards
that land in several sections are listed first.

Usage:
    uv run python scripts/function_commander.py "Squall, SeeD Mercenary" --per-function 10
    uv run python scripts/function_commander.py "Syr Konrad, the Grim" --type creature --mv-max 3

The corpus is the ``oracle_cards`` bulk file (fetched once a day and cached by
the Scryfall wrapper); ``--bulk PATH`` reads a local copy instead. Writes the
markdown + JSON to ``output/card-functions/reports/``.

Exit codes: 0 ok (also when the commander has no catalogued function); 2
unknown or ambiguous card; 3 the bulk file couldn't be fetched or read.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import function_common as fc  # noqa: E402
from magic_manager import card_functions as cf  # noqa: E402

RELATION_WORDS = {"same": "Same as the commander", "payoff": "Pays off what it does",
                  "enabler": "Feeds what it does"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("commander", metavar="COMMANDER", help="a card name (or a unique part of one)")
    ap.add_argument("--per-function", type=fc.count, default=15, metavar="N",
                    help="cards per section (0 = all)")
    ap.add_argument("--overlap", type=fc.count, default=25, metavar="N",
                    help="rows in the several-sections table")
    ap.add_argument("--mv-max", type=float, metavar="N", help="mana value at most N")
    ap.add_argument("--type", dest="type_contains", metavar="TEXT",
                    help="type line contains TEXT (e.g. creature)")
    ap.add_argument("--bulk", type=Path, help="a local oracle_cards bulk file")
    ap.add_argument("--json", action="store_true", help="emit JSON instead of markdown")
    a = ap.parse_args(argv)
    t = cf.load_tagged(a.bulk)
    cmd = cf.find_card(a.commander, t.cards)
    filters = cf.Filters(colors=frozenset(cmd.color_identity), commander_legal=True,
                         mv_max=a.mv_max, type_contains=a.type_contains)
    res = cf.commander_interest(cmd, t.tags, t.by_oid, t.catalog, filters=filters)
    lines = [f"## Cards of interest for {cmd.name}", ""]
    if not res.functions:
        lines.append(fc.no_function(t.catalog))
        data = {"commander": fc.card_json(cmd), "functions": [],
                "filters": fc.filters_json(filters), "overlap": [], "sections": []}
        fc.emit("commander", cmd.name, "\n".join(lines), data, a.json)
        return 0
    lines += [f"{fc.ci_str(cmd)} · {fc.filters_words(filters)}",
              "Functions: " + ", ".join(f"`{f}`" for f in res.functions), ""]
    top = res.overlap if a.overlap == 0 else res.overlap[:a.overlap]
    if top:
        lines += ["### In several sections", "",
                  "| # | Card | Functions | Type | EDHREC |", "|---|---|---|---|---|"]
        for i, (card, fns) in enumerate(top, 1):
            lines.append(f"| {i} | {fc.card_link(card)} | {', '.join(f'`{f}`' for f in fns)} | "
                         f"{fc.cell(card.type_line, 60)} | {fc.rank_cell(card)} |")
        lines.append("")
    for s in res.sections:
        fn = t.catalog.functions[s.function]
        lines += [f"### {fn.label} — `{s.function}`", "",
                  f"{RELATION_WORDS[s.relation]}: {len(s.hits)} cards · from "
                  + ", ".join(f"`{f}`" for f in s.because), ""]
        shown = s.hits if a.per_function == 0 else s.hits[:a.per_function]
        if shown:
            lines += ["| # | Card | Type | MV | EDHREC | Why |", "|---|---|---|---|---|---|"]
            for i, h in enumerate(shown, 1):
                lines.append(f"| {i} | {fc.card_link(h.card)} | {fc.cell(h.card.type_line, 60)} | "
                             f"{fc.mv_cell(h.card)} | {fc.rank_cell(h.card)} | "
                             f"{fc.cell(h.evidence[s.function].unit, 80)} |")
            lines.append("")
    data = {"commander": fc.card_json(cmd), "functions": list(res.functions),
            "filters": fc.filters_json(filters),
            "overlap": [{**fc.card_json(c), "functions": list(fns)} for c, fns in res.overlap],
            "sections": [{"function": s.function, "label": t.catalog.functions[s.function].label,
                          "relation": s.relation, "because": list(s.because),
                          "total": len(s.hits),
                          "cards": [{**fc.card_json(h.card),
                                     "evidence": fc.evidence_json(h.evidence[s.function])}
                                    for h in s.hits]} for s in res.sections]}
    fc.emit("commander", cmd.name, "\n".join(lines), data, a.json)
    return 0


if __name__ == "__main__":
    raise SystemExit(fc.run(main))
