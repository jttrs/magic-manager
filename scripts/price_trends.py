"""Price trend report for a basket of printings (a selector or one card).

Relays `magic_manager.price_trends.trend` + `render_markdown`: ONE markdown
block to stdout (relay verbatim); notes (e.g. "no history loaded") go to
stderr. Reads local price history only (`mm prices backfill` / `capture` load
it) — no network, no DB writes. `--xlsx` also writes the report JSON + XLSX to
output/price-trends/reports/ (paths printed to stderr).

Exit codes: 0 = rendered, 2 = bad selector / window / unknown card.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from magic_manager import exports, price_trends, selectors, util  # noqa: E402
from magic_manager.edhrec import slugify  # noqa: E402


def _write_artifacts(res, label: str) -> list[Path]:
    out_dir = util.output_dir("price-trends", "reports")
    stem = f"trend-{slugify(label) or 'basket'}-{res.start_day}-{res.end_day}"
    data = price_trends.as_dict(res)
    json_path = out_dir / f"{stem}.json"
    json_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    sheets = []
    groups = [res.total, *res.breakdown]
    sheets.append(exports.xlsx.SheetSpec(
        title="summary",
        headers=["group", "items", "priced", "start_usd", "end_usd", "change_usd", "change_pct", "median_pct",
                 "up", "down", "flat"],
        rows=[[g.key, g.items, g.priced, g.start_value, g.end_value, g.change_usd, g.change_pct, g.median_pct,
               g.up, g.down, g.flat] for g in groups],
        money_cols=(4, 5, 6)))
    mover_rows = [[kind, m.item.name, m.item.set_code, m.item.collector_number, m.item.finish, m.item.weight,
                   m.start, m.end, m.delta_usd, m.pct]
                  for kind, ms in (("faller", res.fallers), ("riser", res.risers)) for m in ms]
    sheets.append(exports.xlsx.SheetSpec(
        title="movers",
        headers=["kind", "name", "set", "cn", "finish", "weight", "start_usd", "end_usd", "delta_usd", "pct"],
        rows=mover_rows, money_cols=(7, 8, 9), text_cols=(4,)))
    sheets.append(exports.xlsx.SheetSpec(
        title="weekly", headers=["monday", "value_usd"], rows=[list(w) for w in res.weekly], money_cols=(2,)))
    xlsx_path = out_dir / f"{stem}.xlsx"
    exports.xlsx.write_workbook(xlsx_path, sheets)
    return [json_path, xlsx_path]


def main() -> int:
    ap = argparse.ArgumentParser(description="Price trend for a selector or one card.")
    ap.add_argument("selector", nargs="?", default=None, help="Selector DSL string.")
    ap.add_argument("--card", help="One card by name (all its local printings) instead of a SELECTOR.")
    ap.add_argument("--owned", action="store_true", help="Weight by copies you own.")
    ap.add_argument("--since", default="90d", help="<n>d|w|m|y, YYYY-MM-DD, or all (default 90d).")
    ap.add_argument("--until", default=None, help="Window end YYYY-MM-DD (default: newest loaded day).")
    ap.add_argument("--by", choices=["rarity", "set", "finish", "treatment"], default=None)
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--json", action="store_true", help="Print JSON instead of markdown.")
    ap.add_argument("--xlsx", action="store_true", help="Also write JSON + XLSX to output/price-trends/reports/.")
    args = ap.parse_args()
    if bool(args.selector) == bool(args.card):
        print("error: give exactly one of SELECTOR or --card", file=sys.stderr)
        return 2
    try:
        sel = price_trends.card_selector(args.card) if args.card else args.selector
        res = price_trends.trend(sel, owned=args.owned, since=args.since, until=args.until,
                                 by=args.by, top=args.top)
    except selectors.SelectorInputError as e:
        print(e.message, file=sys.stderr)
        return e.exit_code
    except (ValueError, LookupError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if args.card:
        res.title = args.card
    print(json.dumps(price_trends.as_dict(res)) if args.json else price_trends.render_markdown(res))
    for n in res.notes:
        print(n, file=sys.stderr)
    if args.xlsx:
        for p in _write_artifacts(res, args.card or args.selector):
            print(f"→ {p}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
