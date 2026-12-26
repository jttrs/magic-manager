"""Card-function catalog: tag a card by what its text does, and find such cards.

The catalog (``config/card_functions.toml``) is DATA: a taxonomy of nuanced
card functions ("triggers when an opponent sacrifices", "cards leave your
graveyard", ...), each with

* local matchers (Python regexes over normalized oracle text) — read a card
  and tag it, with the clause that earned the tag as evidence;
* Scryfall search terms — find such cards on Scryfall; ``parity`` proves the
  query returns every card the local matchers tag (the query is the recall
  side, the local matchers the precision side);
* golden examples (``must`` / ``must_not``) and Tagger slugs to cross-check
  coverage against.

Each family declares a broad ``probe`` (``sacrific``) and ``ignore`` shapes
with reasons: every probe hit that no function and no ignore explains is
surfaced as UNEXPLAINED, so new wording (a new set, errata) shows up as a
review item instead of a silent miss. See ``docs/card-functions.md``.

The corpus is Scryfall's ``oracle_cards`` bulk file (one row per card, with
``card_faces`` text — the local ``cards`` table keeps no face text for
multi-face cards). Everything here is offline once the bulk file is cached.
"""
from __future__ import annotations

import collections
import functools
import json
import random
import re
import zlib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Iterable, Iterator

from . import config, scryfall

CATALOG_FILE = "card_functions.toml"
SCOPES = ("clause", "sentence", "keyword", "text")
ROLES = ("payoff", "enabler", "outlet", "group")

# Layouts that are not cards you put in a deck.
SKIP_LAYOUTS = frozenset({"token", "double_faced_token", "emblem", "art_series",
                          "vanguard", "scheme", "planar"})

# Appended to every Scryfall query so it searches the same corpus `corpus()` reads.
SCRYFALL_BASE = "game:paper -t:token -t:emblem include:extras"


class CatalogError(ValueError):
    """``config/card_functions.toml`` is malformed (the message names the entry)."""


# A data source the scripts read couldn't be fetched or parsed (Scryfall down,
# a missing, truncated or corrupt bulk file — a cut-off .gz raises EOFError,
# bad deflate data zlib.error) — the scripts exit EXIT_SOURCE on these, so
# "couldn't check" is never mistaken for "checked: needs attention".
SOURCE_ERRORS = (scryfall.ScryfallError, OSError, EOFError, zlib.error,
                 json.JSONDecodeError, UnicodeDecodeError)
EXIT_SOURCE = 3


# ---------------------------------------------------------------- the catalog

@dataclass(frozen=True)
class Rule:
    scope: str
    pattern: re.Pattern
    reason: str = ""
    # optional: the rule reads a card face only when its type line matches this
    # (a mana ability is ramp on a creature or artifact, not on a land)
    type: re.Pattern | None = None
    # ignores only: a real card with wording that ONLY this ignore explains —
    # its golden (drop the ignore and the card has an unexplained sentence)
    example: str = ""

    @property
    def source(self) -> str:
        return self.pattern.pattern

    @property
    def key(self) -> str:
        """Scope, pattern and type condition — what the catalog fingerprint hashes."""
        return f"{self.scope}:{self.pattern.pattern}" + (f"@{self.type.pattern}" if self.type else "")


@dataclass(frozen=True)
class Function:
    id: str
    family: str
    label: str
    about: str
    role: str
    match: tuple[Rule, ...]
    exclude: tuple[Rule, ...]
    scryfall: tuple[str, ...]
    tagger: tuple[str, ...]
    tagger_known_misses: dict[str, str]
    must: tuple[str, ...]
    must_not: tuple[str, ...]
    pairs_with: tuple[str, ...]
    implies: tuple[str, ...] = ()


@dataclass(frozen=True)
class Family:
    id: str
    label: str
    about: str
    probe: re.Pattern
    ignore: tuple[Rule, ...]


@dataclass(frozen=True)
class Catalog:
    version: int
    families: dict[str, Family]
    functions: dict[str, Function]

    def ancestors(self, fid: str) -> list[str]:
        """Declared functions above ``fid``, nearest first (families excluded)."""
        parts = fid.split(".")
        out = []
        for i in range(len(parts) - 1, 1, -1):
            pid = ".".join(parts[:i])
            if pid in self.functions:
                out.append(pid)
        return out

    def implied(self, fid: str) -> list[str]:
        """Everything a tag on ``fid`` also means: declared ancestors, the
        functions it ``implies`` (a 'whenever a player sacrifices' trigger also
        fires when YOU sacrifice), and theirs, nearest first."""
        out: list[str] = []
        todo = [fid]
        while todo:
            cur = todo.pop(0)
            for nxt in (*self.ancestors(cur), *self.functions[cur].implies):
                if nxt != fid and nxt not in out:
                    out.append(nxt)
                    todo.append(nxt)
        return out

    def in_family(self, family: str) -> list[Function]:
        return [f for f in self.functions.values() if f.family == family]

    def resolve(self, ref: str) -> list[str]:
        """Function ids named by ``ref``: an exact id, a family id, or an id
        prefix ending in ``.*`` (that function and everything below it)."""
        if ref in self.functions:
            return [ref]
        base = ref[:-2] if ref.endswith(".*") else ref
        hits = [fid for fid in self.functions
                if fid == base or fid.startswith(base + ".")]
        if not hits:
            raise LookupError(f"no card function {ref!r} in the catalog")
        return hits


def _compile(pattern: str, where: str) -> re.Pattern:
    try:
        return re.compile(pattern, re.IGNORECASE)
    except re.error as e:
        raise CatalogError(f"{where}: bad regex {pattern!r}: {e}") from e


def _rules(raw, where: str, *, need_reason: bool, need_example: bool = False) -> tuple[Rule, ...]:
    out = []
    for i, r in enumerate(raw or []):
        w = f"{where}[{i}]"
        if not isinstance(r, dict) or "pattern" not in r:
            raise CatalogError(f"{w}: needs a 'pattern'")
        scope = r.get("scope", "clause")
        if scope not in SCOPES:
            raise CatalogError(f"{w}: scope must be one of {SCOPES}, not {scope!r}")
        reason = str(r.get("reason") or "")
        if need_reason and not reason:
            raise CatalogError(f"{w}: needs a 'reason'")
        example = str(r.get("example") or "")
        if need_example and not example:
            raise CatalogError(f"{w}: needs an 'example' — a card only this ignore explains")
        typ = _compile(str(r["type"]), f"{w}.type") if r.get("type") else None
        out.append(Rule(scope, _compile(str(r["pattern"]), w), reason, typ, example))
    return tuple(out)


def parse_catalog(data: dict) -> Catalog:
    """Validate and compile a parsed catalog (raises :class:`CatalogError`)."""
    families: dict[str, Family] = {}
    for i, fam in enumerate(data.get("family") or []):
        fid = fam.get("id")
        w = f"family {fid or i}"
        if not fid or "." in fid:
            raise CatalogError(f"{w}: needs an 'id' without dots")
        if fid in families:
            raise CatalogError(f"{w}: declared twice")
        if not fam.get("probe"):
            raise CatalogError(f"{w}: needs a 'probe' regex")
        families[fid] = Family(
            fid, fam.get("label") or fid, fam.get("about") or "",
            _compile(fam["probe"], f"{w}.probe"),
            _rules(fam.get("ignore"), f"{w}.ignore", need_reason=True, need_example=True))
    functions: dict[str, Function] = {}
    for i, fn in enumerate(data.get("function") or []):
        fid = fn.get("id")
        w = f"function {fid or i}"
        if not fid or "." not in fid:
            raise CatalogError(f"{w}: needs an id like '<family>.<name>'")
        family = fid.split(".")[0]
        if family not in families:
            raise CatalogError(f"{w}: family {family!r} is not declared")
        if fid in functions:
            raise CatalogError(f"{w}: declared twice")
        role = fn.get("role", "payoff")
        if role not in ROLES:
            raise CatalogError(f"{w}: role must be one of {ROLES}, not {role!r}")
        if not fn.get("label"):
            raise CatalogError(f"{w}: needs a 'label'")
        ex = fn.get("examples") or {}
        functions[fid] = Function(
            id=fid, family=family, label=fn["label"], about=fn.get("about") or "",
            role=role,
            match=_rules(fn.get("match"), f"{w}.match", need_reason=False),
            exclude=_rules(fn.get("exclude"), f"{w}.exclude", need_reason=True),
            scryfall=tuple(fn.get("scryfall") or ()),
            tagger=tuple(fn.get("tagger") or ()),
            tagger_known_misses={str(k): str(v) for k, v in
                                 (fn.get("tagger_known_misses") or {}).items()},
            must=tuple(ex.get("must") or ()), must_not=tuple(ex.get("must_not") or ()),
            pairs_with=tuple(fn.get("pairs_with") or ()),
            implies=tuple(fn.get("implies") or ()),
        )
    # Known Tagger misses can also live in one readable table per function:
    # [tagger_known_misses."<function id>"] with "Card" = "reason" lines.
    for fid, misses in (data.get("tagger_known_misses") or {}).items():
        if fid not in functions:
            raise CatalogError(f"tagger_known_misses: {fid!r} is not a function")
        if not isinstance(misses, dict) or not all(isinstance(v, str) and v for v in misses.values()):
            raise CatalogError(f"tagger_known_misses.{fid}: needs \"Card\" = \"reason\" entries")
        functions[fid].tagger_known_misses.update({str(k): v for k, v in misses.items()})
    cat = Catalog(int(data.get("version") or 1), families, functions)
    for f in functions.values():
        if not f.match and not any(o.startswith(f.id + ".") for o in functions):
            raise CatalogError(f"function {f.id}: has no 'match' rules and no sub-functions")
        if f.match and not f.scryfall:
            raise CatalogError(f"function {f.id}: needs 'scryfall' terms (the search side)")
        for t in f.scryfall:
            if _regex_count(t) > MAX_QUERY_REGEXES:
                raise CatalogError(f"function {f.id}: scryfall term {t!r} has more than "
                                   f"{MAX_QUERY_REGEXES} regexes (Scryfall refuses it)")
        for ref in f.pairs_with:
            try:
                cat.resolve(ref)
            except LookupError:
                raise CatalogError(f"function {f.id}: pairs_with {ref!r} names nothing") from None
        for ref in f.implies:
            if ref not in functions or ref == f.id:
                raise CatalogError(f"function {f.id}: implies {ref!r} is not another function")
    return cat


