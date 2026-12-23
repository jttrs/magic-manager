"""Commander articles → decklists + the bonus cards their text names.

The engine behind ``scripts/article_deck.py`` (skill ``article-deck``). A
:class:`Page` (an article's visible text + links, read from the user's open tab
or pasted) becomes one or more :class:`DeckPlan`s by fixed rules, and
:func:`save` writes them. Parsing is offline and pure; nothing here fetches a
page, and only :func:`save` writes.

Rules (all deterministic):

* **Decklist** — runs of quantity/name lines under section headers (EDHREC,
  Draftsim, plain text), else a Card Kingdom "buy this deck" link's list.
* **Commander** — the list's Commander section, else the legendary creature the
  title names (full name; else the legend its short name matches in the text,
  "Vivi" → Vivi Ornitier; else the most played legend of that short name).
* **Comparison lists** — "Average …" lists, and lists led by another commander
  than the one the title names, are planned as skipped.
* **Bonus cards** — cards the text names that the list lacks → the Maybe board.
  Off-colour and not-legal mentions are left out (and reported); basics are ignored.
* **No decklist** → a "(discovery)" deck: cards the article features (their own
  line, linked, or named more than once) in main, other single mentions in Maybe.
* **Doubtful names** — a name the page doesn't link, when the page links its
  cards ("The End" as a heading), or an ordinary word on a page without links,
  is reported and never saved.
* **Card pools** — more than :data:`MAX_BONUS` extra cards are reported, not
  saved, unless asked for (``pool=True``).
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Iterable
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit, urlunsplit

from . import db, deck_edit, decks, legality, parsers, scryfall, sets
from .card_functions import Card
from .card_functions import by_name as cards_by_name

MIN_LIST = 60            # a shorter run of card lines is prose, not a decklist
DECK_SIZE = 100
MAX_BONUS = 40           # more extra cards than this is a card pool (a "trim" article), not suggestions
LINKED_PAGE = 8          # a page linking this many card names links all of them: unlinked ones are doubtful
_MAX_NOISE = 3           # stray lines (ads) tolerated inside an unfinished counted section
_MAX_UNKNOWN = 10         # unreadable list lines quoted in a warning (page text: kept short)
BASICS = {"plains", "island", "swamp", "mountain", "forest", "wastes"}

# Article body per site: (line it starts after, lines it ends at). Others: whole page.
_BODY = {"edhrec.com": ("ARTICLES", ("Tags", "Want more Commander content, right in your inbox?"))}

# Tabs read by default: Commander articles and threads, not store or deck pages.
ARTICLE_URL = re.compile(
    r"edhrec\.com/articles/|draftsim\.com/[^/]*(?:deck|commander|edh)|commandersherald\.com/."
    r"|(?:tcgplayer\.com/content|infinite\.tcgplayer\.com)/article|mtggoldfish\.com/articles/"
    r"|(?:articles\.)?starcitygames\.com/(?:articles|magic-the-gathering)/|cardsrealm\.com/.*articles?/"
    r"|reddit\.com/r/(?:EDH|CompetitiveEDH|BudgetBrews|magicTCG|mtg)/comments/", re.I)
_DECK_URL = re.compile(r"(?:moxfield\.com|archidekt\.com)/decks/[\w-]+|mtggoldfish\.com/deck/\d+", re.I)

_SECTIONS = {"commander": "commander", "commanders": "commander", "considering": "maybeboard",
             "maybeboard": "maybeboard", "sideboard": "sideboard", "companion": "companion"}
_TYPES = {"creature", "creatures", "instant", "instants", "sorcery", "sorceries", "artifact", "artifacts",
          "enchantment", "enchantments", "planeswalker", "planeswalkers", "battle", "battles", "land", "lands",
          "mainboard", "main", "deck", "decklist"}


# ---------- pages ----------

@dataclass
class Page:
    url: str
    title: str
    text: str
    links: list[tuple[str, str]] = field(default_factory=list)
    author: str | None = None
    tab_urls: list[str] = field(default_factory=list)      # the open tabs showing it (exact addresses)


def canonical_url(url: str) -> str:
    """The address without its fragment and tracking parameters — what a deck
    records as its source, so the same article is recognised again."""
    p = urlsplit(url)
    q = [(k, v) for k, v in parse_qsl(p.query) if not re.match(r"utm_|fbclid|gclid|ref$|share", k)]
    return urlunsplit((p.scheme, p.netloc.lower(), p.path.rstrip("/"), urlencode(q), ""))


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.")


def _lines(text: str) -> list[str]:
    return [s for ln in re.split(r"[\n\r\t]", text.replace("\xa0", " ")) if (s := ln.strip())]


def body_lines(page: Page) -> list[str]:
    lines = _lines(page.text)
    start, ends = _BODY.get(_host(page.url), (None, ()))
    if start in lines:
        lines = lines[lines.index(start) + 1:]
    stops = [i for i, ln in enumerate(lines) if ln in ends]
    return lines[:stops[-1] if len(stops) == 1 else min(stops)] if stops else lines


def merge_pages(pages: Iterable[Page]) -> list[Page]:
    """One page per article: a second tab of the same article only adds its address."""
    out: dict[str, Page] = {}
    for p in pages:
        first = out.setdefault(canonical_url(p.url), p)
        if first is not p:
            first.tab_urls = list(dict.fromkeys([*first.tab_urls, *p.tab_urls]))
    return list(out.values())


def author_of(page: Page) -> str | None:
    if page.author:
        return page.author
    if _host(page.url) == "edhrec.com":
        lines = body_lines(page)
        if len(lines) > 1 and len(lines[1]) < 50:
            return lines[1]
    return None


# ---------- card names ----------

def _fold(token: str) -> str:
    t = unicodedata.normalize("NFKD", token.replace("Æ", "Ae").replace("æ", "ae"))
    return re.sub(r"[^a-z0-9]", "", t.encode("ascii", "ignore").decode().lower())


_TOKEN = re.compile(r"\w+(?:['’‘]\w+)*")


def _key(name: str) -> str:
    return " ".join(k for t in _TOKEN.findall(name) if (k := _fold(t)))


@dataclass
class Mention:
    card: Card
    count: int = 0
    linked: bool = False       # the page links the name
    own_line: bool = False     # a heading, caption, table cell or "Name: …" entry
    exact: bool = False        # several words, capitalised like a name
    context: str = ""
    sure: bool = False


class Names:
    """Every card name (full and per face), matched ignoring case, accents and
    punctuation; the longest name at a position wins."""

    def __init__(self, cards: Iterable[Card]):
        self.index: dict[str, Card] = {}
        for name, card in cards_by_name(cards).items():     # full names first
            if not (key := _key(name)) or "_" in name:       # "Wizards of the _____"
                continue
            held = self.index.setdefault(key, card)
            if card.commander_legal and not held.commander_legal:
                self.index[key] = card       # Rampant Growth, not the playtest card "Rampant, Growth"
        self.longest = max((k.count(" ") + 1 for k in self.index), default=1)

    def get(self, name: str) -> Card | None:
        return self.index.get(_key(name))

    def scan(self, line: str) -> list[tuple[Card, int, int, int]]:
        """``(card, start, end, words)`` for each name in one line."""
        toks = [(m.start(), m.end(), _fold(m.group()), m.group()) for m in _TOKEN.finditer(line)]
        toks = [t for t in toks if t[2]]
        out, i = [], 0
        while i < len(toks):
            for n in range(min(self.longest, len(toks) - i), 0, -1):
                part = toks[i:i + n]
                words = [t[2] for t in part]
                card, end = self.index.get(" ".join(words)), part[-1][1]
                if card is None and re.search(r"['’]s$", part[-1][3]):       # "Kuja, Genome Sorcerer's"
                    card, end = self.index.get(" ".join([*words[:-1], words[-1][:-1]])), end - 2
                if card is not None:
                    out.append((card, part[0][0], end, n))
                    i += n - 1
                    break
            i += 1
        return out


def mentions(lines: Iterable[str], links: Iterable[tuple[str, str]], names: Names) -> dict[str, Mention]:
    """Cards the prose names, by oracle id. One-word names in lower case
    ("fling", "murder") are ordinary words and don't count at all."""
    linked = {_key(t) for t, _ in links if t}
    out: dict[str, Mention] = {}
    for line in lines:
        for card, a, b, words in names.scan(line):
            raw = line[a:b]
            if not raw[0].isupper() and not raw[0].isdigit():
                if words == 1:
                    continue
            m = out.setdefault(card.oracle_id, Mention(card))
            m.count += 1
            m.linked |= _key(raw) in linked
            caps = [w for w in re.findall(r"[^\W\d_][\w'’]*", raw) if len(w) > 3]
            m.exact |= words > 1 and not raw[0].islower() and all(w[0].isupper() for w in caps)
            alone = a == 0 and (b == len(line) or line[b] == ":")
            m.own_line |= alone
            if not m.context or (m.linked and m.count == 1):
                m.context = line[max(0, a - 40):b + 40].strip()
    links_cards = sum(m.linked for m in out.values()) >= LINKED_PAGE
    for m in out.values():
        m.sure = m.linked or (not links_cards and (m.own_line or m.exact))
    return out


