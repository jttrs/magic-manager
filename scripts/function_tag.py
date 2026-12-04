"""What does a card do?

Thin driver over :func:`magic_manager.card_functions.tag`: every catalogued
function the card performs, each with the clause or sentence that earned it
(direct), plus the groups and implied functions it inherits.

Usage:
    uv run python scripts/function_tag.py "Tergrid, God of Fright"
    uv run python scripts/function_tag.py "Viscera Seer" --json

The corpus is the ``oracle_cards`` bulk file (fetched once a day and cached by
the Scryfall wrapper); ``--bulk PATH`` reads a local copy instead. Writes the
markdown + JSON to ``output/card-functions/reports/``.

Exit codes: 0 ok (also when the card has no catalogued function); 2 unknown or
ambiguous card; 3 the bulk file couldn't be fetched or read.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import function_common as fc  # noqa: E402
from magic_manager import card_functions as cf  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("card", metavar="CARD", help="a card name (or a unique part of one)")
    ap.add_argument("--bulk", type=Path, help="a local oracle_cards bulk file")
    ap.add_argument("--json", action="store_true", help="emit JSON instead of markdown")
    a = ap.parse_args(argv)
    t = cf.load_tagged(a.bulk)
    card = cf.find_card(a.card, t.cards)
    tags = cf.tag(card, t.catalog)
    lines = [f"## {card.name}", "",
             f"{card.type_line} · {fc.ci_str(card)} · MV {fc.mv_cell(card)} · EDHREC {fc.rank_cell(card)}",
             ""]
    ordered = sorted(tags.values(), key=lambda e: (bool(e.via), e.function))
    if not ordered:
        lines.append(fc.no_function(t.catalog))
    else:
        lines += ["| Function | Label | Role | How | Evidence |", "|---|---|---|---|---|"]
        for e in ordered:
            fn = t.catalog.functions[e.function]
            how = f"via `{e.via}`" if e.via else "own text"
            lines.append(f"| `{e.function}` | {fc.cell(fn.label)} | {fn.role} | {how} | "
                         f"{fc.cell(e.unit)} |")
    data = {"card": fc.card_json(card),
            "functions": [{"id": e.function, "label": t.catalog.functions[e.function].label,
                           "role": t.catalog.functions[e.function].role,
                           "via": e.via, "scope": e.scope, "unit": e.unit} for e in ordered]}
    fc.emit("tag", card.name, "\n".join(lines), data, a.json)
    return 0


if __name__ == "__main__":
    raise SystemExit(fc.run(main))