def load_catalog(*, override: str | Path | None = None) -> Catalog:
    """The catalog from ``config/card_functions.toml`` (required)."""
    return parse_catalog(config.load_toml(CATALOG_FILE, override=override, required=True))


# ---------------------------------------------------------------- the corpus

@dataclass(frozen=True)
class Card:
    oracle_id: str
    name: str
    faces: tuple[tuple[str, str], ...]          # (face name, oracle text)
    type_line: str
    keywords: tuple[str, ...]
    color_identity: tuple[str, ...]
    mv: float
    commander_legal: bool
    edhrec_rank: int | None
    usd: str | None


_TOKEN_TYPE = re.compile(r"\b(?:Token|Emblem)\b")


def card_from_scryfall(row: dict) -> Card | None:
    """One Scryfall card object → :class:`Card` (``None`` for non-deck objects)."""
    if row.get("object", "card") != "card" or row.get("layout") in SKIP_LAYOUTS:
        return None
    faces = row.get("card_faces") or []
    oid = row.get("oracle_id") or next((f.get("oracle_id") for f in faces
                                        if f.get("oracle_id")), None)
    if not oid:
        return None
    if row.get("oracle_text") is not None and not (faces and all(
            "oracle_text" in f for f in faces)):
        texts = ((row.get("name") or "", row.get("oracle_text") or ""),)
    else:
        texts = tuple((f.get("name") or "", f.get("oracle_text") or "") for f in faces)
    type_line = row.get("type_line") or " // ".join(f.get("type_line") or "" for f in faces)
    if _TOKEN_TYPE.search(type_line):
        return None             # a token or emblem in any layout (Roles are 'flip'): -t:token -t:emblem
    return Card(
        oracle_id=oid, name=row.get("name") or "", faces=texts, type_line=type_line,
        keywords=tuple(row.get("keywords") or ()),
        color_identity=tuple(row.get("color_identity") or ()),
        mv=float(row.get("cmc") or 0),
        commander_legal=(row.get("legalities") or {}).get("commander") == "legal",
        edhrec_rank=row.get("edhrec_rank"),
        usd=(row.get("prices") or {}).get("usd"),
    )


# Vintage-legal on Magic Online, but not a paper card: the online name of "_____ Goblin".
_ONLINE_ONLY = frozenset({'"Name Sticker" Goblin'})


def is_paper(row: dict) -> bool:
    """Whether the card exists in paper. A bulk row is ONE printing picked by
    Scryfall, sometimes an online-only reprint of a paper card (Lotus Petal,
    the original dual lands), so its ``games`` alone isn't enough: a card
    Vintage or Commander knows about (legal, restricted or banned) is in paper."""
    if "paper" in (row.get("games") or ["paper"]):
        return True
    if row.get("name") in _ONLINE_ONLY:
        return False
    legal = row.get("legalities") or {}
    return any(legal.get(f, "not_legal") in ("legal", "restricted", "banned")
               for f in ("vintage", "commander"))


def corpus(path: Path | None = None, *, paper_only: bool = True) -> list[Card]:
    """Every deck card in the ``oracle_cards`` bulk file (fetched + cached via
    ``scryfall.bulk_file`` when ``path`` is not given)."""
    if path is None:
        path = scryfall.bulk_file("oracle_cards")
    out = []
    for row in scryfall.iter_bulk(path):
        if paper_only and not is_paper(row):
            continue
        card = card_from_scryfall(row)
        if card:
            out.append(card)
    return out


def by_name(cards: Iterable[Card]) -> dict[str, Card]:
    """Card lookup by full name and by each face name, case-insensitive. A full
    name always beats another card's face of that name (Replenish, not
    Eiganjo Dynastorian // Replenish); among faces the first card wins."""
    cards = list(cards)
    out: dict[str, Card] = {c.name.lower(): c for c in reversed(cards)}   # full names win
    for c in cards:
        for face, _ in c.faces:
            out.setdefault(face.lower(), c)
    return out


# ---------------------------------------------------------------- normalizing text

@dataclass(frozen=True)
class Text:
    """A card's text, split the way the matchers read it.

    ``sentences``: every sentence, granted (quoted) abilities as their own
    sentences; ``clauses``: ``(sentence index, trigger condition)`` pairs."""
    sentences: tuple[str, ...]
    clauses: tuple[tuple[int, str], ...]
    keywords: tuple[str, ...]
    face_of: tuple[int, ...] = ()      # each sentence's card-face index (() = one face)

    @property
    def full(self) -> str:
        """Every sentence, one per line — the unit a ``text``-scope rule reads,
        for a function stated across sentences ("Choose a creature card in a
        graveyard. Put it onto the battlefield.")."""
        return "\n".join(self.sentences)

    def spans(self) -> list[tuple[int, int]]:
        """Each sentence's ``(start, end)`` offset in :attr:`full`."""
        out, at = [], 0
        for s in self.sentences:
            out.append((at, at + len(s)))
            at += len(s) + 1
        return out


_REMINDER = re.compile(r"\s*\([^()]*\)")
_QUOTED = re.compile(r'"([^"]+)"')
# A granted ability in single quotes inside a quoted one ('{T}: Add {G}') — only
# when it opens like an ability, so apostrophes in words never split.
_SQUOTED = re.compile(r"(?:(?<=\s)|^)'((?:\{|Whenever |When |At )[^']*)'")
# Triggers also start mid-sentence in lowercase ("Until end of turn, whenever …").
_TRIGGER = re.compile(r"\b(?:[Ww]henever|[Ww]hen|At the beginning of|At)\b")
_ETB = ((re.compile(r"\benters the battlefield\b", re.I), "enters"),
        (re.compile(r"\benter the battlefield\b", re.I), "enter"),
        (re.compile(r"\bentered the battlefield\b", re.I), "entered"),
        (re.compile(r"\bentering the battlefield\b", re.I), "entering"))
_LIST_TAIL = re.compile(r"\s(?:and/or|and|or)\s")
_LIST_MID = re.compile(r"\s[^,.:\"]{1,40},\s(?:and/or|and|or)\s")
# an adjective run before the noun: "a nontoken, non-Angel creature"
_ADJ_LIST = re.compile(r"\snon-?[A-Za-z]+\b")


def _names(card: Card) -> list[str]:
    names = {card.name}
    for face, _ in card.faces:
        if face:
            names.add(face)
            short = face.split(",")[0].strip()
            # an odd quote mark is half of a quoted name ("Ach! Hans, Run!")
            if short != face and len(short) >= 2 and short.count('"') % 2 == 0:
                names.add(short)
    names.discard("")
    return sorted(names, key=len, reverse=True)


# A name can't stop on one of these ("Sharuum the", "Starke of", "That Which Was Taken").
_NAME_LINK = frozenset("a all an and at da de du each from in it of one that the this to von "
                       "when with you your &".split())
# Bare, these are a rank, colour or number, not a name; "Captain Kirk" still is one.
_TITLES = frozenset(
    "black blue green red white three five seven captain commander doctor dr. ensign general "
    "grand king lady lieutenant lord marshal master mr. mrs. ms. prince princess queen sir "
    "the".split())


def _legend_names(card: Card) -> list[str]:
    """The shorter names a legend may call itself by: any opening run of its
    name (Zurgo Helmsmasher → Zurgo, Tor Wauki the Younger → Tor Wauki), and a
    title with the surname (Captain James T. Kirk → Captain Kirk)."""
    types = card.type_line.split(" // ")
    names: set[str] = set()
    for i, (face, _) in enumerate(card.faces):
        if "Legendary" not in types[min(i, len(types) - 1)]:
            continue
        words = re.sub(r"\s*\([^()]*\)", "", face).split(",")[0].split()
        if not words or words[0] == "The":
            continue
        for n in range(1, len(words) + 1):
            if (words[n - 1].lower() not in _NAME_LINK
                    and not (n == 1 and words[0].lower() in _TITLES)):
                names.add(" ".join(words[:n]))
        if words[0].lower() in _TITLES and len(words) > 2:
            names.add(f"{words[0]} {words[-1]}")
    # Flash Thompson has flash
    keywords = [k.lower() + " " for k in card.keywords]
    return sorted((n for n in names if len(n) >= 2
                   and not any(k.startswith(n.lower() + " ") for k in keywords)),
                  key=len, reverse=True)


