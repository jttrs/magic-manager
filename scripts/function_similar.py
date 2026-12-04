"""Cards that do the same things as a card.

Thin driver over :func:`magic_manager.card_functions.similar`: every card whose
catalogued functions overlap the target's, ranked by weighted Jaccard (a
function the card's own text earns counts 1.0, one it only inherits from a
group or an ``implies`` counts 0.5), then most played. ``Shares`` = the
target's direct functions the card also has; ``Lacks`` = those it doesn't.

Usage:
    uv run python scripts/function_similar.py "Viscera Seer" --limit 15
    uv run python scripts/function_similar.py "Syr Konrad, the Grim" --ci b --type creature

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
    fc.add_filter_args(ap)
    ap.add_argument("--min-score", type=float, default=0.0, metavar="F",
                    help="drop cards scoring below F (0–1)")
    ap.add_argument("--limit", type=fc.count, default=25, help="rows to list (0 = all)")
    ap.add_argument("--bulk", type=Path, help="a local oracle_cards bulk file")
    ap.add_argument("--json", action="store_true", help="emit JSON instead of markdown")
    a = ap.parse_args(argv)
    filters = fc.filters_from_args(a)
    t = cf.load_tagged(a.bulk)
    card = cf.find_card(a.card, t.cards)
    own = cf.tag(card, t.catalog)
    direct = sorted(f for f, e in own.items() if not e.via)
    sims = cf.similar(card, t.tags, t.by_oid, t.catalog, filters, min_score=a.min_score)
    shown = sims if a.limit == 0 else sims[:a.limit]
    lines = [f"## Cards like {card.name}", ""]
    if not own:
        lines.append(fc.no_function(t.catalog))
    else:
        lines += ["Functions: " + ", ".join(f"`{f}`" for f in direct),
                  f"Filters: {fc.filters_words(filters)}",
                  f"{len(sims)} cards" + (f" (showing first {len(shown)})" if len(shown) < len(sims) else ""),
                  "", "| # | Card | Score | Shares | Lacks | Type | CI | EDHREC |",
                  "|---|---|---|---|---|---|---|---|"]
        for i, s in enumerate(shown, 1):
            lines.append(f"| {i} | {fc.card_link(s.card)} | {s.score:.2f} | "
                         f"{', '.join(s.shared)} | {', '.join(s.only_target)} | "
                         f"{fc.cell(s.card.type_line, 60)} | {fc.ci_str(s.card)} | "
                         f"{fc.rank_cell(s.card)} |")
    data = {"card": fc.card_json(card), "functions": direct,
            "filters": fc.filters_json(filters), "total": len(sims),
            "similar": [{**fc.card_json(s.card), "score": s.score, "shared": list(s.shared),
                         "only_target": list(s.only_target)} for s in sims]}
    fc.emit("similar", card.name, "\n".join(lines), data, a.json)
    return 0


if __name__ == "__main__":
    raise SystemExit(fc.run(main))