# ---------- decklists ----------

@dataclass
class DeckList:
    title: str | None = None
    cards: list[tuple[int, Card, str]] = field(default_factory=list)       # (qty, card, board)
    unknown: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def total(self) -> int:
        return sum(q for q, _, b in self.cards if b in ("commander", "main", "companion"))

    @property
    def commanders(self) -> list[Card]:
        return [c for _, c, b in self.cards if b == "commander"]


def _header(lines: list[str], i: int) -> tuple[str, int | None, int] | None:
    line = lines[i]
    if (m := re.fullmatch(r"([A-Za-z][\w '&/-]{1,39}?)\s*[\[(](\d{1,3})[\])]:?", line)):
        return m[1].lower(), int(m[2]), 1
    if i + 1 < len(lines) and re.match(r"[A-Za-z]", line) and len(line) < 40 \
            and (m := re.fullmatch(r"\((\d{1,3})\)", lines[i + 1])):
        return line.lower(), int(m[1]), 2
    word = line.rstrip(":").lower()
    return (word, None, 1) if word in _SECTIONS or word in _TYPES else None


def _entry(lines: list[str], i: int, names: Names, open_section: bool) -> tuple[int, str, Card | None, int] | None:
    line = lines[i]
    if re.fullmatch(r"\d{1,3}", line):
        if i + 1 >= len(lines) or re.match(r"[\d(]", lines[i + 1]) and not names.get(lines[i + 1]):
            return None
        return int(line), lines[i + 1], names.get(lines[i + 1]), 2
    if m := parsers.CARD_RE.match(line):
        card = names.get(m["name"])
        return (int(m["qty"]), m["name"], card, 1) if card or open_section else None
    if m := re.fullmatch(r"(.+?)\s+[x×](\d{1,3})", line):
        card = names.get(m[1])
        return (int(m[2]), m[1], card, 1) if card else None
    if open_section and (card := names.get(line)):
        return 1, line, card, 1
    return None


