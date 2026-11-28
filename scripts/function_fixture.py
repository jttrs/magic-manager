"""Rebuild the offline test corpus for the card-function catalog.

Writes ``tests/fixtures/card_functions/corpus_sample.jsonl``: the real
``oracle_cards`` rows (trimmed to the fields the engine reads) of every golden
example in ``config/card_functions.toml`` plus the normalization-trap cards in
``TRAPS``. Run it after adding golden examples; the tests then stay offline.

Usage:
    uv run python scripts/function_fixture.py [--bulk PATH]

Exit codes: 0 written; 2 a named card is not in the bulk file.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from magic_manager import card_functions as cf  # noqa: E402

OUT = ROOT / "tests" / "fixtures" / "card_functions" / "corpus_sample.jsonl"

# Cards whose text exercises a normalization rule (tests/test_card_functions.py).
TRAPS = (
    "Syr Konrad, the Grim",            # ", or" chain kept in one trigger clause
    "Old-Growth Troll",                # single-quoted ability inside a quoted one
    "Moonstone Eulogist",              # reminder text mentions sacrifice
    "Squall, SeeD Mercenary",          # short-name CARDNAME
    "Bat Colony",                      # plain normal-layout card
    "Bala Ged Recovery // Bala Ged Sanctuary",   # modal DFC: face text only
    "Mijo, the Bull",                  # nested double quotes in Scryfall text
    "Prized Amalgam",                  # "enters the battlefield" folding target
)
KEEP = ("object", "oracle_id", "name", "layout", "oracle_text", "type_line", "keywords",
        "color_identity", "cmc", "games", "edhrec_rank")


def _trim(row: dict) -> dict:
    out = {k: row[k] for k in KEEP if k in row}
    out["legalities"] = {"commander": (row.get("legalities") or {}).get("commander")}
    out["prices"] = {"usd": (row.get("prices") or {}).get("usd")}
    if row.get("card_faces"):
        out["card_faces"] = [{k: f.get(k) for k in ("name", "oracle_text", "type_line", "oracle_id")
                              if k in f} for f in row["card_faces"]]
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--bulk", type=Path, help="a local oracle_cards bulk file")
    a = ap.parse_args(argv)
    catalog = cf.load_catalog()
    want = {n.lower() for f in catalog.functions.values() for n in (*f.must, *f.must_not)}
    want |= {n.lower() for n in TRAPS}
    if a.bulk is None:
        from magic_manager import scryfall
        a.bulk = scryfall.bulk_file("oracle_cards")
    rows = {}
    for row in cf._rows(a.bulk):
        if "paper" not in (row.get("games") or ["paper"]):
            continue
        names = {row.get("name", "").lower(), *(f.get("name", "").lower()
                                                 for f in row.get("card_faces") or [])}
        hit = names & want
        if hit and cf.card_from_scryfall(row):
            rows.setdefault(row["name"], _trim(row))
            want -= hit
    if want:
        print("error: not in the bulk file: " + "; ".join(sorted(want)), file=sys.stderr)
        return 2
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8") as f:
        for name in sorted(rows):
            f.write(json.dumps(rows[name], ensure_ascii=False, sort_keys=True) + "\n")
    print(f"wrote {len(rows)} cards to {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