def _own_name_res(card: Card) -> tuple[re.Pattern[str], ...]:
    """What turns into CARDNAME. A shorter legend name also has to stand alone
    as a name, since many are creature types or everyday words: not "a Sliver
    card", "red Dragon creature", "Nissa's Chosen", "Marit Lage" or Space
    Beleren's "Space sculptor" (an ability Scryfall doesn't list)."""
    out = []
    names = _names(card)
    if names:
        names += ["the " + n[4:] for n in names if n.startswith("The ")]   # mid-sentence
        out.append(re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, names))
                              + r")(?!\w)(?! target\b)"))    # the card Exile: "Exile target …"
    short = _legend_names(card)
    if short:
        # Most of these words guard wording no card has yet; the tests pin them.
        out.append(re.compile(
            r"(?<![\w'’-])(?i:"
            r"(?<!\ba )(?<!\ban )(?<!\bX )(?<!\d )(?<!\bnamed )(?<!\bother )(?<!\banother )(?<!\beach )"
            r"(?<!\ball )(?<!\btarget )(?<!\bwhite )(?<!\bblue )(?<!\bblack )(?<!\bred )(?<!\bgreen )"
            r"(?<!\bcolorless )(?<!\bartifact )(?<!\bnontoken )(?<!\bcreate ))"
            r"(?:" + "|".join(map(re.escape, short)) + r")(?![\w-])(?!['’]s [A-Z])(?! [A-Z])"
            r"(?! (?:tokens?|cards?|creatures?|spells?|permanents?|planeswalkers?|you control|sculptor)\b)"))
    return tuple(out)


def _as_cardname(m: re.Match[str]) -> str:
    """A name's own full stop also ends the sentence it closes (S.N.O.T.)."""
    ends = m.group()[-1] in ".!" and re.match(r"\s*$|\s+[A-Z]", m.string[m.end():])
    return "CARDNAME" + (m.group()[-1] if ends else "")


def _clause_end(s: str, start: int) -> int:
    """End of the trigger condition that starts at ``start``: the first comma
    that isn't inside a serial list (``a creature, artifact, or land``) or an
    ``, or`` chain (``... dies, or a card leaves your graveyard``)."""
    i = start
    while True:
        j = s.find(",", i)
        stops = [k for k in (s.find(".", i), s.find('"', i)) if k != -1]
        stop = min(stops) if stops else len(s)
        if j == -1 or j > stop:
            return stop
        rest = s[j + 1:]
        if _LIST_TAIL.match(rest) or _LIST_MID.match(rest) or _ADJ_LIST.match(rest):
            i = j + 1
            continue
        return j


@functools.lru_cache(maxsize=50_000)      # every family reads the whole corpus again
def normalize(card: Card) -> Text:
    """The ONE text rule every matcher reads (see docs/card-functions.md §2):
    reminder text dropped, the card's own name (full, face, short; see
    :func:`_own_name_res`) →
    ``CARDNAME``, "enters the battlefield" folded to "enters", granted
    abilities in quotes split out as their own sentences, and each trigger's
    condition cut at the first comma outside a list / ``, or`` chain."""
    name_res = _own_name_res(card)
    sentences: list[str] = []
    face_of: list[int] = []
    for fi, (_, raw) in enumerate(card.faces):
        text = raw
        prev = None
        while prev != text:
            prev, text = text, _REMINDER.sub("", text)
        for name_re in name_res:
            text = name_re.sub(_as_cardname, text)
        for pat, repl in _ETB:
            text = pat.sub(repl, text)
        for line in text.split("\n"):
            quoted = _QUOTED.findall(line)
            quoted = [_SQUOTED.sub("'ABILITY'", q) for q in quoted] + [
                inner for q in quoted for inner in _SQUOTED.findall(q)]
            # the placeholder keeps a quoted ability's closing period, so the
            # host still splits into sentences after it
            host = _QUOTED.sub(lambda m: '"ABILITY"' + (
                "." if m.group(1).rstrip().endswith(".") else ""), line)
            for part in (host, *quoted):
                for s in re.split(r"(?<=[.!?])\s+", part.strip()):
                    if s.strip():
                        sentences.append(s.strip())
                        face_of.append(fi)
    clauses = []
    for i, s in enumerate(sentences):
        for m in _TRIGGER.finditer(s):
            clauses.append((i, s[m.start():_clause_end(s, m.start())].strip()))
    return Text(tuple(sentences), tuple(clauses), tuple(k.lower() for k in card.keywords),
                tuple(face_of))


@dataclass(frozen=True)
class Face:
    text: Text
    type_line: str


def card_faces(card: Card, text: Text | None = None) -> tuple[Face, ...]:
    """The card as its faces, each with its OWN text and type line — what every
    matcher reads. A double-faced card is two cards to the rules: its land back
    doesn't make its creature front a land, and one face's sentence never
    completes another's. Keywords are the whole card's (Scryfall lists them so)."""
    text = text or normalize(card)
    types = (card.type_line or "").split(" // ")
    if len(types) != len(card.faces):
        types = [card.type_line or ""] * len(card.faces)
    if len(card.faces) <= 1 or not text.face_of:
        return (Face(text, card.type_line or ""),)
    out = []
    for fi, typ in enumerate(types):
        at = {i: n for n, i in enumerate(i for i, f in enumerate(text.face_of) if f == fi)}
        out.append(Face(Text(tuple(text.sentences[i] for i in at),
                             tuple((at[i], c) for i, c in text.clauses if i in at),
                             text.keywords), typ.strip()))
    return tuple(out)


# ---------------------------------------------------------------- tagging

@dataclass(frozen=True)
class Evidence:
    function: str
    scope: str
    unit: str          # the clause / sentence / keyword that matched
    pattern: str       # the rule ('' when inherited from a sub-function)
    via: str = ""      # the sub-function this tag was propagated from


Units = dict[str, list[str]]     # scope → the units a rule of that scope reads


def _face_units(face: Face) -> Units:
    text = face.text
    return {"clause": [c for _, c in text.clauses], "sentence": list(text.sentences),
            "keyword": list(text.keywords), "text": [text.full], "type": [face.type_line]}


def _fits(rule: Rule, units: Units) -> bool:
    """The ONE type-condition gate: a rule with a ``type`` reads a face only
    when that face's type line (``units["type"]``) matches it."""
    return rule.type is None or any(rule.type.search(t) for t in units.get("type", ()))


# 'Whenever you sacrifice a Food,' / 'If you would create a token,' — what has
# to happen, up to the comma before the effect (an ability word may lead),
# with the 'if' that may follow the trigger ('When this enters, if you cast it,')
_CONDITION = re.compile(r"(?:[^,.]*— )?(?:when|whenever|if|at the beginning)\b[^,]*,(?: if\b[^,]*,)?", re.I)


def _effect_matches(fn: Function, rule: Rule, unit: str) -> Iterator[re.Match]:
    """``rule``'s matches in one unit that can earn the tag. The card does what
    an enabler or outlet says, so wording wholly inside a sentence's trigger
    or 'if' condition doesn't count: 'Whenever you sacrifice a Food, …' is a
    payoff, not something that makes you sacrifice. A rule that wants the
    condition itself matches through its comma."""
    end = 0
    if rule.scope == "sentence" and fn.role in ("enabler", "outlet"):
        cond = _CONDITION.match(unit)
        end = cond.end() - 1 if cond else 0
    # an empty match (a pattern of lookaheads) judges the whole sentence
    return (m for m in rule.pattern.finditer(unit) if not m.group(0) or m.end() > end)


def _judge(fn: Function, units: Units) -> tuple[Rule, str, Rule | None] | None:
    """The ONE match/exclude rule, shared by :func:`tag` and :func:`explain`:
    the first ``(rule, unit)`` match that no same-scope exclude rejects →
    ``(rule, unit, None)``; failing that, the first excluded match →
    ``(rule, unit, exclude)``; no match at all → ``None``."""
    excluded = None
    for rule in fn.match:
        if not _fits(rule, units):
            continue
        search = rule.pattern.search
        for unit in units.get(rule.scope, ()):
            # almost every (rule, unit) pair misses: one plain search settles it
            if search(unit) is None or next(_effect_matches(fn, rule, unit), None) is None:
                continue
            x = next((x for x in fn.exclude
                      if x.scope == rule.scope and _fits(x, units) and x.pattern.search(unit)), None)
            if x is None:
                return rule, unit, None
            excluded = excluded or (rule, unit, x)
    return excluded


def _evidence(fn: Function, rule: Rule, unit: str) -> str:
    """What to show for a match: the unit, or for a whole-face rule just the
    lines the match covers (one mana ability, not the whole card)."""
    m = next(_effect_matches(fn, rule, unit), None) if rule.scope == "text" else None
    if m is None or not m.group(0):
        return unit
    end = unit.find("\n", m.end())
    return unit[unit.rfind("\n", 0, m.start()) + 1:end if end >= 0 else len(unit)]


def tag(card: Card, catalog: Catalog, *, text: Text | None = None) -> dict[str, Evidence]:
    """Every function the card performs, with evidence; a tag also tags what
    it implies — declared ancestors and ``implies`` targets (``via`` names the
    function it came from)."""
    text = text or normalize(card)
    faces = [_face_units(f) for f in card_faces(card, text)]
    out: dict[str, Evidence] = {}
    for fn in catalog.functions.values():
        if fn.match:
            for units in faces:
                j = _judge(fn, units)
                if j and j[2] is None:
                    out[fn.id] = Evidence(fn.id, j[0].scope, _evidence(fn, j[0], j[1]), j[0].source)
                    break
    for fid in list(out):
        for anc in catalog.implied(fid):
            out.setdefault(anc, Evidence(anc, out[fid].scope, out[fid].unit, "", via=fid))
    return out