def _list_title(lines: list[str], start: int) -> str | None:
    """EDHREC prints ``<deck title> / <commander> / VIEW ON … / Buy at …`` above
    a list; None without those buttons."""
    i = start - 1
    while i >= 0 and re.match(r"(?:VIEW ON|Buy (?:at|this)|Copy|Export)\b", lines[i], re.I):
        i -= 1
    return lines[i - 1] if i < start - 1 and i >= 1 else None


def decklists(lines: list[str], names: Names) -> tuple[list[DeckList], list[str]]:
    """``(decklists, the remaining prose lines)``."""
    found: list[DeckList] = []
    prose: list[str] = []
    i = 0
    while i < len(lines):
        dl, end = _read_list(lines, i, names)
        if dl is not None and dl.total() >= MIN_LIST:
            dl.title = _list_title(lines, i)
            found.append(dl)
            i = end
        else:
            prose.append(lines[i])
            i += 1
    return found, prose


def _read_list(lines: list[str], start: int, names: Names) -> tuple[DeckList | None, int]:
    if _header(lines, start) is None and _entry(lines, start, names, False) is None:
        return None, start
    dl, board, i = DeckList(), "main", start
    label, left, noise = "", None, 0           # left = cards the open counted section still expects

    def close() -> None:
        if left:
            dl.warnings.append(f"the {label} section says {left} more than could be read")

    while i < len(lines):
        if h := _header(lines, i):
            if _SECTIONS.get(h[0]) == "commander" and dl.cards:
                break                          # the next decklist begins
            close()
            label, left, noise = h[0], h[1], 0
            board = parsers.board_for(_SECTIONS.get(label))
            i += h[2]
            continue
        e = _entry(lines, i, names, bool(left))
        if e is None:
            if not left or noise >= _MAX_NOISE:
                break
            noise += 1
            i += 1
            continue
        qty, raw, card, used = e
        if card is None and left is None:
            break
        if card is None:
            dl.unknown.append(raw)
        elif qty:
            dl.cards.append((qty, card, board))
        if left is not None:
            left = max(0, left - qty)
        i += used
    close()
    return dl, i


