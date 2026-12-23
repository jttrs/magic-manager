"""article_deck: page → plans → decks, and its script — offline (synthetic corpus, faked tabs)."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from magic_manager import article_deck as ad
from magic_manager import card_functions as cf
from magic_manager import db, deck_edit, decks, storefetch, tabs

URL = "https://edhrec.com/articles/building-kess"
LEGEND = "Legendary Creature — Human Wizard"
NAMES = [  # name, colour identity, type, commander legality
    ("Kess, Storm Mage", "UR", LEGEND, "legal"), ("Zaff, Loud One", "UR", LEGEND, "legal"),
    ("Opt", "U", "Instant", "legal"), ("Fling", "R", "Instant", "legal"), ("Lim-Dûl's Vault", "U", "Instant", "legal"),
    ("Rampant Growth", "U", "Sorcery", "legal"), ("Rampant, Growth", "U", "Sorcery", "not_legal"),
    ("Big Fireball", "R", "Sorcery", "legal"), ("Storm Crow", "U", "Creature — Bird", "legal"),
    ("Swords to Test", "W", "Instant", "legal"), ("Banned Lotus", "", "Artifact", "banned"),
    ("The End", "U", "Instant", "legal"), ("Island", "U", "Basic Land — Island", "legal"),
    ("Mountain", "R", "Basic Land — Mountain", "legal"), *((f"Filler Card {c}", "U", "Creature", "legal") for c in "ABCDEFGH"),
]


def _oid(i: int) -> str:
    return f"aaaaaaaa-0000-0000-0000-{i:012d}"


@pytest.fixture
def rows(make_card):
    return [make_card(id=f"00000000-0000-0000-0000-{i:012d}", oracle_id=_oid(i), name=n, collector_number=str(i),
                      color_identity=list(ci), type_line=t, legalities={"commander": leg, "vintage": "legal"},
                      edhrec_rank=100 + i)
            for i, (n, ci, t, leg) in enumerate(NAMES, 1)]


@pytest.fixture
def names(rows):
    return ad.Names([cf.card_from_scryfall(r) for r in rows])


def _list(lead: str, title: str, islands: int = 89) -> str:
    return (f"{title}\n{lead}\nVIEW ON ARCHIDEKT\nBuy at Card Kingdom\nCommander\n(1)\n1\n{lead}\n"
            f"Instants\n(3)\n1\nOpt\n1\nRampant Growth\n1\nLim-Dul’s Vault\n"
            f"Creatures\n(7)\n" + "".join(f"1\nFiller Card {c}\n" for c in "ABCDEFG") + f"Lands\n({islands})\n{islands}\nIsland\n")


def _page(body: str, title: str = "Building Kess, Storm Mage", links=()) -> ad.Page:
    text = f"Menu\nCommanders\nARTICLES\n{title}\nPat Writer\n{body}\nTags\nStorm Crow\n"
    return ad.Page(URL + "?utm_source=x#top", f"{title} | EDHREC", text, [(t, "https://edhrec.com/cards/x") for t in links])


def _names_on(plan, board):
    return sorted(c[2] for c in plan.cards if c[3] == board)


LINKED = ["Big Fireball", "Swords to Test", "Banned Lotus", "Opt", *(f"Filler Card {c}" for c in "ABCDEFGH")]
PROSE = "Try Big Fireball or Swords to Test, never Banned Lotus.\nThe End\n" + "Also " + ", ".join(
    f"Filler Card {c}" for c in "ABCDEFGH") + " and Opt, with a fling.\n"


def test_decklist_with_bonus_cards(names):
    [p] = ad.plan_page(_page(PROSE + _list("Kess, Storm Mage", "My Kess"), links=LINKED), names)
    assert (p.kind, p.name, p.author, p.source_id, p.skip, p.warnings) == (
        "decklist", "Kess, Storm Mage", "Pat Writer", URL, None, [])
    assert p.count("commander", "main") == 100 and p.list_title == "My Kess"
    # the real Rampant Growth, not the playtest card; accents and typographic quotes match
    assert {"Rampant Growth", "Lim-Dûl's Vault"} <= set(_names_on(p, "main"))
    assert _names_on(p, "maybe") == ["Big Fireball", "Filler Card H"]
    assert [u["name"] for u in p.unsure] == ["The End"]                 # a heading; the page links its cards
    assert {x["name"]: x["reason"] for x in p.left_out} == {
        "Swords to Test": "outside the commander's colors (W)", "Banned Lotus": "not legal in Commander"}


def test_comparison_lists_are_skipped(names):
    body = _list("Zaff, Loud One", "Average Zaff") + "Prose.\n" + _list("Zaff, Loud One", "Another") + "Prose.\n" \
        + _list("Kess, Storm Mage", "My Kess")
    plans = ad.plan_page(_page(body), names)
    assert [(p.name, bool(p.skip)) for p in plans] == [
        ("Zaff, Loud One", True), ("Zaff, Loud One", True), ("Kess, Storm Mage", False)]


def test_two_lists_for_the_commander_are_two_decks(names):
    plans = ad.plan_page(_page(_list("Kess, Storm Mage", "Budget") + "Prose.\n" + _list("Kess, Storm Mage", "Max")), names)
    assert [(p.name, p.source_id) for p in plans] == [
        ("Kess, Storm Mage (Budget)", URL), ("Kess, Storm Mage (Max)", URL + "#2")]


def test_counted_names_without_quantities_and_wrong_size(names):
    body = "Commander (1)\nKess, Storm Mage\nInstants (2)\nOpt\nAn advert\nFling\nLands (90)\nIsland x90\nSo that is it.\n"
    [p] = ad.plan_page(_page(body), names)
    assert p.count("commander", "main") == 93 and _names_on(p, "main") == ["Fling", "Island", "Opt"]
    assert p.warnings == ["the list has 93 cards, not 100"]


def test_short_section_and_unknown_card_are_reported(names):
    body = _list("Kess, Storm Mage", "K").replace("(89)", "(90)").replace("Filler Card A", "[Voltron?]")
    [p] = ad.plan_page(_page(body), names)
    assert any("lands section says 1 more" in w for w in p.warnings)
    assert "not a card, left out: [Voltron?]" in p.warnings and "the list has 99 cards, not 100" in p.warnings


def test_buy_link_is_the_list_when_none_is_shown(names):
    href = "https://www.cardkingdom.com/builder?c=1%20Kess%2C%20Storm%20Mage%0A1%20Opt%0A98%20Island"
    page = _page("Buy it below.")
    page.links = [("", href)]
    [p] = ad.plan_page(page, names)
    assert (p.kind, p.count("commander"), p.count("main")) == ("decklist", 1, 99)


def test_no_decklist_is_a_discovery_deck(names):
    [p] = ad.plan_page(_page("Opt\nPlay Big Fireball with Storm Crow. Big Fireball wins.\nMurder and fling.\n"), names)
    assert (p.kind, p.name, _names_on(p, "commander")) == ("discovery", "Kess, Storm Mage (discovery)", ["Kess, Storm Mage"])
    assert _names_on(p, "main") == ["Big Fireball", "Opt"] and _names_on(p, "maybe") == ["Storm Crow"]


def test_commander_from_a_nickname_or_by_hand(names):
    page = _page("Play Big Fireball.", title="Why is Kess so frowned upon?")
    assert ad.plan_page(page, names)[0].commanders == ["Kess, Storm Mage"]
    lost = _page("Play Big Fireball.", title="Ten good cards")
    assert "no commander found" in ad.plan_page(lost, names)[0].skip
    assert ad.plan_page(lost, names, commander="zaff, loud one")[0].commanders == ["Zaff, Loud One"]
    with pytest.raises(LookupError):
        ad.plan_page(lost, names, commander="Nobody")


def test_card_pool_is_left_out_unless_asked(names, monkeypatch):
    monkeypatch.setattr(ad, "MAX_BONUS", 1)
    page = _page(PROSE + _list("Kess, Storm Mage", "K"), links=LINKED)
    [p] = ad.plan_page(page, names)
    assert _names_on(p, "maybe") == [] and "names 2 more cards" in p.warnings[0]
    assert len(_names_on(ad.plan_page(page, names, pool=True)[0], "maybe")) == 2


def test_canonical_url_keeps_real_parameters():
    assert ad.canonical_url("https://X.com/a/?p=12&utm_source=y&ref=z#c") == "https://x.com/a?p=12"


# ---------- save ----------

def _held(slug):
    return {(r.name, r.board): r.count for r in decks.deck_show(slug)}


def test_save_dedupes_and_never_builds(names, rows, seed_cards):
    seed_cards(rows)
    page = _page(PROSE + _list("Kess, Storm Mage", "My Kess"), links=LINKED)
    [p] = ad.save(ad.plan_page(page, names))
    assert p.saved == "kess-storm-mage"
    held = _held(p.saved)
    assert held[("Island", "main")] == 89 and held[("Big Fireball", "maybe")] == 1
    with db.connect() as conn:
        d = conn.execute("SELECT author, source, source_deck_id, precon_state, format FROM decks").fetchone()
        assert tuple(d) == ("Pat Writer", "edhrec.com", URL, "deconstructed", "commander")
        assert conn.execute("SELECT COUNT(*) FROM inventory_events").fetchone()[0] == 0
    again = ad.plan_page(page, names)
    assert ad.save(again) == [] and again[0].saved == "kess-storm-mage"


def test_a_deck_saved_before_sources_is_found_by_its_notes(names, rows, seed_cards):
    seed_cards(rows)
    decks.deck_create("other", "Other", notes=f"From the EDHREC article: {URL}-two")
    decks.deck_create("old", "Old", notes=f'From the EDHREC article: {URL} (deck "K")')
    plans = ad.plan_page(_page(_list("Kess, Storm Mage", "K")), names)
    ad.mark_saved(plans)
    assert plans[0].saved == "old"


def test_into_adds_only_new_cards_to_maybe(names, rows, seed_cards):
    seed_cards(rows)
    slug = deck_edit.create_deck("Mine", commander=rows[0]["id"])
    decks.deck_add_card(slug, rows[2]["id"], "main", "either", 1)       # Opt
    [p] = ad.plan_page(_page("Opt\nPlay Big Fireball. Big Fireball wins.\n"), names)
    p.into = slug
    ad.save([p])
    assert _held(slug) == {("Kess, Storm Mage", "commander"): 1, ("Opt", "main"): 1, ("Big Fireball", "maybe"): 1}
    p.into, p.saved = "nope", None
    with pytest.raises(LookupError):
        ad.save([p])


def test_a_card_with_no_local_printing_comes_from_the_bulk_file(names, rows, seed_cards, tmp_path, monkeypatch):
    seed_cards([r for r in rows if r["name"] != "Opt"])
    bulk = tmp_path / "bulk.jsonl"
    bulk.write_text("".join(json.dumps(r) + "\n" for r in rows))
    monkeypatch.setattr(ad.scryfall, "bulk_file", lambda t: bulk)
    [p] = ad.save(ad.plan_page(_page(_list("Kess, Storm Mage", "K")), names))
    assert _held(p.saved)[("Opt", "main")] == 1


# ---------- tabs + script ----------

def test_close_tabs_quotes_addresses():
    seen = []
    assert tabs.close_tabs(['https://x.com/a"b'], runner=lambda s: seen.append(s) or "1\n") == 1
    assert 'set wanted to {"https://x.com/a\\"b"}' in seen[0]
    assert tabs.close_tabs([], runner=lambda s: pytest.fail("ran")) == 0


@pytest.fixture
def cli(rows, seed_cards, tmp_path, monkeypatch):
    seed_cards(rows)
    spec = importlib.util.spec_from_file_location("article_deck_cli", Path(__file__).parents[1] / "scripts" / "article_deck.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod.util, "output_dir", lambda *a: tmp_path)
    bulk = tmp_path / "bulk.jsonl"
    bulk.write_text("".join(json.dumps(r) + "\n" for r in rows))
    mod.go = lambda *a: mod.main(["--bulk", str(bulk), *map(str, a)])
    return mod


def _open(monkeypatch, open_tabs: dict):
    monkeypatch.setattr(tabs, "read_tabs", lambda b: tabs.collect(
        [(u, "t", 1, i) for i, u in enumerate(open_tabs)], browser="chrome"))

    def read(url, js, *, gone):
        if isinstance(open_tabs[url], Exception):
            raise open_tabs[url]
        return open_tabs[url]
    monkeypatch.setattr(storefetch, "run_in_tab", read)


def test_scan_save_and_close(cli, monkeypatch, tmp_path, capsys):
    page = _page(PROSE + _list("Kess, Storm Mage", "K"), links=LINKED)
    good, asleep = page.url, "https://edhrec.com/articles/asleep"
    open_tabs = {good: {"title": page.title, "text": page.text, "links": page.links, "author": None},
                 asleep: storefetch.TabUnreadable("no answer"), "https://news.example/x": RuntimeError("never read")}
    _open(monkeypatch, open_tabs)
    assert cli.go("scan") == 0
    out = capsys.readouterr().out
    assert "| 1 | Kess, Storm Mage | decklist | 100 | 2 | ready |" in out
    assert f"not read: {asleep} (no answer)" in out and "1 of 3 open tabs" in out
    [plan] = tmp_path.glob("articles-*.json")

    assert cli.go("save", plan, "--drop", "1=Big Fireball", "--maybe", "1=The End") == 0
    assert "Dry run, nothing saved" in capsys.readouterr().out and decks.deck_get("kess-storm-mage") is None

    closed = []

    def close(urls):
        closed.extend(urls)
        for u in urls:
            open_tabs.pop(u)
        return len(urls)
    monkeypatch.setattr(tabs, "close_tabs", close)
    assert cli.go("save", plan, "--apply", "--close-tabs", "--drop", "1=Big Fireball", "--maybe", "1=The End") == 0
    assert closed == [good] and "Closed 1 tab(s)." in capsys.readouterr().out
    assert {n for n, b in _held("kess-storm-mage") if b == "maybe"} == {"Filler Card H", "The End"}


def test_skipped_deck_keeps_its_tab_and_can_be_saved_later(cli, monkeypatch, tmp_path, capsys):
    page = _page(_list("Kess, Storm Mage", "K"))
    _open(monkeypatch, {page.url: {"title": page.title, "text": page.text, "links": [], "author": None}})
    cli.go("scan")
    [plan] = tmp_path.glob("articles-*.json")
    monkeypatch.setattr(tabs, "close_tabs", lambda urls: pytest.fail("closed") if urls else 0)
    assert cli.go("save", plan, "--apply", "--close-tabs", "--skip", 1) == 0
    assert "Saved 0" in capsys.readouterr().out
    assert cli.go("save", plan, "--apply") == 0 and decks.deck_get("kess-storm-mage")


def test_pasted_text_and_bad_input(cli, monkeypatch, tmp_path, capsys):
    f = tmp_path / "thread.txt"
    f.write_text("Opt\nI run Storm Crow.")
    assert cli.go("scan", f, "--url", "https://www.reddit.com/r/EDH/comments/1/x/", "--title", "Ten good cards") == 0
    [plan] = tmp_path.glob("articles-*.json")
    assert cli.go("save", plan, "--apply", "--commander", "1=Kess, Storm Mage") == 0
    assert _held("kess-storm-mage-discovery")[("Opt", "main")] == 1
    for bad in (["--commander", "1=Nobody"], ["--name", "9=X"], ["--skip", 9], ["--drop", "1"]):
        assert cli.go("save", plan, *bad) == 2
    assert cli.go("save", tmp_path / "none.json") == 2
    _open(monkeypatch, {})
    assert cli.go("scan") == 3