@dataclass(frozen=True)
class Overlap:
    """A tag earned only on wording a family ``ignore`` also describes.

    ``tag()`` never reads ignores (they only explain probe hits), so a match
    rule can tag a card its own family calls "not this function" — a leak
    (Doubling Season as a Treasure maker, a die roll as a death trigger). Most
    overlaps are intended (a fight spell's "target creature you control"), so
    each is signed off once, per card and function, in the drift baseline
    (``new_overlaps``): an unread one fails ``drift``."""
    function: str
    piece: str         # the matched text
    ignore: Rule       # the ignore whose match overlaps it


def _placed_units(text: Text) -> dict[str, list[tuple[str, int]]]:
    """Each scope's units with their start offset in :attr:`Text.full`, so
    matches from different scopes compare in one coordinate space. Keywords
    are not in the text: each gets its own space past its end."""
    spans = text.spans()
    clauses = []
    for si, clause in text.clauses:
        sentence = text.sentences[si]
        clauses.append((clause, spans[si][0] + max(sentence.find(clause), 0)))
    past = len(text.full) + 1
    return {"sentence": [(u, a) for u, (a, _) in zip(text.sentences, spans)],
            "clause": clauses, "text": [(text.full, 0)],
            "keyword": [(k, past * (i + 1)) for i, k in enumerate(text.keywords)]}


def overlaps(card: Card, catalog: Catalog, *, text: Text | None = None,
             tags: dict[str, Evidence] | None = None) -> list[Overlap]:
    """The card's direct tags whose EVERY match (no same-scope exclude
    rejecting its unit) overlaps a family ignore's match — each ignore read on
    units of its own scope, positions compared in the card's text; keyword
    ignores only for keyword rules. One :class:`Overlap` per such tag, naming
    its first match. ``tags`` = the card's ``tag()`` result, when at hand."""
    text = text or normalize(card)
    faces = [(_placed_units(f.text), {"type": [f.type_line]}) for f in card_faces(card, text)]
    ignored: dict[str, list[list[tuple[Rule, int, int]]]] = {}     # family → per face
    out = []
    for fid, ev in (tag(card, catalog, text=text) if tags is None else tags).items():
        if ev.via:
            continue
        fn = catalog.functions[fid]
        if fn.family not in ignored:
            ignored[fn.family] = [
                [(r, off + m.start(), off + m.end())
                 for r in catalog.families[fn.family].ignore if _fits(r, typed)
                 for unit, off in placed.get(r.scope, ())
                 for m in r.pattern.finditer(unit)] for placed, typed in faces]
        first = None
        for (rule, piece, a, b), spans in _kept_matches(fn, faces, ignored[fn.family]):
            ig = next((r for r, i, j in spans
                       if (r.scope == "keyword") == (rule.scope == "keyword")
                       and i < b and a < j), None)
            if ig is None:
                break                   # a match outside the ignored wording: not an overlap
            first = first or (piece, ig)
        else:
            if first:
                out.append(Overlap(fid, first[0], first[1]))
    return out


def _kept_matches(fn: Function, faces, spans_by_face):
    """Every match of ``fn``'s rules that no same-scope exclude rejects, as
    ``((rule, matched text, start, end), that face's ignore spans)``."""
    for (placed, typed), spans in zip(faces, spans_by_face):
        for rule in fn.match:
            if not _fits(rule, typed):
                continue
            for unit, off in placed.get(rule.scope, ()):
                if any(x.scope == rule.scope and _fits(x, typed) and x.pattern.search(unit)
                       for x in fn.exclude):
                    continue
                for m in _effect_matches(fn, rule, unit):
                    yield (rule, m.group(0), off + m.start(), off + m.end()), spans


def tag_all(cards: Iterable[Card], catalog: Catalog) -> dict[str, dict[str, Evidence]]:
    """``{oracle_id: {function_id: Evidence}}`` for every card that has a tag."""
    out = {}
    for c in cards:
        t = tag(c, catalog)
        if t:
            out[c.oracle_id] = t
    return out


# ---------------------------------------------------------------- probes (what's unexplained)

@dataclass(frozen=True)
class ProbeHit:
    sentence: str
    status: str        # matched | excluded | ignored | unexplained
    by: str            # function id, or the ignore / exclude reason


def explain(card: Card, catalog: Catalog, family: str, *,
            text: Text | None = None) -> list[ProbeHit]:
    """Every sentence the family's probe hits, and what accounts for it.

    Each sentence is judged on its own units: its clauses, the sentence, and
    only the card keywords the sentence names (a card's echo doesn't explain
    an unrelated sacrifice sentence). ``matched`` = a function tags it;
    ``excluded`` = only an exclude matched AND the card carries some tag of
    this family; ``ignored`` = a family ignore; else ``unexplained`` — which
    includes an exclude-only sentence on a card with no family tag, since the
    exclude says what the sentence is NOT, not what it is."""
    fam = catalog.families[family]
    text = text or normalize(card)
    if not any(fam.probe.search(s) for s in text.sentences):
        return []
    fns = [f for f in catalog.in_family(family) if f.match]

    @functools.cache
    def family_tagged() -> bool:
        # every function: another family's may imply one of this family's. Only
        # an exclude-only sentence asks, so most cards never pay for it
        tags = tag(card, catalog, text=text)
        return any(f.id in tags for f in catalog.in_family(family))

    return [h for face in card_faces(card, text)
            for h in _explain_face(face, fam, fns, family_tagged)]


def _explain_face(face: Face, fam: Family, fns: list[Function],
                  family_tagged: Callable[[], bool]) -> list[ProbeHit]:
    text = face.text
    clauses_of: dict[int, list[str]] = collections.defaultdict(list)
    for i, c in text.clauses:
        clauses_of[i].append(c)
    full, spans = text.full, text.spans()

    typed: Units = {"type": [face.type_line]}

    def overlaps(rules: Iterable[Rule], a: int, b: int) -> bool:
        return any(m.start() < b and a < m.end()
                   for r in rules if r.scope == "text" and _fits(r, typed)
                   for m in r.pattern.finditer(full))

    out = []
    for i, s in enumerate(text.sentences):
        if not fam.probe.search(s):
            continue
        a, b = spans[i]
        units: Units = {
            "sentence": [s], "clause": clauses_of.get(i, []), "type": [face.type_line],
            "keyword": [k for k in text.keywords
                        if re.search(r"\b" + re.escape(k) + r"\b", s, re.I)]}
        matched, excluded = None, None
        for fn in fns:
            # a text-scope rule speaks for this sentence only where its match spans it
            j = _judge(fn, {**units, "text": [full] if overlaps((*fn.match, *fn.exclude), a, b) else []})
            if j and j[2] is None:
                matched = fn.id
                break
            if j and excluded is None:
                excluded = f"{fn.id}: {j[2].reason}"
        units["text"] = [full] if overlaps(fam.ignore, a, b) else []
        ig = None if matched else next(
            (r for r in fam.ignore
             if _fits(r, units) and any(r.pattern.search(u) for u in units[r.scope])), None)
        if matched:
            out.append(ProbeHit(s, "matched", matched))
        elif excluded and family_tagged():
            out.append(ProbeHit(s, "excluded", excluded))
        elif ig:
            out.append(ProbeHit(s, "ignored", ig.reason))
        else:
            out.append(ProbeHit(s, "unexplained", f"only excluded — {excluded}" if excluded else ""))
    return out


_SHAPE_SUBS = (
    (re.compile(r"^•\s*"), ""),
    (re.compile(r"\{[^}]+\}"), "{M}"),
    (re.compile(r"(?:\{M\}(?:,\s*)?)+"), "{M} "),
    (re.compile(r"\b(?:\d+|X|one|two|three|four|five|six|seven|ten|half)\b"), "N"),
    (re.compile(r"\b(?:non)?(?:creatures?|artifacts?|enchantments?|lands?|planeswalkers?|"
                r"permanents?|battles?|tokens?|Foods?|Clues?|Treasures?|Blood|Maps?|"
                r"Powerstones?|Equipment|Auras?|Vehicles?|Sagas?)\b", re.I), "OBJ"),
    (re.compile(r"\b(?:a|an|one or more|that|those)\b", re.I), "*"),
    (re.compile(r"\b(?!(?:CARDNAME|OBJ|N)\b)[A-Z][a-z']+\b"),
     lambda m: m.group(0) if m.group(0).lower() in _KEEP_WORDS else "Xx"),
    (re.compile(r"(?:\* ?){2,}"), "* "),
    (re.compile(r"(?:OBJ(?:,? or |,? and/or |, | )?){2,}"), "OBJ "),
    (re.compile(r"\s{2,}"), " "),
)
_KEEP_WORDS = frozenset(
    "whenever when at if as sacrifice sacrifices sacrificed each target you return put exile "
    "create draw destroy landfall until choose for then search activate spend this another "
    "other it its they them their player players opponent opponents enchanted equipped "
    "flashback emerge casualty exploit bargain offering devour annihilator".split())


