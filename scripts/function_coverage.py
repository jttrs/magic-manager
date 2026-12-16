"""Check the card-function catalog against the real corpus.

Thin driver over :func:`magic_manager.card_functions.coverage`. For every
function in ``config/card_functions.toml`` (or the ``--family`` ones) it
reports:

* hits — cards the function tags;
* golden examples — every ``must`` card tagged, no ``must_not`` card tagged;
* Tagger cross-check — cards Scryfall's Tagger puts under the function's
  slugs that the function misses (each must be fixed or listed in
  ``tagger_known_misses`` with a reason), and how many it catches that Tagger
  doesn't;
* a seeded random sample of hits with the clause that earned each (precision);
* tags earned only on wording a family ``ignore`` also describes that the drift
  baseline hasn't signed off — each is a leak (fix the rule) or an intended
  overlap; listed here, and ``function_drift.py`` fails until it is signed off;
* with ``--scryfall``: parity — the function's Scryfall query must return
  every card the local matchers tag (``missing from query`` must be zero);

and per family the probe hits no rule explains (UNEXPLAINED shapes — new or
unhandled wording) and every ignore whose ``example`` no longer needs it. The full report is written to
``output/card-functions/reports/coverage-<ts>.md``; a summary goes to stdout.

Usage:
    uv run python scripts/function_coverage.py
    uv run python scripts/function_coverage.py --family sacrifice --scryfall

Exit codes: 0 clean; 1 something needs attention (failed golden example,
unexplained Tagger miss, unknown Tagger slug, an ignore its example doesn't need, unexplained probe shape, query
recall gap, a query term Scryfall ignored); 2 bad invocation or catalog error; 3 a data source couldn't be
read (Scryfall unreachable, missing or unreadable bulk file) — nothing checked.
"""
from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from magic_manager import card_functions as cf, util  # noqa: E402


def _cell(s: str) -> str:
    return s.replace("|", "/").replace("\n", " ")


