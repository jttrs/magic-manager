"""Commander articles (open Chrome tabs or pasted text) → decks with their bonus cards.

Thin driver over :mod:`magic_manager.article_deck`, whose fixed rules decide the
commander, the decklist, the bonus cards (→ Maybe) and what to leave out.

    uv run python scripts/article_deck.py scan                      # every open article tab
    uv run python scripts/article_deck.py scan --match kefka        # only tabs whose address/title matches
    uv run python scripts/article_deck.py scan page.txt --url URL --title "Why Yuriko"   # pasted text
    uv run python scripts/article_deck.py save <plan.json>          # dry run with any overrides
    uv run python scripts/article_deck.py save <plan.json> --apply --close-tabs

``scan`` reads the pages in place (no web requests, tabs untouched), writes a
plan to ``output/article-deck/plans/`` and prints the numbered decks. ``save``
shows what it would do; ``--apply`` writes every deck in one transaction, reads
each back, and records the slugs in the plan. Saved decks are decklists only:
not built, nothing added to the collection. An article already saved is never
saved twice. ``--close-tabs`` closes only tabs whose decks are saved.

Overrides on ``save`` name a deck by its number; card lists are split on ``;``.

Exit codes: 0 ok; 2 bad invocation or unknown card/deck; 3 nothing could be read.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from magic_manager import article_deck as ad  # noqa: E402
from magic_manager import card_functions as cf  # noqa: E402
from magic_manager import db, storefetch, tabs, util  # noqa: E402

_PAGE_JS = (
    "JSON.stringify({title: document.title, text: document.body ? document.body.innerText.slice(0, 600000) : '',"
    "author: (document.querySelector('meta[name=author]') || {}).content || null,"
    "links: Array.from(document.querySelectorAll('a[href]')).map(function(a){"
    "return [(a.innerText || '').trim().slice(0, 120), a.href]}).filter(function(l){"
    "return l[0] || l[1].indexOf('cardkingdom.com/builder') >= 0})})"
)


def _read_tabs(match: str | None) -> tuple[list[ad.Page], list[str]]:
    read = tabs.read_tabs("chrome")
    notes = list(read.warnings)
    want = re.compile(match, re.I) if match else None
    chosen = [t for t in read.tabs if (want.search(f"{t.url} {t.title}") if want else ad.ARTICLE_URL.search(t.url))]
    pages = []
    for t in chosen:
        try:
            d = storefetch.run_in_tab(t.url, _PAGE_JS, gone="the tab closed or moved on")
        except (LookupError, RuntimeError, ValueError) as e:
            if isinstance(e, storefetch.JsEventsOff):
                raise
            notes.append(f"not read: {t.url} ({e})")
            continue
        pages.append(ad.Page(t.url, d["title"], d["text"], [tuple(x) for x in d["links"]], d.get("author"), [t.url]))
    notes.append(f"{len(pages)} of {len(read.tabs)} open tabs read as articles")
    if (same := len(pages) - len(pages := ad.merge_pages(pages))):
        notes.append(f"{same} tab(s) show an article already open in another tab")
    return pages, notes


def _report(plans: list[ad.DeckPlan], passed: frozenset[int] = frozenset()) -> str:
    """The table; ``passed`` = numbers left out of this run by --skip / --only."""
    out = ["| # | Deck | Kind | Cards | Maybe | Status | Article |", "|--:|---|---|--:|--:|---|---|"]
    detail = []
    for n, p in enumerate(plans, 1):
        status = ("skipped: you skipped it" if n in passed and not p.saved
                  else f"skipped: {p.skip}" if p.skip else f"saved as `{p.saved}`" if p.saved
                  else f"adds to `{p.into}`" if p.into else "check" if p.warnings else "ready")
        cell = lambda s: str(s).replace("|", "\\|")  # noqa: E731
        out.append(f"| {n} | {cell(p.name)} | {p.kind} | {p.count('commander', 'main', 'companion')} "
                   f"| {p.count('maybe')} | {cell(status)} | [{cell(p.article)}]({p.url}) |")
        rows = [("Check", "; ".join(p.warnings))]
        if not p.skip:
            rows += [("Maybe", "; ".join(c[2] for c in p.cards if c[3] == "maybe")),
                     ("Doubtful, not saved", "; ".join(u["name"] for u in p.unsure)),
                     ("Left out", "; ".join(f"{x['name']} ({x['reason']})" for x in p.left_out))]
            if p.kind == "discovery":
                rows.append(("Decklists linked, not read", " ".join(p.deck_links)))
        if any(v for _, v in rows):
            detail += ["", f"**{n}. {p.name}**", *(f"- {k}: {v}" for k, v in rows if v)]
    return "\n".join(out + detail)


def _write(path: Path, pages: list[ad.Page], plans: list[ad.DeckPlan]) -> None:
    path.write_text(json.dumps({"pages": [vars(p) for p in pages], "plans": ad.to_json(plans)},
                               indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def scan(a: argparse.Namespace) -> int:
    notes: list[str] = []
    if a.files:
        if len(a.files) > 1 and (a.url or a.title):
            raise ValueError("--url and --title describe one file")
        pages = [ad.Page(a.url or f.resolve().as_uri(), a.title or f.stem.replace("-", " "),
                         f.read_text(encoding="utf-8")) for f in a.files]
    else:
        pages, notes = _read_tabs(a.match)
    if not pages:
        print("\n".join(["No article pages read.", *notes]), file=sys.stderr)
        return 3
    names = ad.Names(cf.corpus(a.bulk))
    plans = [p for page in pages for p in ad.plan_page(page, names)]
    ad.mark_saved(plans)
    path = util.output_dir("article-deck", "plans") / f"articles-{datetime.now():%Y-%m-%d-%H%M%S}.json"
    _write(path, pages, plans)
    print(_report(plans))
    print("".join(f"\n> {n}" for n in notes))
    print(f"\nPlan: {path}")
    return 0


def _numbered(values: list[str] | None, total: int) -> list[tuple[int, str]]:
    out = []
    for v in values or []:
        n, sep, rest = v.partition("=")
        if not sep or not n.strip().isdigit() or not 1 <= int(n) <= total or not rest.strip():
            raise ValueError(f"expected N=VALUE with N from 1 to {total}, got {v!r}")
        out.append((int(n), rest.strip()))
    return out


def save(a: argparse.Namespace) -> int:
    try:
        data = json.loads(a.plan.read_text(encoding="utf-8"))
        pages = [ad.Page(**{**p, "links": [tuple(x) for x in p["links"]]}) for p in data["pages"]]
        plans = ad.from_json(data["plans"])
    except (TypeError, KeyError, json.JSONDecodeError):
        raise ValueError(f"{a.plan} isn't a plan this version can read; scan again") from None
    total = len(plans)
    for n in [*a.only, *a.skip, *a.keep, *a.pool]:
        if not 1 <= n <= total:
            raise ValueError(f"no deck {n}; the plan has 1 to {total}")
    commander = dict(_numbered(a.commander, total))
    edits = [(b, n, v) for b, vals in (("main", a.main), ("maybe", a.maybe), (None, a.drop))
             for n, v in _numbered(vals, total)]
    renames = dict(_numbered(a.name, total))
    into = dict(_numbered(a.into, total))
    for n in a.keep:
        plans[n - 1].skip = None
    ad.mark_saved(plans)
    # A deck already in the database is done: overrides can't change it, so re-running
    # a save (say, to add --close-tabs) repeats nothing.
    done_before = {n for n, p in enumerate(plans, 1) if p.saved and into.get(n, p.into) == p.into}
    ignored = sorted(done_before & {*commander, *a.pool, *renames, *(n for _, n, _ in edits)})
    names = ad.Names(cf.corpus(a.bulk)) if commander or a.pool or edits else None
    _replan(plans, pages, names, {n: c for n, c in commander.items() if n not in done_before},
            set(a.pool) - done_before)
    for n in a.keep:
        plans[n - 1].skip = None
    for n in renames.keys() - done_before:
        plans[n - 1].name = renames[n]
    for n in into.keys() - done_before:
        plans[n - 1].into, plans[n - 1].saved = into[n], None
    for board, n, v in edits:
        if n not in done_before:
            ad.move(plans[n - 1], names, [c.strip() for c in v.split(";") if c.strip()], board)
    ad.mark_saved(plans)
    passed = frozenset(n for n in range(1, len(plans) + 1) if n in a.skip or (a.only and n not in a.only))
    chosen = [p for n, p in enumerate(plans, 1) if n not in passed]
    note = "".join(f"\n> {n} is already saved as `{plans[n - 1].saved}`: the overrides for it were ignored "
                   "(edit the deck itself)" for n in ignored)
    if not a.apply:
        print(_report(plans, passed) + note)
        print(f"\nDry run, nothing saved. Add --apply to save into {db.db_path()}.")
        return 0
    done = ad.save(chosen)
    _write(a.plan, pages, plans)
    print(_report(plans, passed) + note)
    print(f"\nSaved {len(done)} deck(s), each checked against its plan, in {db.db_path()}.")
    if a.close_tabs:
        print(_close(plans))
    return 0


def _replan(plans: list[ad.DeckPlan], pages: list[ad.Page], names: ad.Names,
            commander: dict[int, str], pool: set[int]) -> None:
    """Plan again, once per article, with the --commander / --pool given for any of
    its decks. Decks already saved stay as they are; extra decks go to the end."""
    for url in dict.fromkeys(plans[n - 1].url for n in sorted({*commander, *pool})):
        slots = [i for i, p in enumerate(plans) if p.url == url]
        leads = {commander[i + 1] for i in slots if i + 1 in commander}
        if len(leads) > 1:
            raise ValueError(f"one article takes one --commander, got {' and '.join(sorted(leads))}")
        page = next(p for p in pages if ad.canonical_url(p.url) == url)
        new = ad.plan_page(page, names, commander=next(iter(leads), None),
                           pool=any(i + 1 in pool for i in slots))
        for i, p in zip(slots, new):
            if not plans[i].saved:
                plans[i] = p
        plans.extend(new[len(slots):])


def _close(plans: list[ad.DeckPlan]) -> str:
    """Close each article's tab once every deck it yields is saved (comparison decks aside)."""
    by_tab: dict[str, list[ad.DeckPlan]] = {}
    for p in plans:
        for u in p.tab_urls:
            by_tab.setdefault(u, []).append(p)
    ready = [u for u, ps in by_tab.items() if any(p.saved for p in ps) and all(p.saved or p.skip for p in ps)]
    closed = tabs.close_tabs(ready)
    left = {t.url for t in tabs.read_tabs("chrome").tabs} & set(ready)
    return f"Closed {closed} tab(s)." + (f" Still open: {', '.join(sorted(left))}" if left else "")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--bulk", type=Path, help="read a local oracle_cards file instead of the cached bulk")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan", help="read article pages and plan their decks")
    s.add_argument("files", nargs="*", type=Path, help="pasted page text (default: your open Chrome tabs)")
    s.add_argument("--match", metavar="REGEX", help="read tabs whose address or title matches, on any site")
    s.add_argument("--url", help="the pasted page's address")
    s.add_argument("--title", help="the pasted page's title (names the commander)")
    s.set_defaults(run=scan)
    w = sub.add_parser("save", help="save a plan's decks (dry run without --apply)")
    w.add_argument("plan", type=Path)
    w.add_argument("--apply", action="store_true", help="write the decks")
    w.add_argument("--close-tabs", action="store_true", help="with --apply: close the tabs of saved articles")
    w.add_argument("--only", type=int, action="append", default=[], metavar="N", help="save just this deck (repeatable)")
    w.add_argument("--skip", type=int, action="append", default=[], metavar="N", help="don't save this deck")
    w.add_argument("--keep", type=int, action="append", default=[], metavar="N", help="save a deck the rules skipped")
    w.add_argument("--pool", type=int, action="append", default=[], metavar="N", help="keep an oversized bonus list")
    w.add_argument("--commander", action="append", metavar="N=NAME", help="re-plan the article for this commander")
    w.add_argument("--name", action="append", metavar="N=NAME", help="name the deck")
    w.add_argument("--into", action="append", metavar="N=SLUG", help="add the cards to this deck's Maybe instead")
    w.add_argument("--main", action="append", metavar='N="A; B"', help="put cards in the main deck")
    w.add_argument("--maybe", action="append", metavar='N="A; B"', help="put cards in Maybe")
    w.add_argument("--drop", action="append", metavar='N="A; B"', help="leave cards out")
    w.set_defaults(run=save)
    a = ap.parse_args(argv)
    if a.cmd == "save" and a.close_tabs and not a.apply:
        ap.error("--close-tabs needs --apply")
    try:
        return a.run(a)
    except (FileNotFoundError, PermissionError) as e:       # a missing file, a read-only (precon) deck
        print(f"error: {e}", file=sys.stderr)
        return 2
    except (tabs.TabsUnavailable, storefetch.JsEventsOff, *cf.SOURCE_ERRORS) as e:
        print(f"error: {e}", file=sys.stderr)
        return 3
    except (LookupError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
