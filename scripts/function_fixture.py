"""Rebuild the offline test corpus for the card-function catalog.

Writes ``tests/fixtures/card_functions/corpus_sample.jsonl``: the real
``oracle_cards`` rows (trimmed to the fields the engine reads) of every golden
example in ``config/card_functions.toml`` (and every ignore's ``example``) plus the normalization-trap cards in
``TRAPS``. Run it after adding golden examples; the tests then stay offline.

Usage:
    uv run python scripts/function_fixture.py [--bulk PATH]

Exit codes: 0 written; 2 catalog error, or a named card is not in the bulk file;
3 the bulk file couldn't be fetched or read.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from magic_manager import card_functions as cf, scryfall  # noqa: E402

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
    "The Apprentice's Folly",          # Saga chapter "III — Sacrifice …" (not a keyword cost)
    "Ghouls' Night Out",               # text scope: a follow-up sentence returns "them"
    "Celebrate the Harvest",           # text scope: search, then "Put those cards onto …"
    "Mortician Beetle",                # a Tagger known miss from the [tagger_known_misses] table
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
    try:
        catalog = cf.load_catalog()
    except cf.CatalogError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    want = {n.lower() for f in catalog.functions.values() for n in (*f.must, *f.must_not)}
    want |= {r.example.lower() for fam in catalog.families.values() for r in fam.ignore}
    want |= {n.lower() for n in TRAPS}
    try:
        rows = _collect(a.bulk or scryfall.bulk_file("oracle_cards"), want)
    except cf.SOURCE_ERRORS as e:
        print(f"error: couldn't read the card corpus: {e}", file=sys.stderr)
        return cf.EXIT_SOURCE
    if want:
        print("error: not in the bulk file: " + "; ".join(sorted(want)), file=sys.stderr)
        return 2
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8") as f:
        for name in sorted(rows):
            f.write(json.dumps(rows[name], ensure_ascii=False, sort_keys=True) + "\n")
    print(f"wrote {len(rows)} cards to {OUT.relative_to(ROOT)}")
    return 0


def _collect(bulk: Path, want: set[str]) -> dict[str, dict]:
    """Trimmed rows for every wanted name (removed from ``want`` as found)."""
    rows: dict[str, dict] = {}
    for row in scryfall.iter_bulk(bulk):
        if "paper" not in (row.get("games") or ["paper"]):
            continue
        names = {row.get("name", "").lower(), *(f.get("name", "").lower()
                                                 for f in row.get("card_faces") or [])}
        hit = names & want
        if hit and cf.card_from_scryfall(row):
            rows.setdefault(row["name"], _trim(row))
            want -= hit
    return rows


if __name__ == "__main__":
    sys.exit(main())