def _segment(sentence: str, probe: re.Pattern) -> str:
    """The part of a sentence that carries the probe hit: an activated
    ability's cost (``Sacrifice a creature:``), or the trigger condition plus
    the comma-separated piece holding the hit."""
    m = probe.search(sentence)
    if m is None:
        return sentence
    colon = sentence.find(":")
    if 0 <= colon and m.start() < colon and not _TRIGGER.match(sentence):
        cost = sentence[:colon]
        part = next((p for p in re.split(r",\s*", cost) if probe.search(p)), cost)
        return f"COST[{part}]:"
    pieces = re.split(r"(?<=[,:—])\s+", sentence)
    hit = next((p for p in pieces if probe.search(p)), sentence)
    lead = ""
    t = _TRIGGER.match(sentence)
    if t:
        lead = sentence[:_clause_end(sentence, 0)].strip()
        if probe.search(lead):
            return lead + " …"
        lead += " … "
    elif pieces and pieces[0] is not hit and pieces[0].startswith(("As ", "If ")):
        lead = pieces[0] + " … "
    return lead + hit.rstrip(".")


def shape(sentence: str, probe: re.Pattern | None = None) -> str:
    """A sentence generalized so wording variants cluster (``mine``): only the
    probe's segment is kept (:func:`_segment`), then numbers, mana, object
    words, articles and proper nouns are folded."""
    s = _segment(sentence, probe) if probe is not None else sentence
    for pat, repl in _SHAPE_SUBS:
        s = pat.sub(repl, s)
    return s.strip()[:160]


@dataclass
class Shape:
    shape: str
    count: int = 0
    status: collections.Counter = field(default_factory=collections.Counter)
    examples: list[tuple[str, str]] = field(default_factory=list)   # (card, sentence)


def mine(cards: Iterable[Card], catalog: Catalog, family: str, *,
         examples: int = 3) -> list[Shape]:
    """Cluster every probe hit of ``family`` by wording shape, most common first."""
    shapes: dict[str, Shape] = {}
    probe = catalog.families[family].probe
    for c in cards:
        for h in explain(c, catalog, family):
            k = shape(h.sentence, probe)
            sh = shapes.setdefault(k, Shape(k))
            sh.count += 1
            sh.status[h.status] += 1
            if len(sh.examples) < examples:
                sh.examples.append((c.name, h.sentence))
    return sorted(shapes.values(), key=lambda s: (-s.count, s.shape))


def mine_probe(cards: Iterable[Card], probe: str, *, examples: int = 3) -> list[Shape]:
    """Like :func:`mine` but for an ad-hoc probe regex (no catalog statuses)."""
    pat = _compile(probe, "probe")
    shapes: dict[str, Shape] = {}
    for c in cards:
        for s in normalize(c).sentences:
            if pat.search(s):
                k = shape(s, pat)
                sh = shapes.setdefault(k, Shape(k))
                sh.count += 1
                if len(sh.examples) < examples:
                    sh.examples.append((c.name, s))
    return sorted(shapes.values(), key=lambda s: (-s.count, s.shape))


# ---------------------------------------------------------------- the Scryfall side

# Scryfall answers 400 to a query holding more than 6 regexes (measured
# 2026-12: 6 `o:/…/` pass, 7 fail, at any length), so a function's terms are
# run in batches of at most MAX_QUERY_REGEXES regexes and MAX_QUERY_TERMS_CHARS
# characters, and one term may hold at most MAX_QUERY_REGEXES (a catalog error).
MAX_QUERY_REGEXES = 6
MAX_QUERY_TERMS_CHARS = 500
# A regex too complex for Scryfall is IGNORED, not refused (measured 2026-12 —
# a 166-character alternation-heavy regex, a 258-character one; a
# 190-character simple one was fine). Alone, such a term matches every card
# (~33k paper cards); OR'd with others it silently adds nothing. No function's
# real result comes near this total, so parity counts each term alone first
# and reports the ones above it instead of searching with them.
IGNORED_QUERY_TOTAL = 15000
# One Scryfall regex atom: a keyword, ``:``, then ``/…/`` (escaped slashes
# kept). Counting atoms, not ``:/`` pairs, so a regex ending in ``:`` counts once.
_REGEX_ATOM = re.compile(r"-?\b[a-z]+:/(?:\\.|[^/\\])*/")


def _regex_atoms(term: str) -> list[str]:
    return _REGEX_ATOM.findall(term)


def _regex_count(term: str) -> int:
    return len(_regex_atoms(term))


def scryfall_query(fn: Function) -> str:
    """The Scryfall search for a function: its terms OR'd, over the corpus base."""
    terms = " or ".join(fn.scryfall)
    return f"({terms}) {SCRYFALL_BASE}"


def _query(terms: Iterable[str]) -> str:
    return f"({' or '.join(terms)}) {SCRYFALL_BASE}"


def _term_batches(terms: Iterable[str], limit: int = MAX_QUERY_TERMS_CHARS,
                  regexes: int = MAX_QUERY_REGEXES) -> list[list[str]]:
    batches: list[list[str]] = []
    size = count = 0
    for t in terms:
        n = _regex_count(t)
        if batches and size + len(t) + 4 <= limit and count + n <= regexes:
            batches[-1].append(t)
            size += len(t) + 4
            count += n
        else:
            batches.append([t])
            size, count = len(t), n
    return batches


def scryfall_queries(fn: Function, limit: int = MAX_QUERY_TERMS_CHARS,
                     regexes: int = MAX_QUERY_REGEXES) -> list[str]:
    """``scryfall_query`` split into batches Scryfall accepts: each ORs whole
    terms up to ``regexes`` regexes and ``limit`` characters (a longer single
    term runs alone). The union of their results is the function's result."""
    return [_query(b) for b in _term_batches(fn.scryfall, limit, regexes)]


def _row_oid(row: dict) -> str | None:
    return row.get("oracle_id") or next(
        (f.get("oracle_id") for f in row.get("card_faces") or [] if f.get("oracle_id")), None)


@dataclass(frozen=True)
class Parity:
    function: str
    query: str
    query_total: int
    local_total: int
    missing_from_query: tuple[str, ...]    # names the local tagger finds, Scryfall doesn't
    query_only: int                        # Scryfall finds, local tagger doesn't (expected noise)
    query_only_sample: tuple[str, ...]
    ignored_terms: tuple[str, ...] = ()    # terms Scryfall silently dropped (matched everything)


def parity(fn: Function, tagged: dict[str, dict[str, Evidence]], cards: dict[str, Card], *,
           search: Callable[..., Iterable[dict]] | None = None,
           count: Callable[[str], int] | None = None, sample: int = 10) -> Parity:
    """Run the function's Scryfall query (in ``scryfall_queries`` batches)
    and compare the union with the local tags.

    ``count`` (a query's total, one page) guards against a regex Scryfall
    silently ignores: each regex atom of each term is counted alone first, and
    a term holding one whose total passes ``IGNORED_QUERY_TOTAL`` is reported,
    not searched (OR'd, it would quietly add nothing; AND'd inside a compound
    term, it would quietly widen the term). ``query`` is the batches that ran. It defaults to ``scryfall.search_total`` when
    ``search`` is the real search too; an injected ``search`` without
    ``count`` skips the guard."""
    if search is None:
        search = scryfall.search
        count = count or scryfall.search_total
    found: dict[str, str] = {}
    ignored: list[str] = []

    def run(query: str) -> None:
        for row in search(query):
            oid = _row_oid(row)
            if oid:
                found[oid] = row.get("name") or oid

    terms = list(fn.scryfall)
    if count is not None:
        totals: dict[str, int] = {}

        def too_broad(atom: str) -> bool:
            if atom not in totals:
                totals[atom] = count(_query([atom.lstrip("-")]))
            return totals[atom] > IGNORED_QUERY_TOTAL

        ignored = [t for t in terms if any(too_broad(a) for a in _regex_atoms(t) or [t])]
        terms = [t for t in terms if t not in ignored]
    queries = [_query(b) for b in _term_batches(terms)]
    for query in queries:
        run(query)
    q = "\n".join(queries)
    local = {oid for oid, t in tagged.items() if fn.id in t and not t[fn.id].via}
    missing = sorted(cards[o].name for o in local - found.keys() if o in cards)
    only = sorted(found[o] for o in found.keys() - local)
    return Parity(fn.id, q, len(found), len(local), tuple(missing), len(only),
                  tuple(only[:sample]), tuple(ignored))


# ---------------------------------------------------------------- Tagger cross-check

def tagger_index(slugs: Iterable[str], path: Path | None = None) -> dict[str, frozenset[str]]:
    """``{slug: oracle ids}`` from Scryfall's ``oracle_tags`` bulk file (fetched
    + cached via ``scryfall.bulk_file`` when ``path`` is not given)."""
    want = set(slugs)
    if not want:
        return {}
    if path is None:
        path = scryfall.bulk_file("oracle_tags")
    out: dict[str, frozenset[str]] = {}
    for row in scryfall.iter_bulk(path):
        if row.get("slug") in want:
            out[row["slug"]] = frozenset(t["oracle_id"] for t in row.get("taggings") or []
                                         if t.get("oracle_id"))
    return out


# ---------------------------------------------------------------- coverage

def ignore_needed(card: Card, catalog: Catalog, family: str, index: int) -> bool:
    """Whether a sentence on ``card`` is explained by the family's ignore
    number ``index`` and by nothing else: dropping the ignore leaves more of
    the card unexplained. Every ignore's ``example`` must pass — an ignore
    nothing depends on is either dead or hidden by a wider one."""
    fam = catalog.families[family]
    without = replace(catalog, families={**catalog.families, family: replace(
        fam, ignore=fam.ignore[:index] + fam.ignore[index + 1:])})
    text = normalize(card)

    def open_hits(cat: Catalog) -> int:
        return sum(h.status == "unexplained" for h in explain(card, cat, family, text=text))
    return open_hits(without) > open_hits(catalog)


