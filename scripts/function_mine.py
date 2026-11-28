"""Mine the real wording behind a card function from Scryfall's card corpus.

Thin driver over :func:`magic_manager.card_functions.mine` / ``mine_probe``.
Every sentence the probe hits (a family's ``probe`` from
``config/card_functions.toml``, or an ad-hoc ``--probe`` regex) is reduced to
its wording SHAPE — the trigger condition plus the piece holding the hit, with
numbers, mana, object words and names folded — and the shapes are listed most
common first with an example card. With ``--family`` each shape also shows
what explains it: a function rule (matched), an exclude, a family ignore, or
nothing (unexplained — the review queue). This is step one of authoring or
extending a function (docs/card-functions.md § Method).

Usage:
    uv run python scripts/function_mine.py --family sacrifice --status unexplained
    uv run python scripts/function_mine.py --probe 'leaves? (your|a) graveyard' --limit 40
    uv run python scripts/function_mine.py --family sacrifice --json > shapes.json

The corpus is the ``oracle_cards`` bulk file (fetched once a day and cached by
the Scryfall wrapper); ``--bulk PATH`` reads a local copy instead.

Exit codes: 0 ok; 2 bad invocation (unknown family, bad regex, catalog error);
3 the bulk file couldn't be fetched or read.
"""
from __future__ import annotations

import argparse
import collections
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from magic_manager import card_functions as cf  # noqa: E402

STATUSES = ("matched", "excluded", "ignored", "unexplained")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--family", help="a catalog family id (e.g. sacrifice)")
    src.add_argument("--probe", help="an ad-hoc regex (case-insensitive)")
    ap.add_argument("--status", choices=STATUSES,
                    help="only shapes with at least one sentence in this status (--family only)")
    ap.add_argument("--limit", type=int, default=60, help="shapes to list (0 = all)")
    ap.add_argument("--examples", type=int, default=1, help="example cards per shape")
    ap.add_argument("--bulk", type=Path, help="a local oracle_cards bulk file")
    ap.add_argument("--json", action="store_true", help="emit JSON instead of a table")
    a = ap.parse_args(argv)
    if a.status and not a.family:
        ap.error("--status needs --family")
    try:
        catalog = cf.load_catalog()
        if a.family and a.family not in catalog.families:
            raise LookupError(f"no card-function family {a.family!r} "
                              f"(have: {', '.join(catalog.families)})")
        cards = cf.corpus(a.bulk)
        shapes = (cf.mine(cards, catalog, a.family, examples=a.examples) if a.family
                  else cf.mine_probe(cards, a.probe, examples=a.examples))
    except (cf.CatalogError, LookupError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except cf.SOURCE_ERRORS as e:
        print(f"error: couldn't read the card corpus: {e}", file=sys.stderr)
        return cf.EXIT_SOURCE
    total = sum(s.count for s in shapes)
    status = sum((s.status for s in shapes), start=collections.Counter())
    if a.status:
        shapes = [s for s in shapes if s.status.get(a.status)]
    shown = shapes if a.limit == 0 else shapes[:a.limit]
    if a.json:
        json.dump({"cards": len(cards), "sentences": total, "status": dict(status),
                   "shapes": [{"shape": s.shape, "count": s.count, "status": dict(s.status),
                               "examples": [{"card": c, "sentence": t} for c, t in s.examples]}
                              for s in shown]},
                  sys.stdout, indent=2, ensure_ascii=False)
        print()
        return 0
    what = f"family `{a.family}`" if a.family else f"probe `{a.probe}`"
    print(f"## Wording mined for {what}\n")
    print(f"{len(cards)} cards · {total} sentences hit · {len(shapes)} shapes"
          + (f" with `{a.status}`" if a.status else ""))
    if status:
        print("Status: " + " · ".join(f"{k} {status[k]}" for k in STATUSES if status[k]))
    print()
    cols = "| # | Status | Shape | Example |" if a.family else "| # | Shape | Example |"
    print(cols)
    print("|---|---|---|---|" if a.family else "|---|---|---|")
    for s in shown:
        ex = "<br>".join(f"**{c}**: {t}" for c, t in s.examples).replace("|", "/")
        st = ", ".join(f"{k} {v}" for k, v in s.status.items())
        shp = s.shape.replace("|", "/")
        print(f"| {s.count} | {st} | `{shp}` | {ex} |" if a.family
              else f"| {s.count} | `{shp}` | {ex} |")
    if len(shapes) > len(shown):
        print(f"\n…{len(shapes) - len(shown)} more shapes (--limit 0 lists all)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
