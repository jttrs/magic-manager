"""Compare today's card data with the committed card-function baseline.

Thin driver over :func:`magic_manager.card_functions.drift`: reads the
``oracle_cards`` corpus, tags it with the catalog and lists what changed since
the baseline (``reference/card-functions/baseline.json.gz``) — new cards (a new
set), errata (text changed), retagged cards (same text, different functions),
cards gone from the corpus, unexplained wording shapes the baseline never saw,
and unsigned overlaps (a card tagged only on wording a family ``ignore``
describes: a leak until someone reads it). After a reviewed run, ``--update-baseline`` rewrites the baseline.

Usage:
    uv run python scripts/function_drift.py
    uv run python scripts/function_drift.py --limit 0 --json
    uv run python scripts/function_drift.py --update-baseline

The corpus is the ``oracle_cards`` bulk file (fetched once a day and cached by
the Scryfall wrapper); ``--bulk PATH`` reads a local copy instead. Writes the
markdown + JSON to ``output/card-functions/reports/``.

Exit codes: 0 no drift (or baseline written); 1 drift to review; 2 bad
invocation or no/old baseline; 3 the bulk file couldn't be fetched or read.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import function_common as fc  # noqa: E402
from magic_manager import card_functions as cf  # noqa: E402
from magic_manager import scryfall  # noqa: E402


def _fns(ids: tuple[str, ...]) -> str:
    return ", ".join(f"`{f}`" for f in ids) or "—"


def _more(shown: int, total: int) -> list[str]:
    return [f"… {total - shown} more in the JSON report", ""] if shown < total else []


def _changes(title: str, rows: list[cf.CardChange], limit: int, note: str = "") -> list[str]:
    lines = [f"### {title} ({len(rows)})", ""]
    if note:
        lines += [note, ""]
    lines += ["| Card | Before | Now |", "|---|---|---|"]
    shown = rows if limit == 0 else rows[:limit]
    for r in shown:
        lines.append(f"| {fc.card_link(r.card)} | {_fns(r.before)} | {_fns(r.after)} |")
    return lines + [""] + _more(len(shown), len(rows))


def _change_json(r: cf.CardChange) -> dict:
    return {"name": r.card.name, "oracle_id": r.card.oracle_id,
            "before": list(r.before), "after": list(r.after)}


def render(d: cf.Drift, limit: int) -> str:
    lines = ["## Card-function drift", "",
             f"Baseline: {d.source_before or '?'} → now: {d.source_after or '?'}",
             "Catalog: " + ("changed since the baseline" if d.catalog_changed else "unchanged"), ""]
    if not d.needs_review:
        lines.append("No drift: every tracked card, tag and wording shape matches the baseline.")
    if d.new_cards:
        lines += [f"### New cards ({len(d.new_cards)})", ""]
        if any(not c.after for c in d.new_cards):
            lines += ["Untagged cards (—) hit a family probe — see New wording below.", ""]
        lines += ["| Card | Functions | Type |", "|---|---|---|"]
        shown = d.new_cards if limit == 0 else d.new_cards[:limit]
        for r in shown:
            lines.append(f"| {fc.card_link(r.card)} | {_fns(r.after)} | {fc.cell(r.card.type_line, 60)} |")
        lines += [""] + _more(len(shown), len(d.new_cards))
    if d.errata:
        lines += _changes("Errata — text changed", d.errata, limit)
    if d.retagged:
        lines += _changes("Retagged — same text, different functions", d.retagged, limit,
                          "Expected after a catalog edit; otherwise a normalizer change.")
    if d.gone:
        lines += [f"### Gone from the corpus ({len(d.gone)})", ""]
        shown = d.gone if limit == 0 else d.gone[:limit]
        lines += [f"- {n}" for n in shown] + [""] + _more(len(shown), len(d.gone))
    for fam, shapes in d.new_shapes.items():
        if not shapes:
            continue
        lines += [f"### New wording (unexplained, never seen) — {fam} ({len(shapes)})", "",
                  "| Shape | Count | Example |", "|---|---|---|"]
        shown = shapes if limit == 0 else shapes[:limit]
        for s in shown:
            ex = f"{s.examples[0][0]}: {s.examples[0][1]}" if s.examples else "—"
            lines.append(f"| {fc.cell(s.shape, 100)} | {s.count} | {fc.cell(ex, 160)} |")
        lines += [""] + _more(len(shown), len(shapes))
    if d.new_overlaps:
        lines += [f"### Tagged on ignored wording, not signed off ({len(d.new_overlaps)})", "",
                  "Each is a leak (fix the rule) or an intended overlap (sign it off with "
                  "--update-baseline --accept-overlaps).", "",
                  "| Card | Function | Matched | Ignore |", "|---|---|---|---|"]
        shown = d.new_overlaps if limit == 0 else d.new_overlaps[:limit]
        lines += [f"| {fc.card_link(c)} | `{o.function}` | {fc.cell(o.piece, 160)} | "
                  f"{fc.cell(o.ignore.reason, 100)} |" for c, o in shown]
        lines += [""] + _more(len(shown), len(d.new_overlaps))
    if d.needs_review:
        lines.append('Next: review each item (mm functions tag "<card>"; mine --family F --status '
                     "unexplained), fix the catalog, run coverage, then update the baseline with "
                     "--update-baseline.")
    return "\n".join(lines)


def retag_summary(rows: list[cf.CardChange], names: int = 5) -> list[str]:
    """What a catalog edit did, per function: tags lost and gained (a rule edit
    that drops correct tags must not go into the baseline unseen)."""
    moved: dict[tuple[str, str], list[str]] = {}
    for r in rows:
        before, after = set(r.before), set(r.after)
        for sign, fns in (("lost", before - after), ("gained", after - before)):
            for f in fns:
                moved.setdefault((f, sign), []).append(r.card.name)
    if not moved:
        return ["No tag changed on an unchanged card."]
    return [f"Retagged {len(rows)} cards:"] + [
        f"  {f}: {sign} {len(cs)} — {'; '.join(cs[:names])}{' …' if len(cs) > names else ''}"
        for (f, sign), cs in sorted(moved.items())]


def data_of(d: cf.Drift) -> dict:
    return {
        "source_before": d.source_before, "source_after": d.source_after,
        "catalog_changed": d.catalog_changed, "needs_review": d.needs_review,
        "new_cards": [{"name": r.card.name, "oracle_id": r.card.oracle_id, "after": list(r.after)}
                      for r in d.new_cards],
        "errata": [_change_json(r) for r in d.errata],
        "retagged": [_change_json(r) for r in d.retagged],
        "gone": list(d.gone),
        "new_shapes": {fam: [{"shape": s.shape, "count": s.count, "status": dict(s.status),
                              "examples": [{"card": c, "sentence": t} for c, t in s.examples]}
                             for s in shapes]
                       for fam, shapes in d.new_shapes.items()},
        "new_overlaps": [{"name": c.name, "oracle_id": c.oracle_id, "function": o.function,
                          "matched": o.piece, "ignore": o.ignore.reason} for c, o in d.new_overlaps],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--baseline", type=Path, default=cf.BASELINE_PATH,
                    help="the baseline file (default: the committed one)")
    ap.add_argument("--bulk", type=Path, help="a local oracle_cards bulk file")
    ap.add_argument("--update-baseline", action="store_true",
                    help="write today's snapshot as the new baseline (after reviewing the drift)")
    ap.add_argument("--accept-drift", action="store_true",
                    help="with --update-baseline: also absorb new cards, errata, gone cards and "
                         "new wording (refused otherwise — review them first)")
    ap.add_argument("--accept-overlaps", action="store_true",
                    help="with --update-baseline: sign off every listed tag that rests only on "
                         "wording a family ignore describes (refused otherwise — read each first)")
    ap.add_argument("--examples", type=fc.count, default=2, help="examples kept per new shape")
    ap.add_argument("--limit", type=fc.count, default=40, help="rows per section (0 = all)")
    ap.add_argument("--json", action="store_true", help="emit JSON instead of markdown")
    a = ap.parse_args(argv)
    for flag in ("accept_drift", "accept_overlaps"):
        if getattr(a, flag) and not a.update_baseline:
            raise ValueError(f"--{flag.replace('_', '-')} only goes with --update-baseline")
    baseline = None
    try:
        baseline = cf.read_baseline(a.baseline)     # fail before reading the corpus
    except LookupError:
        if not a.update_baseline:
            raise
        # none yet, unreadable, or an older format: writing one is the fix
    path = a.bulk or scryfall.bulk_file("oracle_cards")
    t = cf.load_tagged(path)
    if a.update_baseline:
        if baseline is None:
            snap = cf.snapshot(t, source=path.name)
            unsigned = cf.unsigned_overlaps(snap, {}, t)
        else:
            d = cf.drift(baseline, t, source=path.name, examples=a.examples)
            if d.unreviewed and not a.accept_drift:
                print(f"error: refusing to absorb unreviewed drift: {len(d.new_cards)} new "
                      f"cards, {len(d.errata)} errata, {len(d.gone)} gone, "
                      f"{sum(map(len, d.new_shapes.values()))} new wording shapes. Review "
                      "`mm functions drift`, then pass --accept-drift.", file=sys.stderr)
                return 1
            snap, unsigned = d.snapshot, d.new_overlaps
        if unsigned and not a.accept_overlaps:
            print(f"error: refusing to sign off {len(unsigned)} unread overlaps (a tag resting "
                  "only on wording a family ignore describes): "
                  + "; ".join(f"{c.name} ({o.function})" for c, o in unsigned[:10])
                  + (" …" if len(unsigned) > 10 else "")
                  + ". Read each in `mm functions coverage`, fix the leaks, then pass "
                  "--accept-overlaps.", file=sys.stderr)
            return 1
        cf.write_baseline(snap, a.baseline)
        if baseline is None:
            print("No readable baseline to compare with: new cards, errata and tag changes were "
                  "not checked.")
        else:
            print("\n".join(retag_summary(d.retagged)))
        print(f"Baseline written: {a.baseline} · {len(snap['cards'])} cards · "
              f"{len(unsigned)} overlaps newly signed off · "
              f"source {path.name} · catalog {snap['catalog']}")
        return 0
    d = cf.drift(baseline, t, source=path.name, examples=a.examples)
    fc.emit("drift", "corpus", render(d, a.limit), data_of(d), a.json)
    return 1 if d.needs_review else 0


if __name__ == "__main__":
    raise SystemExit(fc.run(main))