@dataclass
class FunctionCoverage:
    function: Function
    hits: int
    must_failed: list[str]           # golden cards the function did NOT tag
    must_not_failed: list[str]       # golden cards it tagged but shouldn't
    unknown_examples: list[str]      # example names not in the corpus
    tagger_missed: list[str]         # Tagger-tagged, not caught, not explained
    tagger_explained: int
    tagger_extra: int                # caught, not in any of its Tagger slugs
    sample: list[tuple[str, str]]    # (card, evidence unit)
    parity: Parity | None = None
    tagger_unknown: list[str] = field(default_factory=list)  # listed slugs absent from Tagger
    # Tagger misses counted as explained only because every probe hit on the
    # card is a family ignore — listed so a miss whose real wording the probe
    # never sees doesn't stay hidden (they don't fail coverage)
    tagger_ignored: list[str] = field(default_factory=list)
    # tags earned only on wording a family ignore also describes — a leak or an
    # intended overlap — that the drift baseline hasn't signed off (drift, not
    # coverage, fails on them): (card, matched text, the ignore's reason)
    on_ignored: list[tuple[str, str, str]] = field(default_factory=list)
    overlaps_accepted: int = 0       # the signed-off ones


@dataclass
class FamilyCoverage:
    family: Family
    probe_hits: int
    status: collections.Counter
    unexplained: list[Shape]
    # (ignore's reason, its example): the example isn't in the corpus, or
    # something else explains it too
    bad_ignores: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class Coverage:
    cards: int
    functions: list[FunctionCoverage]
    families: list[FamilyCoverage]

    @property
    def clean(self) -> bool:
        return all(not (f.must_failed or f.must_not_failed or f.unknown_examples
                        or f.tagger_missed or f.tagger_unknown
                        or (f.parity and (f.parity.missing_from_query
                                          or f.parity.ignored_terms)))
                   for f in self.functions) and all(
                       not (f.unexplained or f.bad_ignores) for f in self.families)


def _ignored_only(card: Card, catalog: Catalog, family: str) -> bool:
    """A Tagger miss the family already accounts for: every sentence its probe
    hits on the card is covered by a family ``ignore`` (with its reason) — a
    delayed trigger on a targeted creature, a replacement effect, …"""
    hits = explain(card, catalog, family)
    return bool(hits) and all(h.status == "ignored" for h in hits)


def coverage(cards: list[Card], catalog: Catalog, *, families: Iterable[str] | None = None,
             tagger: dict[str, frozenset[str]] | None = None, sample: int = 8,
             seed: int = 7, search: Callable[..., Iterable[dict]] | None = None,
             count: Callable[[str], int] | None = None,
             scryfall_parity: bool = False,
             accepted: dict[str, list[str]] | None = None) -> Coverage:
    """The full check behind ``scripts/function_coverage.py``.

    ``accepted`` is the drift baseline's signed-off ``overlaps`` (oracle id →
    functions); only the others are listed.

    ``tagger`` is the ``tagger_index`` of the catalog's slugs; ``None`` skips
    the Tagger cross-check. When given, a slug a function lists that the index
    lacks (renamed or removed upstream) fails coverage — it would otherwise
    disable that cross-check silently."""
    fams = list(families or catalog.families)
    for f in fams:
        if f not in catalog.families:
            raise LookupError(f"no card-function family {f!r}")
    by_oid = {c.oracle_id: c for c in cards}
    names = by_name(cards)
    tagged = tag_all(cards, catalog)
    on_ignored: dict[str, list[tuple[str, str, str]]] = collections.defaultdict(list)
    signed: collections.Counter = collections.Counter()
    accepted = accepted or {}
    for c in cards:
        if c.oracle_id in tagged:
            for o in overlaps(c, catalog, tags=tagged[c.oracle_id]):
                if o.function in accepted.get(c.oracle_id, ()):
                    signed[o.function] += 1
                else:
                    on_ignored[o.function].append((c.name, o.piece, o.ignore.reason))
    rng = random.Random(seed)
    checked_tagger = tagger is not None
    tagger = tagger or {}
    # A Tagger slug is usually broader than one function, so each slug is
    # checked against everything the functions that list it catch together
    # (in any family); its misses are reported once, on the first CHECKED
    # function that lists it.
    slug_fns: dict[str, list[Function]] = collections.defaultdict(list)
    owner: dict[str, str] = {}
    for fn in catalog.functions.values():
        for slug in fn.tagger:
            slug_fns[slug].append(fn)
            if fn.family in fams:
                owner.setdefault(slug, fn.id)
    fcov = []
    for fn in catalog.functions.values():
        if fn.family not in fams:
            continue
        hit_ids = [o for o, t in tagged.items() if fn.id in t]
        unknown = [n for n in (*fn.must, *fn.must_not) if n.lower() not in names]
        must_failed = [n for n in fn.must if n.lower() in names
                       and fn.id not in tagged.get(names[n.lower()].oracle_id, {})]
        must_not_failed = [n for n in fn.must_not if n.lower() in names
                           and fn.id in tagged.get(names[n.lower()].oracle_id, {})]
        tagged_by_slug = frozenset().union(*(tagger.get(s, frozenset()) for s in fn.tagger))
        missed, ignored, explained = [], [], 0
        for slug in fn.tagger:
            if owner.get(slug) != fn.id:
                continue
            caught = {o for o, t in tagged.items() if any(f.id in t for f in slug_fns[slug])}
            known = {n for f in slug_fns[slug] for n in f.tagger_known_misses}
            for oid in sorted(tagger.get(slug, frozenset()) - caught,
                              key=lambda o: by_oid[o].name if o in by_oid else o):
                if oid not in by_oid:
                    continue            # not a paper deck card
                if by_oid[oid].name in known:
                    explained += 1
                elif _ignored_only(by_oid[oid], catalog, fn.family):
                    explained += 1
                    if by_oid[oid].name not in ignored:
                        ignored.append(by_oid[oid].name)
                elif by_oid[oid].name not in missed:
                    missed.append(by_oid[oid].name)
        picks = rng.sample(hit_ids, min(sample, len(hit_ids)))
        fcov.append(FunctionCoverage(
            fn, len(hit_ids), must_failed, must_not_failed, unknown, missed, explained,
            len(set(hit_ids) - tagged_by_slug) if fn.tagger else 0,
            [(by_oid[o].name, tagged[o][fn.id].unit) for o in picks],
            parity(fn, tagged, by_oid, search=search, count=count) if scryfall_parity and fn.match else None,
            [s for s in fn.tagger if s not in tagger] if checked_tagger else [], ignored,
            sorted(on_ignored.get(fn.id, [])), signed[fn.id]))
    famcov = []
    for f in fams:
        status: collections.Counter = collections.Counter()
        shapes = mine(cards, catalog, f)
        for sh in shapes:
            status.update(sh.status)
        famcov.append(FamilyCoverage(catalog.families[f], sum(status.values()), status,
                                     [s for s in shapes if s.status.get("unexplained")],
                                     [(r.reason, r.example)
                                      for i, r in enumerate(catalog.families[f].ignore)
                                      if r.example.lower() not in names or not ignore_needed(
                                          names[r.example.lower()], catalog, f, i)]))
    return Coverage(len(cards), fcov, famcov)


# ---------------------------------------------------------------- use cases: search, similar, commander
#
# Read-side helpers over ``tag_all``'s result, shared by the function_* scripts
# (and later the web app). All offline: the corpus and the catalog are the input.

COLORS = "WUBRG"


@dataclass(frozen=True)
class Tagged:
    """The corpus, tagged once: what every use case reads."""
    catalog: Catalog
    cards: list[Card]
    by_oid: dict[str, Card]
    tags: dict[str, dict[str, Evidence]]      # tag_all's result


def load_tagged(path: Path | None = None, *, catalog: Catalog | None = None) -> Tagged:
    """Read the corpus (``path`` or the cached bulk file) and tag every card
    (about a minute on the full corpus)."""
    catalog = catalog or load_catalog()
    cards = corpus(path)
    return Tagged(catalog, cards, {c.oracle_id: c for c in cards}, tag_all(cards, catalog))


def find_card(ref: str, cards: Iterable[Card]) -> Card:
    """One card by name: exact full name, else exact face name (refused when
    several cards share that face), else the only name containing ``ref``
    (any case). ``LookupError`` names the candidates otherwise."""
    cards = list(cards)
    index = by_name(cards)
    key = ref.strip().lower()
    if not key:
        raise LookupError("no card name given")
    full = [c for c in cards if c.name.lower() == key]
    if full:
        return full[0]
    faces = sorted({c.name for c in cards if any(f.lower() == key for f, _ in c.faces)})
    if len(faces) > 1:
        raise LookupError(f"{ref!r} is a face of several cards: {'; '.join(faces)}")
    if faces:
        return index[faces[0].lower()]
    hits = sorted({c.name for c in cards if key and key in c.name.lower()})
    if len(hits) == 1:
        return index[hits[0].lower()]
    if hits:
        more = f" (+{len(hits) - 8} more)" if len(hits) > 8 else ""
        raise LookupError(f"{ref!r} matches several cards: {'; '.join(hits[:8])}{more}")
    import difflib
    close = difflib.get_close_matches(key, list(index), n=5, cutoff=0.6)
    hint = f" — did you mean: {'; '.join(index[c].name for c in close)}?" if close else ""
    raise LookupError(f"no card named {ref!r}{hint}")