def linked_decklists(page: Page, names: Names) -> list[DeckList]:
    """Lists carried by Card Kingdom "buy this deck" links (first card = commander)."""
    out = []
    for href in dict.fromkeys(h for _, h in page.links if "cardkingdom.com/builder" in h):
        dl = DeckList()
        for q, raw in re.findall(r"^(\d+) (.+?)\s*$", parse_qs(urlsplit(href).query).get("c", [""])[0], re.M):
            if card := names.get(raw):
                dl.cards.append((int(q), card, "main"))
            else:
                dl.unknown.append(raw)
        if dl.cards and is_commander(dl.cards[0][1]):
            dl.cards[0] = (dl.cards[0][0], dl.cards[0][1], "commander")
        if dl.total() >= MIN_LIST:
            out.append(dl)
    return out


# ---------- commander ----------

def is_commander(card: Card) -> bool:
    """Can lead a deck by itself (a Background can't)."""
    front = card.type_line.split(" // ")[0]
    return "Background" not in front and legality.is_commander_eligible(
        {"type_line": front, "oracle_text": "\n".join(t for _, t in card.faces)})


def title_commander(page: Page, names: Names) -> Card | None:
    title = page.title.split(" | ")[0]
    full = [(n, c) for c, _, _, n in names.scan(title) if is_commander(c)]
    if multi := [c for n, c in full if n > 1]:
        return multi[0]
    words = {_fold(t) for t in _TOKEN.findall(re.sub(r"['’]s\b", "", title))}
    best: tuple[int, Card] | None = None
    for m in mentions(body_lines(page), page.links, names).values():
        short = _key(re.split(r",| the | of ", m.card.name.split(" // ")[0])[0]).split()
        if is_commander(m.card) and short and (set(short) <= words or (len(short[0]) > 3 and short[0] in words)) \
                and (best is None or m.count > best[0]):
            best = (m.count, m.card)
    if best or full:
        return best[1] if best else full[0][1]
    # Only a nickname anywhere ("Why is Yuriko so frowned upon?"): the most played legend it can mean.
    nick = {w for t in _TOKEN.findall(re.sub(r"['’]s\b", "", title)) if t[0].isupper() and len(w := _fold(t)) > 3}
    hits = {c.oracle_id: c for c in names.index.values() if "," in c.name and c.edhrec_rank
            and is_commander(c) and _key(c.name.split(",")[0]) in nick}
    return min(hits.values(), key=lambda c: c.edhrec_rank, default=None)


# ---------- plans ----------

@dataclass
class DeckPlan:
    """One deck to save. ``cards`` = ``[qty, oracle_id, name, board]``."""
    url: str
    source_id: str
    article: str
    name: str
    author: str | None
    kind: str                                    # decklist | discovery
    commanders: list[str]
    cards: list[list]
    tab_urls: list[str] = field(default_factory=list)
    list_title: str | None = None
    unsure: list[dict] = field(default_factory=list)      # {name, oracle_id, context}
    left_out: list[dict] = field(default_factory=list)    # {name, reason}
    deck_links: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    skip: str | None = None                      # why it won't be saved
    into: str | None = None                      # add to this existing deck's Maybe instead
    saved: str | None = None                     # deck slug, once saved (or found already saved)

    def count(self, *boards: str) -> int:
        return sum(c[0] for c in self.cards if c[3] in boards)


def _colors(cards: Iterable[Card]) -> set[str]:
    return {c for card in cards for c in card.color_identity}


def _front(card: Card) -> str:
    return card.name.split(" // ")[0]


def _blocked(card: Card, colors: set[str]) -> str | None:
    if off := set(card.color_identity) - colors:
        return f"outside the commander's colors ({''.join(c for c in 'WUBRG' if c in off)})"
    return None if card.commander_legal else "not legal in Commander"


