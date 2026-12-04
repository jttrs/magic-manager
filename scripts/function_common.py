"""Shared plumbing for the card-function use-case scripts
(``function_search`` / ``function_tag`` / ``function_similar`` /
``function_commander``): filter flags, exit-code mapping, JSON shapes,
markdown cells and the report writer. Not a script itself.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from magic_manager import card_functions as cf  # noqa: E402
from magic_manager import util  # noqa: E402

def no_function(catalog: cf.Catalog) -> str:
    """The line printed when a card has no catalogued function, naming the
    families the catalog covers (read from it, so it never goes stale)."""
    return f"No catalogued function (families: {', '.join(catalog.families)})."


def count(value: str) -> int:
    """argparse type: a row count, 0 or more (0 = all)."""
    n = int(value)
    if n < 0:
        raise argparse.ArgumentTypeError(f"must be 0 or more, got {n}")
    return n


def add_filter_args(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--ci", metavar="WUBRG",
                    help="colour identity within these colours (c = colorless)")
    ap.add_argument("--commander-legal", action="store_true",
                    help="only cards legal in Commander")
    ap.add_argument("--mv-max", type=float, metavar="N", help="mana value at most N")
    ap.add_argument("--type", dest="type_contains", metavar="TEXT",
                    help="type line contains TEXT (e.g. creature)")


def filters_from_args(a: argparse.Namespace) -> cf.Filters:
    return cf.Filters(
        colors=cf.parse_colors(a.ci) if a.ci is not None else None,
        commander_legal=a.commander_legal, mv_max=a.mv_max,
        type_contains=a.type_contains)


def run(main: Callable[[], int]) -> int:
    """Run ``main`` and map failures to exit codes: 2 bad invocation / catalog,
    3 the card corpus couldn't be read."""
    try:
        return main()
    except (LookupError, ValueError, cf.CatalogError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except cf.SOURCE_ERRORS as e:
        print(f"error: couldn't read the card corpus: {e}", file=sys.stderr)
        return cf.EXIT_SOURCE


def ci_str(card: cf.Card) -> str:
    return "".join(c for c in cf.COLORS if c in card.color_identity) or "C"


def card_json(card: cf.Card) -> dict:
    return {"name": card.name, "oracle_id": card.oracle_id, "type_line": card.type_line,
            "mv": card.mv, "color_identity": ci_str(card),
            "edhrec_rank": card.edhrec_rank, "commander_legal": card.commander_legal}


def evidence_json(e: cf.Evidence) -> dict:
    return {"function": e.function, "scope": e.scope, "unit": e.unit, "via": e.via}


def filters_json(f: cf.Filters) -> dict:
    return {"colors": None if f.colors is None else "".join(c for c in cf.COLORS if c in f.colors) or "C",
            "commander_legal": f.commander_legal, "mv_max": f.mv_max,
            "type_contains": f.type_contains}


def filters_words(f: cf.Filters) -> str:
    parts = []
    if f.colors is not None:
        parts.append("colour identity within " + ("".join(c for c in cf.COLORS if c in f.colors) or "colorless"))
    if f.commander_legal:
        parts.append("Commander-legal")
    if f.mv_max is not None:
        parts.append(f"mana value ≤ {f.mv_max:g}")
    if f.type_contains:
        parts.append(f"type contains “{f.type_contains}”")
    return " · ".join(parts) or "no filters"


def cell(text: str, limit: int = 140) -> str:
    s = re.sub(r"\s*\n\s*", " / ", text.strip()).replace("|", "\\|")
    return s if len(s) <= limit else s[:limit - 1].rstrip() + "…"


def scryfall_url(query: str) -> str:
    return "https://scryfall.com/search?q=" + urllib.parse.quote(query)


def card_link(card: cf.Card) -> str:
    # by oracle id: a name with quotes or slashes can't break the search
    return f"[{card.name}]({scryfall_url(f'oracleid:{card.oracle_id}')})"


def rank_cell(card: cf.Card) -> str:
    return f"#{card.edhrec_rank}" if card.edhrec_rank else "—"


def mv_cell(card: cf.Card) -> str:
    return f"{card.mv:g}"


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60].strip("-")


def write_report(kind: str, subject: str, markdown: str, data: dict) -> Path:
    out = util.output_dir("card-functions", "reports")
    base = f"{kind}-{slug(subject)}-{datetime.now():%Y-%m-%d-%H%M%S}"
    stem, n = base, 1
    while (out / f"{stem}.md").exists() or (out / f"{stem}.json").exists():
        n += 1
        stem = f"{base}-{n}"       # two runs in one second never overwrite
    md = out / f"{stem}.md"
    md.write_text(markdown if markdown.endswith("\n") else markdown + "\n", encoding="utf-8")
    (out / f"{stem}.json").write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return md


def emit(kind: str, subject: str, markdown: str, data: dict, as_json: bool) -> None:
    """Write both report files; print the markdown + the link, or just the JSON."""
    md = write_report(kind, subject, markdown, data)
    if as_json:
        json.dump(data, sys.stdout, indent=2, ensure_ascii=False)
        print()
    else:
        print(markdown)
        print(f"\nFull report: {md}")