def resolve_functions(refs: Iterable[str], catalog: Catalog) -> list[str]:
    """Function ids from user input (exact ids, group ids included).
    ``LookupError`` suggests close ids, or a family's groups for a family id."""
    out: list[str] = []
    for ref in refs:
        ref = ref.strip()
        if ref in catalog.functions:
            if ref not in out:
                out.append(ref)
            continue
        if ref in catalog.families:
            groups = [f.id for f in catalog.in_family(ref) if f.id.count(".") == 1]
            raise LookupError(f"{ref!r} is a family — name one of its groups or functions: "
                              + ", ".join(groups))
        import difflib
        close = difflib.get_close_matches(ref, list(catalog.functions), n=5, cutoff=0.5)
        hint = f" — did you mean: {', '.join(close)}?" if close else ""
        raise LookupError(f"no card function {ref!r}{hint}")
    return out


def parse_colors(value: str) -> frozenset[str]:
    """``'wb'`` → {W, B}; ``'c'`` (or empty) = colorless."""
    v = value.strip().upper()
    if v in ("", "C"):
        return frozenset()
    bad = sorted(set(v) - set(COLORS))
    if bad:
        raise ValueError(f"colour identity {value!r}: use WUBRG letters or C (bad: {''.join(bad)})")
    return frozenset(v)


@dataclass(frozen=True)
class Filters:
    """Which cards a listing keeps. ``colors`` = colour identity within these
    (None: any)."""
    colors: frozenset[str] | None = None
    commander_legal: bool = False
    mv_max: float | None = None
    type_contains: str | None = None

    def allows(self, card: Card) -> bool:
        if self.colors is not None and not set(card.color_identity) <= self.colors:
            return False
        if self.commander_legal and not card.commander_legal:
            return False
        if self.mv_max is not None and card.mv > self.mv_max:
            return False
        if self.type_contains and self.type_contains.lower() not in card.type_line.lower():
            return False
        return True


def rank_key(card: Card) -> tuple:
    """Most played first (EDHREC rank; unranked last), then name."""
    return (card.edhrec_rank is None, card.edhrec_rank or 0, card.name)


@dataclass(frozen=True)
class Hit:
    card: Card
    evidence: dict[str, Evidence]      # the requested functions it has → why


def search(fn_ids: Iterable[str], tagged: dict[str, dict[str, Evidence]],
           cards: dict[str, Card], filters: Filters = Filters(), *,
           match_all: bool = True, exclude: Iterable[str] = ()) -> list[Hit]:
    """Cards tagged with every (``match_all``) or any of ``fn_ids``, filtered,
    most played first. ``cards`` is keyed by oracle id; ``exclude`` = oracle ids."""
    want = list(fn_ids)
    skip = set(exclude)
    out = []
    for oid, tags in tagged.items():
        have = {f: tags[f] for f in want if f in tags}
        if not have or (match_all and len(have) < len(want)) or oid in skip:
            continue
        card = cards.get(oid)
        if card and filters.allows(card):
            out.append(Hit(card, have))
    return sorted(out, key=lambda h: rank_key(h.card))


# A function the card's own text earns counts fully; one it only inherits (a
# group, or an ``implies`` target) counts half — so two cards that share a leaf
# are more alike than two that share only its group.
DIRECT_WEIGHT = 1.0
INHERITED_WEIGHT = 0.5


def function_weights(tags: dict[str, Evidence]) -> dict[str, float]:
    return {f: INHERITED_WEIGHT if e.via else DIRECT_WEIGHT for f, e in tags.items()}


@dataclass(frozen=True)
class Similar:
    card: Card
    score: float                       # weighted Jaccard, 0–1
    shared: tuple[str, ...]            # functions both cards' text earns directly
    only_target: tuple[str, ...]       # the target's direct functions this card lacks


def similar(target: Card, tagged: dict[str, dict[str, Evidence]], cards: dict[str, Card],
            catalog: Catalog, filters: Filters = Filters(), *,
            min_score: float = 0.0) -> list[Similar]:
    """Cards whose functions overlap the target's, by weighted Jaccard
    (``function_weights``), best first, then most played. Empty when the
    target has no catalogued function."""
    mine_t = tagged.get(target.oracle_id) or tag(target, catalog)
    if not mine_t:
        return []
    wa = function_weights(mine_t)
    direct_a = {f for f, e in mine_t.items() if not e.via}
    out = []
    for oid, tags in tagged.items():
        if oid == target.oracle_id:
            continue
        card = cards.get(oid)
        if not card or not filters.allows(card):
            continue
        wb = function_weights(tags)
        common = wa.keys() & wb.keys()
        if not common:
            continue
        inter = sum(min(wa[f], wb[f]) for f in common)
        union = sum(max(wa.get(f, 0.0), wb.get(f, 0.0)) for f in wa.keys() | wb.keys())
        score = inter / union
        if score <= 0 or score < min_score:
            continue
        direct_b = {f for f, e in tags.items() if not e.via}
        out.append(Similar(card, round(score, 3), tuple(sorted(direct_a & direct_b)),
                           tuple(sorted(direct_a - direct_b))))
    return sorted(out, key=lambda s: (-s.score, *rank_key(s.card)))


def function_role(fn_id: str, catalog: Catalog) -> str:
    """A function's role; a group takes its children's most common role."""
    fn = catalog.functions[fn_id]
    if fn.role != "group":
        return fn.role
    kids = collections.Counter(f.role for f in catalog.functions.values()
                               if f.id.startswith(fn_id + ".") and f.role != "group")
    return kids.most_common(1)[0][0] if kids else "group"


def _edge_targets(ref: str, catalog: Catalog) -> list[str]:
    """A ``pairs_with`` ref as function ids: an exact id stays one (a group's
    tag already covers its members); a family id or ``x.*`` expands."""
    return [ref] if ref in catalog.functions else catalog.resolve(ref)


def commander_links(functions: Iterable[str], catalog: Catalog) -> dict[str, list[str]]:
    """``{function: [the given functions that lead there]}``: each function itself,
    plus every function linked to one by ``pairs_with``, in either direction."""
    functions = list(functions)
    because: dict[str, list[str]] = {f: [f] for f in functions}
    for f in functions:
        reach = {f, *catalog.implied(f)}
        linked = [g for ref in catalog.functions[f].pairs_with for g in _edge_targets(ref, catalog)]   # f pairs with
        linked += [o.id for o in catalog.functions.values()                                            # pairs with f
                   if any(reach & set(_edge_targets(ref, catalog)) for ref in o.pairs_with)]
        for g in linked:
            because.setdefault(g, []).append(f)
    return {g: list(dict.fromkeys(fs)) for g, fs in because.items()}


def commander_relation(fn_id: str, functions: Iterable[str], catalog: Catalog) -> str:
    """``same`` | ``payoff`` | ``enabler``: what a linked function is to a commander doing ``functions``."""
    if fn_id in functions:
        return "same"
    return "payoff" if function_role(fn_id, catalog) == "payoff" else "enabler"


def most_specific(functions: Iterable[str], catalog: Catalog) -> list[str]:
    """One fact counts once: drop a function another of these implies (a group of
    its member, ``forces.opponent`` of ``each_player``, …)."""
    fs = list(functions)
    return [f for f in fs if not any(f in catalog.implied(g) for g in fs if g != f)]


@dataclass(frozen=True)
class Section:
    function: str                      # the function these cards have
    relation: str                      # same | payoff | enabler (relative to the commander)
    because: tuple[str, ...]           # the commander's functions that lead here
    hits: tuple[Hit, ...]


@dataclass(frozen=True)
class CommanderInterest:
    commander: Card
    functions: tuple[str, ...]         # the commander's own (direct) functions
    filters: Filters
    sections: tuple[Section, ...]
    overlap: tuple[tuple[Card, tuple[str, ...]], ...]   # cards in ≥ 2 sections


def commander_interest(commander: Card, tagged: dict[str, dict[str, Evidence]],
                       cards: dict[str, Card], catalog: Catalog, *,
                       filters: Filters | None = None) -> CommanderInterest:
    """Cards of interest for a commander, one section per function:

    * **same** — the commander's own functions (more of what it does);
    * **pairs** — every function linked by ``pairs_with`` to one of them, in
      either direction (an edge to a group covers its members). The section's
      ``relation`` is that function's role: ``payoff`` (pays off what the
      commander does) or ``enabler`` (feeds the commander's payoff; outlets too).

    ``filters`` defaults to the commander's colour identity + Commander-legal."""
    own = tagged.get(commander.oracle_id) or tag(commander, catalog)
    direct = sorted(f for f, e in own.items() if not e.via)
    if filters is None:
        filters = Filters(colors=frozenset(commander.color_identity), commander_legal=True)
    because = commander_links(direct, catalog)
    sections = []
    seen: dict[str, list[str]] = collections.defaultdict(list)
    order = sorted(because, key=lambda g: (g not in direct, g))
    for g in order:
        hits = tuple(search([g], tagged, cards, filters, exclude=[commander.oracle_id]))
        sections.append(Section(g, commander_relation(g, direct, catalog), tuple(because[g]), hits))
        for h in hits:
            seen[h.card.oracle_id].append(g)
    specific = {o: tuple(most_specific(fs, catalog)) for o, fs in seen.items()}
    overlap = sorted(((cards[o], fs) for o, fs in specific.items() if len(fs) > 1),
                     key=lambda cf_: (-len(cf_[1]), *rank_key(cf_[0])))
    return CommanderInterest(commander, tuple(direct), filters, tuple(sections), tuple(overlap))