def plan_page(page: Page, names: Names, *, commander: str | None = None, pool: bool = False) -> list[DeckPlan]:
    """Every deck one article yields, by the module's rules. ``commander``
    overrides the detected one."""
    lead = names.get(commander) if commander else None
    if commander and lead is None:
        raise LookupError(f"no card named {commander!r}")
    lines = body_lines(page)
    lists, prose = decklists(lines, names)
    bought = linked_decklists(page, names)
    lists = lists or bought
    url, article = canonical_url(page.url), page.title.split(" | ")[0].strip()
    lead = lead or title_commander(page, names) or next((dl.commanders[0] for dl in lists if dl.commanders), None)
    links = sorted({"https://" + m.group() for _, h in page.links if (m := _DECK_URL.search(h))})
    base = dict(url=url, article=article, author=author_of(page), tab_urls=page.tab_urls, deck_links=links)
    if lead is None:
        return [DeckPlan(**base, source_id=url, name=article, kind="discovery", commanders=[], cards=[],
                         skip="no commander found (name it with --commander)")]
    named = mentions(prose, page.links, names)
    if not lists:
        return [_discovery(base, url, lead, named)]

    lead_has_list = any(lead.oracle_id in {c.oracle_id for _, c, b in dl.cards if b != "maybe"} for dl in lists)
    plans = []
    for dl in lists:
        if not dl.commanders:                    # a headless list: its commander sits in main
            hit = next((k for k, (_, c, _) in enumerate(dl.cards) if c.oracle_id == lead.oracle_id), None)
            if hit is None:
                dl.cards.insert(0, (1, lead, "commander"))
            else:
                dl.cards[hit] = (dl.cards[hit][0], lead, "commander")
        skip = None
        if re.match(r"average\b", dl.title or "", re.I):
            skip = "an average deck shown for comparison"
        elif lead_has_list and lead.oracle_id not in {c.oracle_id for c in dl.commanders}:
            skip = f"a comparison deck: the article is about {_front(lead)}"
        plans.append(_from_list(base, url, dl, named if skip is None else {}, bought, skip, pool))
    kept = [p for p in plans if not p.skip]
    for n, p in enumerate(kept, 1):
        if len(kept) > 1:
            p.name = f"{p.name} ({p.list_title or n})"
    # Every list its own identity, the skipped ones too: --keep saves them later.
    for n, p in enumerate([*kept, *(p for p in plans if p.skip)], 1):
        p.source_id = url if n == 1 else f"{url}#{n}"
    return plans


def _bonus(plan: DeckPlan, named: dict[str, Mention], colors: set[str], board_of) -> None:
    have = {c[1] for c in plan.cards}
    for m in named.values():
        c = m.card
        if c.oracle_id in have or _key(c.name) in BASICS:
            continue
        if why := _blocked(c, colors):
            if m.sure:
                plan.left_out.append({"name": c.name, "reason": why})
        elif m.sure:
            plan.cards.append([1, c.oracle_id, c.name, board_of(m)])
        else:
            plan.unsure.append({"name": c.name, "oracle_id": c.oracle_id, "context": m.context})


def _discovery(base: dict, url: str, lead: Card, named: dict[str, Mention]) -> DeckPlan:
    plan = DeckPlan(**base, source_id=url, name=f"{_front(lead)} (discovery)", kind="discovery",
                    commanders=[lead.name], cards=[[1, lead.oracle_id, lead.name, "commander"]])
    _bonus(plan, named, _colors([lead]), lambda m: "main" if m.own_line or m.linked or m.count > 1 else "maybe")
    if plan.count("main", "maybe") == 0:
        plan.skip = "no decklist and no cards named on the page"
    return plan