def render(cov: cf.Coverage) -> str:
    out = ["# Card-function coverage", "",
           f"{cov.cards} cards · {'clean' if cov.clean else 'needs attention'}", "",
           "| Function | Hits | Golden | Tagger missed | Tagger explained | Extra vs Tagger "
           "| On ignored wording | Query gap |",
           "|---|---|---|---|---|---|---|---|"]
    for f in cov.functions:
        golden = "ok" if not (f.must_failed or f.must_not_failed or f.unknown_examples) else "FAIL"
        gap = "—" if f.parity is None else str(len(f.parity.missing_from_query)) + (
            f" + {len(f.parity.ignored_terms)} ignored term" if f.parity.ignored_terms else "")
        tag = "—" if not f.function.tagger else str(len(f.tagger_missed)) + (
            f" + {len(f.tagger_unknown)} unknown slug" if f.tagger_unknown else "")
        out.append(f"| `{f.function.id}` | {f.hits} | {golden} | {tag} | "
                   f"{f.tagger_explained if f.function.tagger else '—'} | "
                   f"{f.tagger_extra if f.function.tagger else '—'} | {len(f.on_ignored)} "
                   f"(+{f.overlaps_accepted} signed off) | {gap} |")
    out.append("")
    for fam in cov.families:
        st = " · ".join(f"{k} {v}" for k, v in fam.status.items())
        out += [f"## Family `{fam.family.id}` — probe `{fam.family.probe.pattern}`", "",
                f"{fam.probe_hits} sentences hit: {st}", ""]
        if fam.unexplained:
            out += ["### Unexplained shapes", "", "| # | Shape | Example |", "|---|---|---|"]
            for s in fam.unexplained:
                c, t = s.examples[0]
                out.append(f"| {s.status['unexplained']} | `{_cell(s.shape)}` | **{c}**: {_cell(t)} |")
            out.append("")
        if fam.bad_ignores:
            out += ["### Ignores whose example doesn't need them", "",
                    "The card isn't in the corpus, or another rule explains it: pick another "
                    "example, or delete the ignore.", ""]
            out += [f"- {_cell(ex)}: {_cell(r)}" for r, ex in fam.bad_ignores] + [""]
    for f in cov.functions:
        fn = f.function
        out += [f"## `{fn.id}` — {fn.label}", "", fn.about, "", f"Hits: {f.hits}", ""]
        for label, names in (("Golden `must` NOT tagged", f.must_failed),
                             ("Golden `must_not` tagged", f.must_not_failed),
                             ("Golden examples not in the corpus", f.unknown_examples),
                             ("Tagger-tagged, missed, unexplained", f.tagger_missed),
                             ("Tagger slugs not found (renamed or removed?)", f.tagger_unknown),
                             ("Tagger-tagged, missed, explained only by a family ignore "
                              "(check its wording isn't outside the probe)", f.tagger_ignored)):
            if names:
                out += [f"**{label}** ({len(names)}): " + "; ".join(names), ""]
        if f.on_ignored:
            out += [f"**Tagged only on wording a family ignore describes** ({len(f.on_ignored)}) "
                    "— a leak (fix the rule) or an intended overlap:", "",
                    "| Card | Matched | Ignore |", "|---|---|---|"]
            out += [f"| {_cell(c)} | {_cell(p[:160])} | {_cell(r)} |" for c, p, r in f.on_ignored]
            out.append("")
        if f.parity:
            p = f.parity
            out += ["Scryfall (each line one search; results unioned):", "",
                    *(f"- `{_cell(q)}`" for q in p.query.splitlines()), "",
                    f"Query {p.query_total} · local {p.local_total} · "
                    f"missing from query {len(p.missing_from_query)} · query-only {p.query_only}", ""]
            if p.ignored_terms:
                out += ["**Terms Scryfall ignored (matched every card — simplify or split):** "
                        + "; ".join(f"`{_cell(t)}`" for t in p.ignored_terms), ""]
            if p.missing_from_query:
                out += ["**Missing from the query:** " + "; ".join(p.missing_from_query), ""]
            if p.query_only_sample:
                out += ["Query-only sample: " + "; ".join(p.query_only_sample), ""]
        if f.sample:
            out += ["| Sample | Evidence |", "|---|---|"]
            out += [f"| {_cell(c)} | {_cell(u)} |" for c, u in f.sample]
            out.append("")
    return "\n".join(out)


def _signed_off() -> dict[str, list[str]]:
    try:
        return cf.read_baseline()["overlaps"]
    except LookupError:
        return {}           # none, or an older format: every overlap is listed


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--family", action="append", help="limit to a family (repeatable)")
    ap.add_argument("--scryfall", action="store_true",
                    help="also run each function's Scryfall query (parity; network, rate-limited)")
    ap.add_argument("--sample", type=int, default=8, help="precision sample size per function")
    ap.add_argument("--bulk", type=Path, help="a local oracle_cards bulk file")
    ap.add_argument("--tags", type=Path, help="a local oracle_tags bulk file")
    ap.add_argument("--no-tagger", action="store_true", help="skip the Tagger cross-check")
    a = ap.parse_args(argv)
    try:
        catalog = cf.load_catalog()
        cards = cf.corpus(a.bulk)
        slugs = set() if a.no_tagger else {s for f in catalog.functions.values() for s in f.tagger}
        tagger = cf.tagger_index(slugs, a.tags) if slugs else None
        cov = cf.coverage(cards, catalog, families=a.family, tagger=tagger, sample=a.sample,
                          scryfall_parity=a.scryfall, accepted=_signed_off())
    except (cf.CatalogError, LookupError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except cf.SOURCE_ERRORS as e:
        print(f"error: couldn't read a data source: {e}", file=sys.stderr)
        return cf.EXIT_SOURCE
    report = render(cov)
    path = util.output_dir("card-functions", "reports") / (
        f"coverage-{datetime.now(UTC).strftime('%Y-%m-%d-%H%M%S')}.md")
    path.write_text(report + "\n", encoding="utf-8")
    print("\n".join(report.split("\n\n## ")[0].split("\n")))
    print(f"\nFull report: {path}")
    return 0 if cov.clean else 1


if __name__ == "__main__":
    sys.exit(main())