# ---------------------------------------------------------------- drift: new cards, errata, new wording
#
# A committed baseline (``reference/card-functions/baseline.json.gz``) records
# what the catalog saw in one corpus: every card it tags or a family probe
# hits (name, a hash of its text, its own functions), every unexplained wording
# shape per family, and every rule/ignore overlap someone read and signed off. ``drift`` compares today's corpus with it, so a new set or an
# errata shows up as a short review list instead of silently changing results.

BASELINE_VERSION = 3
BASELINE_PATH = Path(__file__).resolve().parents[2] / "reference" / "card-functions" / "baseline.json.gz"


def text_hash(card: Card) -> str:
    """A short fingerprint of everything the tagger reads on a card."""
    raw = "\x1f".join([card.type_line, *(f"{n}\x1e{t}" for n, t in card.faces),
                       ",".join(card.keywords)])
    return f"{zlib.crc32(raw.encode()):08x}"


def catalog_fingerprint(catalog: Catalog) -> str:
    """Changes whenever a function, its role, a rule, a family probe or ignore changes."""
    parts = []
    for fam in sorted(catalog.families.values(), key=lambda f: f.id):
        parts.append(f"F {fam.id} {fam.probe.pattern} "
                     + " ".join(r.key for r in fam.ignore))
    for fn in sorted(catalog.functions.values(), key=lambda f: f.id):
        # the role decides whether wording inside a condition counts (_effect_matches)
        parts.append(f"f {fn.id} {fn.role} " + " ".join(
            r.key for r in (*fn.match, *fn.exclude))
            + " > " + ",".join(fn.implies))
    return f"{zlib.crc32(chr(10).join(parts).encode()):08x}"


def _probe_hit(card: Card, catalog: Catalog) -> bool:
    # line by line: a probe may anchor on ^ (``^Landfall``)
    lines = [ln for _, t in card.faces for ln in t.splitlines()]
    return any(f.probe.search(ln) for f in catalog.families.values() for ln in lines)


def _mined(t: Tagged, examples: int) -> dict[str, list[Shape]]:
    return {fam: mine(t.cards, t.catalog, fam, examples=examples)
            for fam in sorted(t.catalog.families)}


def snapshot(t: Tagged, *, source: str = "",
             mined: dict[str, list[Shape]] | None = None) -> dict:
    """The baseline record of one tagged corpus (JSON-ready). ``mined`` reuses
    a ``mine`` pass over every family (the slow part)."""
    mined = mined if mined is not None else _mined(t, 0)
    cards, signed = {}, {}
    for c in t.cards:
        tags = t.tags.get(c.oracle_id, {})
        if tags and (over := sorted({o.function for o in overlaps(c, t.catalog, tags=tags)})):
            signed[c.oracle_id] = over
        if tags or _probe_hit(c, t.catalog):
            cards[c.oracle_id] = [c.name, text_hash(c),
                                  sorted(f for f, e in tags.items() if not e.via)]
    return {
        "version": BASELINE_VERSION,
        "source": source,
        "catalog": catalog_fingerprint(t.catalog),
        "cards": cards,
        # tags earned only on wording a family ignore describes, each read by
        # someone (--accept-overlaps): oracle id → functions
        "overlaps": signed,
        # only the wording nothing explains: a shape that becomes unexplained
        # later (new card, catalog edit) is then new wording
        "unexplained": {fam: sorted(s.shape for s in shapes if s.status.get("unexplained"))
                        for fam, shapes in mined.items()},
    }


def write_baseline(snap: dict, path: Path = BASELINE_PATH) -> Path:
    """Write a baseline reproducibly (sorted keys, fixed gzip time)."""
    import gzip
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(snap, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    if path.exists():
        try:
            with gzip.open(path, "rt", encoding="utf-8") as fh:
                if fh.read() == data:
                    return path     # same content: keep the bytes (another zlib may differ)
        except (OSError, EOFError, zlib.error, UnicodeDecodeError):
            pass
    with open(path, "wb") as raw, gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as gz:
        gz.write(data.encode())
    return path


def read_baseline(path: Path = BASELINE_PATH) -> dict:
    """The committed baseline. ``LookupError`` when there is none or it is
    from another baseline version (write one with ``--update-baseline``)."""
    import gzip
    if not path.exists():
        raise LookupError(f"no card-function baseline at {path} — write one with --update-baseline")
    try:
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            snap = json.load(fh)
    except (OSError, EOFError, zlib.error, UnicodeDecodeError, ValueError) as e:
        raise LookupError(f"baseline {path} is unreadable ({e}) — restore it from git "
                          "or rewrite it with --update-baseline") from None
    if not isinstance(snap, dict):
        raise LookupError(f"baseline {path} is not a baseline snapshot — restore it from git "
                          "or rewrite it with --update-baseline")
    if snap.get("version") != BASELINE_VERSION:
        raise LookupError(f"baseline {path} is version {snap.get('version')}, "
                          f"this code reads {BASELINE_VERSION} — rewrite it with --update-baseline")
    if not all(isinstance(snap.get(k), dict) for k in ("cards", "unexplained", "overlaps")):
        raise LookupError(f"baseline {path} has no cards/unexplained/overlaps sections — rewrite it "
                          "with --update-baseline")
    return snap


@dataclass(frozen=True)
class CardChange:
    card: Card
    before: tuple[str, ...]            # its own functions in the baseline
    after: tuple[str, ...]             # … and now


@dataclass
class Drift:
    source_before: str
    source_after: str
    catalog_changed: bool              # the catalog was edited since the baseline
    new_cards: list[CardChange]        # tracked now, not in the baseline (before = ())
    errata: list[CardChange]           # text changed
    retagged: list[CardChange]         # same text, different functions (catalog or code change)
    gone: list[str]                    # baseline cards no longer in the corpus (names)
    new_shapes: dict[str, list[Shape]]  # family → unexplained shapes the baseline didn't have
    # tags earned only on ignored wording that the baseline hasn't signed off
    new_overlaps: list[tuple[Card, Overlap]]
    snapshot: dict = field(default_factory=dict, repr=False)   # today's, ready to write

    @property
    def unreviewed(self) -> bool:
        """Drift that came from the corpus, not from a catalog edit: new
        cards, errata, gone cards, new wording (retagged rows are what a
        catalog edit is expected to cause)."""
        return bool(self.new_cards or self.errata or self.gone
                    or any(self.new_shapes.values()))

    @property
    def needs_review(self) -> bool:
        return bool(self.new_cards or self.errata or self.retagged or self.gone or self.new_overlaps
                    or any(self.new_shapes.values()))


def unsigned_overlaps(snap: dict, accepted: dict[str, list[str]], t: Tagged) -> list[tuple[Card, Overlap]]:
    """The snapshot's overlaps that ``accepted`` (a baseline's ``overlaps``) lacks."""
    return [(t.by_oid[oid], o) for oid, fns in snap["overlaps"].items()
            if set(fns) - set(accepted.get(oid, ()))
            for o in overlaps(t.by_oid[oid], t.catalog, tags=t.tags[oid]) if o.function not in accepted.get(oid, ())]


def drift(baseline: dict, t: Tagged, *, source: str = "", examples: int = 2) -> Drift:
    """Compare a tagged corpus with a baseline (see ``snapshot``)."""
    mined = _mined(t, examples)
    now = snapshot(t, source=source, mined=mined)
    before, after = baseline["cards"], now["cards"]
    new, errata, retagged = [], [], []
    for oid, (name, h, fns) in after.items():
        card = t.by_oid[oid]
        if oid not in before:
            new.append(CardChange(card, (), tuple(fns)))
            continue
        _, h0, fns0 = before[oid]
        change = CardChange(card, tuple(fns0), tuple(fns))
        if h != h0:
            errata.append(change)
        elif fns != fns0:
            retagged.append(change)
    gone = sorted(before[o][0] for o in before.keys() - after.keys() if o not in t.by_oid)
    # a tracked card that dropped out of tracking (no tag, no probe hit) but is
    # still printed: its text or the catalog changed — report it as such
    for oid in before.keys() - after.keys():
        if oid in t.by_oid:
            card = t.by_oid[oid]
            change = CardChange(card, tuple(before[oid][2]), ())
            (errata if text_hash(card) != before[oid][1] else retagged).append(change)
    shapes = {}
    for fam, mined_shapes in mined.items():
        seen = set(baseline["unexplained"].get(fam, ()))
        shapes[fam] = [s for s in mined_shapes
                       if s.status.get("unexplained") and s.shape not in seen]
    # a sign-off was given to the text as it read then: errata end it
    signed = {oid: fns for oid, fns in baseline["overlaps"].items()
              if oid in before and oid in t.by_oid and text_hash(t.by_oid[oid]) == before[oid][1]}
    by_name = lambda c: c.card.name  # noqa: E731
    return Drift(baseline.get("source", ""), source,
                 baseline.get("catalog") != now["catalog"],
                 sorted(new, key=by_name), sorted(errata, key=by_name),
                 sorted(retagged, key=by_name), gone, shapes,
                 sorted(unsigned_overlaps(now, signed, t),
                        key=lambda x: (x[1].function, x[0].name)), now)