def _from_list(base: dict, url: str, dl: DeckList, named: dict[str, Mention],
               bought: list[DeckList], skip: str | None, pool: bool) -> DeckPlan:
    merged: dict[tuple[str, str], list] = {}
    for q, c, b in dl.cards:
        merged.setdefault((c.oracle_id, b), [0, c.oracle_id, c.name, b])[0] += q
    lead = dl.commanders
    plan = DeckPlan(**base, source_id=url, name=" + ".join(_front(c) for c in lead), kind="decklist",
                    commanders=[c.name for c in lead], cards=list(merged.values()), list_title=dl.title,
                    warnings=list(dl.warnings), skip=skip)
    if (n := dl.total()) != DECK_SIZE:
        plan.warnings.append(f"the list has {n} cards, not {DECK_SIZE}")
    if dl.unknown:
        more = len(dl.unknown) - _MAX_UNKNOWN
        plan.warnings.append("not a card, left out: " + ", ".join(u[:60] for u in dl.unknown[:_MAX_UNKNOWN])
                             + (f" and {more} more" if more > 0 else ""))
    colors = _colors(lead)
    for _, c, b in dl.cards:
        if b != "maybe" and (why := _blocked(c, colors)):
            plan.warnings.append(f"{c.name} is {why}")
    mine = Counter({c[1]: c[0] for c in plan.cards if c[3] in ("commander", "main")})
    twin = next((b for b in bought if b.commanders and b.commanders[0].oracle_id == lead[0].oracle_id), None)
    if twin and b_diff(mine, twin):
        plan.warnings.append(f"the page's buy link lists different cards: {b_diff(mine, twin)}")
    listed = len(plan.cards)
    _bonus(plan, named, colors, lambda m: "maybe")
    if (extra := plan.cards[listed:]) and len(extra) > MAX_BONUS and not pool:
        plan.cards = plan.cards[:listed]
        plan.warnings.append(f"the text names {len(extra)} more cards, a whole card pool: left out (--pool keeps them)")
    return plan


def b_diff(mine: Counter, twin: DeckList) -> str:
    """Differences between a visible list and the same page's buy link."""
    theirs = Counter()
    for q, c, _ in twin.cards:
        theirs[c.oracle_id] += q
    label = {c.oracle_id: c.name for _, c, _ in twin.cards}
    return ", ".join(f"{label.get(o, 'a card the link lacks')} {mine[o]}≠{theirs[o]}"
                     for o in mine | theirs if mine[o] != theirs[o] and o in label)


def move(plan: DeckPlan, names: Names, cards: Iterable[str], board: str | None) -> None:
    """Put the named cards on ``board`` (one copy when new), or drop them (None)."""
    for raw in cards:
        card = names.get(raw)
        if card is None:
            raise LookupError(f"no card named {raw!r}")
        hits = [c for c in plan.cards if c[1] == card.oracle_id and c[3] != "commander"]
        if board is None and not hits:
            raise LookupError(f"{card.name} isn't in {plan.name}")
        plan.cards = [c for c in plan.cards if c not in hits]
        plan.unsure = [u for u in plan.unsure if u["oracle_id"] != card.oracle_id]
        if board:
            plan.cards.append([sum(c[0] for c in hits) or 1, card.oracle_id, card.name, board])


# ---------- save ----------

def mark_saved(plans: Iterable[DeckPlan]) -> None:
    """Set each plan's ``saved`` to the deck its article has in THIS database: by
    source, by the note :func:`_add_into` leaves, or — decks saved before articles
    recorded a source — by the article's address in the deck's notes."""
    with db.connect() as conn:
        for p in plans:
            if p.skip:
                continue
            hit = None if p.into else decks.deck_find_by_source(_host(p.url), p.source_id, conn=conn)
            p.saved = hit.slug if hit else _noted(conn, _added_note(p), p.into)
            if p.saved is None and not p.into and p.source_id == p.url:
                p.saved = _noted(conn, p.url, None, "source IS NULL AND ")


def _added_note(p: DeckPlan) -> str:
    return f"Cards added from the article: {p.source_id}"


def _noted(conn, text: str, slug: str | None, where: str = "") -> str | None:
    """The oldest deck (or just ``slug``) whose notes hold ``text`` as whole words."""
    row = conn.execute(f"SELECT slug FROM decks WHERE {where}(? IS NULL OR slug = ?) AND "
                       "replace(coalesce(notes, ''), char(10), ' ') || ' ' LIKE ? ESCAPE '\\' "
                       "ORDER BY deck_id LIMIT 1", (slug, slug, f"%{_like(text)} %")).fetchone()
    return row[0] if row else None


def _like(s: str) -> str:
    return re.sub(r"([\\%_])", r"\\\1", s)


def _printings(oracle_ids: set[str]) -> dict[str, str]:
    """The printing to use per card: yours with the most free copies, else the
    first standard one; a card with no local printing is looked up in the bulk file."""
    pick, _, _ = deck_edit.usable_printings(oracle_ids)
    if missing := oracle_ids - pick.keys():
        rows = [r for r in scryfall.iter_bulk(scryfall.bulk_file("oracle_cards")) if r.get("oracle_id") in missing]
        with db.transaction() as conn:
            sets.upsert_lookup_cards(conn, rows)
        pick, _, _ = deck_edit.usable_printings(oracle_ids)
        for r in rows:
            pick.setdefault(r["oracle_id"], r["id"])
    if lost := oracle_ids - pick.keys():
        raise LookupError(f"no printing found for {len(lost)} card(s): {', '.join(sorted(lost))}")
    return pick


def save(plans: list[DeckPlan]) -> list[DeckPlan]:
    """Write every plan that isn't skipped or already saved, all or nothing, and
    read each deck back. Decklists only: never built, inventory untouched."""
    mark_saved(plans)
    todo = [p for p in plans if not p.skip and not p.saved]
    keys = Counter((p.source_id, p.into) for p in todo)
    if twice := [k[0] for k, n in keys.items() if n > 1]:
        raise ValueError(f"the plan holds the same deck twice: {', '.join(twice)}")
    if not todo:
        return []
    pick = _printings({c[1] for p in todo for c in p.cards})
    slugs: dict[int, str] = {}
    with db.transaction() as conn:
        db.require_cards(conn, list(pick.values()))
        for p in todo:
            slugs[id(p)] = _add_into(conn, p, pick) if p.into else _create(conn, p, pick)
    for p in todo:
        p.saved = slugs[id(p)]
    return todo


def _held(conn, slug: str) -> Counter:
    return Counter({(r[0], r[1]): r[2] for r in conn.execute(
        "SELECT c.oracle_id, x.board, SUM(x.count) FROM decks d JOIN deck_cards x "
        "ON x.deck_version_id = d.current_version_id JOIN cards c USING (scryfall_id) "
        "WHERE d.slug = ? GROUP BY 1, 2", (slug,))})


def _create(conn, p: DeckPlan, pick: dict[str, str]) -> str:
    name = p.name
    if conn.execute("SELECT 1 FROM decks WHERE name = ?", (name,)).fetchone() and p.list_title \
            and p.list_title not in name:
        name = f"{name} ({p.list_title})"
    slug = decks.unique_slug(conn, decks._slug(name) or "deck")
    what = f'deck "{p.list_title}"' if p.list_title else ("no decklist on the page; cards it names"
                                                        if p.kind == "discovery" else "decklist")
    decks.deck_create(slug, name, format="commander", author=p.author, source=_host(p.url),
                      source_deck_id=p.source_id, precon_state="deconstructed",
                      notes=f"From the article: {p.url} ({what})", conn=conn)
    for q, oid, _, board in p.cards:
        decks.deck_add_card(slug, pick[oid], board, "either", q, conn=conn)
    want = Counter()
    for q, oid, _, board in p.cards:
        want[(oid, board)] += q
    if _held(conn, slug) != want:
        raise RuntimeError(f"{name}: the saved deck doesn't match its plan; nothing was written")
    return slug


def _add_into(conn, p: DeckPlan, pick: dict[str, str]) -> str:
    row = conn.execute("SELECT source_precon_file_name, notes FROM decks WHERE slug = ?", (p.into,)).fetchone()
    if row is None:
        raise LookupError(f"no deck {p.into!r}")
    if row[0]:
        raise deck_edit.ReadOnlyDeck(f"{p.into} is a precon; copy it to edit it")
    want = _held(conn, p.into)
    have = {oid for oid, _ in want}
    p.cards = [[1, oid, name, "maybe"] for oid, name in {c[1]: c[2] for c in p.cards}.items()
               if oid not in have and name not in p.commanders]
    for q, oid, _, board in p.cards:
        decks.deck_add_card(p.into, pick[oid], board, "either", q, conn=conn)
        want[(oid, board)] += q
    conn.execute("UPDATE decks SET notes = ? WHERE slug = ?",
                 ("\n".join(filter(None, [row[1], _added_note(p)])), p.into))
    if _held(conn, p.into) != want:
        raise RuntimeError(f"{p.into}: the deck doesn't match the plan; nothing was written")
    return p.into


def to_json(plans: Iterable[DeckPlan]) -> list[dict]:
    return [asdict(p) for p in plans]


def from_json(rows: Iterable[dict]) -> list[DeckPlan]:
    return [DeckPlan(**r) for r in rows]
