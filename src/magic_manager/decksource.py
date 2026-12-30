"""Read a deck from an external builder (Moxfield / Archidekt / MTGGoldfish /
ManaBox / Scryfall / MythicHub / Moxgate / MTG Master) into the local DB.

This is the **offline core**: source detection, per-source payload → normalized
cards, and the shared orchestrator that resolves those cards against Scryfall and
writes them to a deck. **No network fetch happens here** — the raw payload is
handed in already-fetched (by ``scripts/import_deck.py``, which owns the network
per the repo's sanctioned-wrapper rule). Scryfall resolution DOES go out, but only
through the rate-limited ``scryfall.collection`` wrapper that ``parsers.resolve``
already uses.

Normalized-card schema (the wire format between the fetch script and the CLI, and
the return type of every ``parse_*``): a plain ``dict`` with keys

    {
      "qty": int,                       # copies (>0)
      "board": str,                     # deck_cards vocab: main/side/commander/
                                        #   companion/maybe/token
      "finish": "foil" | "nonfoil",
      "scryfall_id": str | None,        # preferred resolution key when present
      "set": str | None,                # fallback resolution key (with cn)
      "collector_number": str | None,
      "name": str | None,               # informational / diagnostics
      "category": str | None,           # Archidekt category string (preserved)
    }

``parsers.Entry`` is intentionally NOT used as the carrier: it has no slot for a
pre-known ``scryfall_id`` or a ``board``, and Moxfield/Archidekt hand us the
Scryfall id directly. The dict schema above is the DRY seam instead.
"""

from __future__ import annotations

import html
import json
import re
import uuid
from typing import NamedTuple
from urllib.parse import urlparse

from . import db, decks as decks_mod, parsers, scryfall, util


class DeckSite(NamedTuple):
    key: str    # decks.source, and the ``deck-import/<key>`` scraper
    name: str
    host: str   # matched with its subdomains


# The ONE list of deck sites. Adding one: the "Adding a deck site" checklist in
# .claude/skills/import-deck/SKILL.md.
DECK_SITES = (
    DeckSite("archidekt", "Archidekt", "archidekt.com"),
    DeckSite("mtggoldfish", "MTGGoldfish", "mtggoldfish.com"),
    DeckSite("manabox", "ManaBox", "manabox.app"),
    DeckSite("scryfall", "Scryfall", "scryfall.com"),
    DeckSite("moxfield", "Moxfield", "moxfield.com"),
    DeckSite("mythichub", "MythicHub", "mythichub.com"),
    DeckSite("moxgate", "Moxgate", "moxgate.com"),
    DeckSite("mtgmaster", "MTG Master", "mtgmaster.app"),
)

# ---------------------------------------------------------------------------
# Board vocab — the target is deck_cards' CHECK set (decks._ALLOWED_BOARDS):
#   main / side / commander / companion / maybe / token
# ---------------------------------------------------------------------------

# Moxfield v3 keys its ``boards`` dict by these names.
MOXFIELD_BOARD_MAP = {
    "mainboard": "main",
    "sideboard": "side",
    "maybeboard": "maybe",
    "commanders": "commander",
    "companions": "companion",
    "tokens": "token",
    # occasional singular / alt spellings — be forgiving
    "commander": "commander",
    "companion": "companion",
    "main": "main",
    "side": "side",
}

# Archidekt has no board field; membership is expressed via reserved CATEGORY
# names. Everything not in a reserved category is a mainboard card.
ARCHIDEKT_CATEGORY_BOARD_MAP = {
    "commander": "commander",
    "companion": "companion",
    "sideboard": "side",
    "maybeboard": "maybe",
}
# "Tokens" is also what builders call their token MAKERS (Doubling Season), so
# the category alone never makes a card a token: its layout does.
_ARCHIDEKT_TOKEN_CATEGORIES = {"tokens", "token"}

_FOIL_MODIFIERS = {"foil", "etched"}

# ManaBox keys board membership by an integer ``boardCategory`` in its embedded
# payload. Observed on Commander decks: 0 = commander, 3 = mainboard, 5 =
# maybeboard. Codes for sideboard/companion are UNVERIFIED;
# unknown codes fall back to "main" via the .get() default in parse_manabox — add
# a mapping here if a 60-card deck later surfaces a sideboard code.
MANABOX_BOARD_MAP = {
    0: "commander",
    3: "main",
    5: "maybe",
}

# Scryfall's deck export keys entries by section name. commanders → commander,
# nonlands+lands → mainboard, maybeboard → maybe. The "outside" section is
# Scryfall's out-of-deck "considering" bucket (not part of the 100) and is
# SKIPPED — a section absent from this map is dropped, not defaulted to main, so
# `outside` cards don't leak into the deck.
SCRYFALL_SECTION_BOARD_MAP = {
    "commanders": "commander",
    "nonlands": "main",
    "lands": "main",
    "maybeboard": "maybe",
}

# MythicHub gives each card a ``role``. Seen live (2026-12-26): MAINBOARD,
# SIDEBOARD, COMMANDER. An unknown role stops the import (see parse_mythichub):
# guessing "main" would add cards that aren't in the deck.
MYTHICHUB_ROLE_BOARD_MAP = {
    "MAINBOARD": "main",
    "SIDEBOARD": "side",
    "COMMANDER": "commander",
}

# Moxgate's decklist text heads each section with one of these lines (the names its
# own deck editor writes). An unknown heading stops the import, as for MythicHub.
MOXGATE_SECTION_BOARD_MAP = {
    "commander": "commander",
    "companion": "companion",
    "deck": "main",
    "sideboard": "side",
    "maybeboard": "maybe",
    "tokens": "token",
}
# Not a set: ``(MOX) qza3zc`` is Moxgate's own card id, written when the deck names a
# card without choosing a printing.
_MOXGATE_NO_PRINTING = "mox"

# MTG Master's ``board`` values, from its own deck page (2026-12-29). The site SHOWS
# "side" as Maybe, and "cut" as the Cut zone: neither counts toward the deck. The
# commander is on "main" with ``is_commander``. An unknown board stops the import.
MTGMASTER_BOARD_MAP = {
    "main": "main",
    "command": "commander",
    "companion": "companion",
    "side": "maybe",
    "cut": "maybe",
}
_MTGMASTER_UNNAMED = "New Deck"  # what the site calls a deck nobody named


# ---------------------------------------------------------------------------
# Source detection
# ---------------------------------------------------------------------------

def source_of(url_or_id: str) -> str:
    """Classify a deck URL by host. Raises ValueError if not one we support."""
    host = (urlparse(url_or_id).hostname or "").lower()
    for site in DECK_SITES:
        if host == site.host or host.endswith("." + site.host):
            return site.key
    raise ValueError(f"unrecognized deck source in {url_or_id!r}; expected a "
                     f"{' / '.join(s.host for s in DECK_SITES)} URL")


def deck_id_from_url(url: str) -> str:
    """Extract the source-native deck id from a URL.

    Moxfield:    moxfield.com/decks/<publicId>[/anything]
    Archidekt:   archidekt.com/decks/<id>[-slug]
    MTGGoldfish: mtggoldfish.com/deck/<id>[#...]
    ManaBox:     manabox.app/decks/<base64url-id>
    Scryfall:    scryfall.com/@<user>/decks/<uuid>
    MythicHub:   mythichub.com/decks/<uuid>
    Moxgate:     moxgate.com/d/<share code>
    MTG Master:  mtgmaster.app/decks/<slug>-<8 hex> (the whole slug: the site needs it)

    The id is the segment immediately AFTER the ``decks``/``deck`` marker (so a
    trailing ``/primer`` etc. doesn't get mistaken for the id, and Scryfall's
    ``@user`` segment before ``decks`` is ignored). A uuid is returned whole, even
    when its first block is all digits. ManaBox's base64url ids can contain
    ``-``/``_``; the Archidekt slug-strip below only fires when the head is
    all-digits, so those ids are returned intact.
    """
    parts = [p for p in urlparse(url).path.split("/") if p]
    if not parts:
        raise ValueError(f"no deck id found in {url!r}")
    seg = parts[-1]
    for i, p in enumerate(parts):
        if p.lower() in ("decks", "deck", "d") and i + 1 < len(parts):
            seg = parts[i + 1]
            break
    if (urlparse(url).hostname or "").lower().endswith("mtgmaster.app"):
        return seg  # a slug can start with a number: "60-islands-1a2b3c4d"
    try:
        return str(uuid.UUID(seg)) if seg.count("-") == 4 else _strip_slug(seg)
    except ValueError:
        return _strip_slug(seg)


def _strip_slug(seg: str) -> str:
    # Archidekt appends a slug: "12345-my-deck" → the leading integer is the id.
    head = seg.split("-", 1)[0]
    return head if head.isdigit() else seg


# ---------------------------------------------------------------------------
# Per-source parsers → list[normalized-card dict]
# ---------------------------------------------------------------------------

def _norm(qty, board, finish, *, scryfall_id=None, set_code=None,
          collector_number=None, name=None, category=None) -> dict:
    return {
        "qty": int(qty),
        "board": board,
        "finish": finish,
        "scryfall_id": scryfall_id or None,
        "set": (set_code or None),
        "collector_number": (str(collector_number) if collector_number not in (None, "") else None),
        "name": name or None,
        "category": category or None,
    }


def _first(d: dict, *keys, default=None):
    """First present, non-None value among ``keys`` (defensive to shape drift)."""
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return default


def parse_moxfield(data: dict) -> list[dict]:
    """Moxfield v3 deck JSON → normalized cards.

    Shape (observed / defensively handled): ``data["boards"]`` is a dict keyed by
    board name; each board has ``cards`` (a dict of entry-id → entry). Each entry
    carries ``quantity`` and a ``card`` object with ``scryfall_id``, ``set``,
    ``cn``/``collector_number``, and a foil signal (``isFoil`` on the entry, or
    ``finish`` on the card).
    """
    out: list[dict] = []
    boards = data.get("boards") or {}
    for board_name, board in boards.items():
        target = MOXFIELD_BOARD_MAP.get(str(board_name).lower())
        if target is None:
            continue  # unknown board (e.g. a UI-only bucket) — skip, don't guess
        entries = board.get("cards") if isinstance(board, dict) else None
        if not isinstance(entries, dict):
            continue
        for entry in entries.values():
            card = entry.get("card") or {}
            qty = _first(entry, "quantity", "qty", default=1)
            finish = _moxfield_finish(entry, card)
            out.append(_norm(
                qty, target, finish,
                scryfall_id=_first(card, "scryfall_id", "scryfallId", "id"),
                set_code=_first(card, "set", "setCode", "set_code"),
                collector_number=_first(card, "cn", "collector_number", "collectorNumber", "number"),
                name=_first(card, "name"),
            ))
    return out


def _moxfield_finish(entry: dict, card: dict) -> str:
    if entry.get("isFoil") or entry.get("foil"):
        return "foil"
    fin = str(_first(entry, "finish", default="") or _first(card, "finish", default="")).lower()
    return "foil" if fin in _FOIL_MODIFIERS else "nonfoil"


def parse_archidekt(data: dict) -> list[dict]:
    """Archidekt ``/api/decks/{id}/`` JSON → normalized cards.

    Shape: ``data["cards"]`` is a list; each item has ``quantity``, ``modifier``
    (Foil/Etched/Normal), ``categories`` (list of strings), and a ``card`` object
    with ``uid`` (Scryfall id), ``collectorNumber``, ``edition.editioncode``, and
    ``oracleCard.name``.
    """
    out: list[dict] = []
    excluded = {str(c.get("name")).lower() for c in data.get("categories") or []
                if isinstance(c, dict) and c.get("includedInDeck") is False}
    for item in data.get("cards") or []:
        card = item.get("card") or {}
        edition = card.get("edition") or {}
        oracle = card.get("oracleCard") or {}
        qty = _first(item, "quantity", "qty", default=1)
        modifier = str(item.get("modifier") or "").lower()
        finish = "foil" if modifier in _FOIL_MODIFIERS else "nonfoil"
        board, category = _archidekt_board(item.get("categories") or [], _first(oracle, "layout") or _first(card, "layout"),
                                          excluded)
        out.append(_norm(
            qty, board, finish,
            scryfall_id=_first(card, "uid", "scryfallId", "scryfall_id"),
            set_code=_first(edition, "editioncode", "editionCode", "setCode", "set"),
            collector_number=_first(card, "collectorNumber", "collector_number", "cn"),
            name=_first(oracle, "name") or _first(card, "name"),
            category=category,
        ))
    return out


def _archidekt_board(categories: list, layout: str | None = None,
                     excluded: frozenset[str] | set[str] = frozenset()) -> tuple[str, str | None]:
    """Map an Archidekt category list to (board, preserved_category_string).

    A reserved category (Commander/Sideboard/Maybeboard/…) picks the board;
    everything else is a mainboard card whose (first) category we preserve for
    reference. The first reserved match wins. A card in a "Tokens" category goes
    on the token board only when its ``layout`` is a token's; without a layout
    (the companion's payload) it stays main and :func:`import_deck` settles it.
    ``excluded`` = the deck's own categories marked "not in the deck": a card whose
    primary (first) category is one of them is a maybe, like the Maybeboard.
    """
    cats = [str(c) for c in categories if c]
    if util.is_token_layout(layout):
        return "token", (cats[0] if cats else None)
    for c in cats:
        board = ARCHIDEKT_CATEGORY_BOARD_MAP.get(c.lower())
        if board is not None:
            return board, c
    if cats and cats[0].lower() in excluded:
        return "maybe", cats[0]
    return "main", (cats[0] if cats else None)


def parse_mtggoldfish(text: str) -> list[dict]:
    """MTGGoldfish ``/deck/download/{id}`` text → normalized cards.

    The download endpoint returns the ``<qty> Name (SET) CN`` block every builder
    converges on, so we delegate to the existing ``parsers.parse_text`` rather
    than write a new parser, then lift each Entry into the normalized schema.
    Section headers (Sideboard:, Commander:) are honored via Entry.section.
    """
    result = parsers.parse_text(text)
    out: list[dict] = []
    for e in result.entries:
        out.append(_norm(
            e.qty, parsers.board_for(e.section),
            "foil" if e.foil else "nonfoil",
            set_code=e.set, collector_number=e.collector_number, name=e.name,
        ))
    return out


# ManaBox (manabox.app) — plain-GET SSR page with an embedded Astro island-
# hydration payload. Fields are HTML-escaped (``&quot;``) and encoded as
# ``"key":[0, value]`` tuples, one card object per ``"internalId":[0,N]``. This is
# an Archidekt-tier source (no Cloudflare / auth / browser) that nonetheless
# carries full printing data (setId + collectorNumber + variant), so it resolves
# via the exact ``(set, cn)`` tier — no name-only degradation.
_MB_CARD_SPLIT = re.compile(r'(?="internalId":\[0,)')


def _mb_str(chunk: str, key: str) -> str | None:
    m = re.search(r'"' + re.escape(key) + r'":\[0,"([^"]*)"\]', chunk)
    return m.group(1) if m else None


def _mb_int(chunk: str, key: str) -> int | None:
    m = re.search(r'"' + re.escape(key) + r'":\[0,(\d+)\]', chunk)
    return int(m.group(1)) if m else None


def parse_manabox(html_text: str) -> list[dict]:
    """ManaBox ``manabox.app/decks/{id}`` SSR HTML → normalized cards.

    Un-escapes the page (the payload ships HTML-escaped), splits it into per-card
    chunks at each ``"internalId"`` boundary — chunking keeps a card's fields
    aligned, where a single flat regex over the whole doc would desync when a
    field is absent — and lifts ``name``/``collectorNumber``/``setId``/
    ``quantity``/``variant``/``boardCategory`` from each. The pre-first-card chunk
    (deck metadata: name/format/…) has no ``"internalId"`` and yields no card.
    """
    text = html.unescape(html_text)
    out: list[dict] = []
    for chunk in _MB_CARD_SPLIT.split(text):
        if '"internalId":[0,' not in chunk:
            continue  # deck-metadata preamble, not a card
        qty = _mb_int(chunk, "quantity")
        name = _mb_str(chunk, "name")
        if not qty or not name:
            continue
        bc = _mb_int(chunk, "boardCategory")
        variant = (_mb_str(chunk, "variant") or "").lower()
        out.append(_norm(
            qty,
            MANABOX_BOARD_MAP.get(bc, "main"),
            "foil" if variant in _FOIL_MODIFIERS else "nonfoil",
            set_code=_mb_str(chunk, "setId"),
            collector_number=_mb_str(chunk, "collectorNumber"),
            name=name,
        ))
    return out


def deck_name_manabox(html_text: str) -> str | None:
    """ManaBox deck name — the page ``<title>`` (carries the deck name verbatim)."""
    m = re.search(r"<title>([^<]*)</title>", html_text)
    if not m:
        return None
    name = html.unescape(m.group(1)).strip()
    return name or None


def parse_scryfall(deck: dict) -> list[dict]:
    """Scryfall ``/decks/{id}/export/json`` payload → normalized cards.

    ``deck["entries"]`` is keyed by section; each entry is a ``deck_entry`` with
    ``count``, ``finish`` (``false``/``null``/``"nonfoil"``/``"foil"`` — only
    ``"foil"`` is foil), and a nested ``card_digest`` (``id``/``set``/
    ``collector_number``/``name``) giving the exact printing. Two filters:
    **placeholder rows** (``found:false``, ``card_digest:null`` — every section
    carries some) are skipped, and sections not in ``SCRYFALL_SECTION_BOARD_MAP``
    (i.e. ``outside``) are dropped. The ``card_digest.id`` flows through the
    ``scryfall_id`` resolution tier — the strongest key.
    """
    out: list[dict] = []
    for section, rows in (deck.get("entries") or {}).items():
        board = SCRYFALL_SECTION_BOARD_MAP.get(section)
        if board is None:
            continue  # e.g. "outside" — not part of the deck
        for row in rows or []:
            if not (row.get("found") and row.get("card_digest")):
                continue  # placeholder / unresolved row
            cd = row["card_digest"]
            out.append(_norm(
                _first(row, "count", default=1), board,
                "foil" if row.get("finish") == "foil" else "nonfoil",
                scryfall_id=cd.get("id"),
                set_code=cd.get("set"),
                collector_number=cd.get("collector_number"),
                name=cd.get("name"),
            ))
    return out


def deck_name_scryfall(deck: dict) -> str | None:
    """Scryfall deck name — the export's top-level ``name`` (no author field)."""
    return deck.get("name") or None


def parse_mythichub(deck: dict) -> list[dict]:
    """MythicHub deck object (the page's own embedded ``getUserDeck`` data) →
    normalized cards.

    ``deck["cards"]`` is a list; each entry has ``amount``, ``finish``
    (nonfoil/foil/etched), ``role`` and a ``multiverseCard`` with the exact
    printing (``scryfallId``, ``setCode``, ``collectorNumberStr``). The page's
    separate ``tokens`` list is what the cards CAN create, not part of the
    decklist, so it is left out. Raises ``ValueError`` on a role we don't know.
    """
    out: list[dict] = []
    for entry in deck.get("cards") or []:
        card = entry.get("multiverseCard") or {}
        role = str(entry.get("role") or "").upper()
        board = MYTHICHUB_ROLE_BOARD_MAP.get(role)
        if board is None:
            raise ValueError(f"MythicHub put {card.get('name')!r} in an unknown section ({role or 'none'})")
        out.append(_norm(
            entry["amount"], board,
            "foil" if str(entry.get("finish") or "").lower() in _FOIL_MODIFIERS else "nonfoil",
            scryfall_id=card.get("scryfallId"),
            set_code=card.get("setCode"),
            collector_number=card.get("collectorNumberStr"),
            name=card.get("name"),
        ))
    return out


def payload_from_mythichub(deck: dict) -> dict:
    """A MythicHub deck object → the normalized deck payload."""
    return {"source": "mythichub", "id": deck.get("id"), "name": deck.get("name"),
            "author": (deck.get("owner") or {}).get("username"), "cards": parse_mythichub(deck)}


def parse_moxgate(deck: dict) -> list[dict]:
    """Moxgate shared deck (``/api/shared-decks/<code>`` → ``deck``) → normalized
    cards.

    ``deckText`` is ``<qty> Name (SET) CN`` lines under section headings, read line
    by line with the shared ``parsers.parse_text``. Three things are Moxgate's own:
    a ``★`` touching the collector number belongs to it (Scryfall numbers those
    printings ``304★``; they are foil), ``(MOX) <id>`` means no printing was chosen,
    and no other line says its finish. Raises ``ValueError`` on a heading or line we
    don't know: guessing would move cards to the wrong board.
    """
    out: list[dict] = []
    board = "main"
    for raw in str(deck.get("deckText") or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if not line[0].isdigit():
            known = MOXGATE_SECTION_BOARD_MAP.get(line.rstrip(":").lower())
            if known is None:
                raise ValueError(f"Moxgate put cards in an unknown section ({line})")
            board = known
            continue
        entries = parsers.parse_text(line).entries
        if not entries:
            raise ValueError(f"Moxgate listed a card in an unknown section format ({line})")
        e = entries[0]
        set_code, cn = e.set, e.collector_number
        if set_code == _MOXGATE_NO_PRINTING:
            set_code = cn = None
        elif cn and line.endswith(cn + "★"):
            cn += "★"
        out.append(_norm(e.qty, board, "foil" if e.foil else "nonfoil",
                         set_code=set_code, collector_number=cn, name=e.name))
    return out


def payload_from_moxgate(deck: dict) -> dict:
    """A Moxgate shared deck → the normalized deck payload."""
    return {"source": "moxgate", "id": deck.get("code"), "name": deck.get("name"),
            "author": deck.get("handle"), "cards": parse_moxgate(deck)}


def mtgmaster_deck(html_text: str) -> dict:
    """The deck an MTG Master page embeds (``mtg-prerender-data`` → ``deckDetail``:
    ``{deck, cards}``), or ``{}`` when the page holds none."""
    m = re.search(r'<script[^>]*\bid="mtg-prerender-data"[^>]*>(.*?)</script>', html_text, re.S)
    data = json.loads(m.group(1)) if m else {}
    return data.get("deckDetail") or {}


def parse_mtgmaster(detail: dict) -> list[dict]:
    """MTG Master ``deckDetail`` → normalized cards.

    ``cards`` is a list; each has ``quantity``, ``board``, ``is_commander``, ``foil``
    and the exact printing (``scryfall_id``, ``set``, ``collector_number``). Raises
    ``ValueError`` on a board we don't know.
    """
    out: list[dict] = []
    for c in detail.get("cards") or []:
        key = str(c.get("board") or "").lower()
        board = MTGMASTER_BOARD_MAP.get(key)
        if board is None:
            raise ValueError(f"MTG Master put {c.get('name')!r} in an unknown section ({key or 'none'})")
        if board == "main" and c.get("is_commander"):  # a cut commander keeps the flag
            board = "commander"
        out.append(_norm(
            c["quantity"], board, "foil" if c.get("foil") else "nonfoil",
            scryfall_id=c.get("scryfall_id"),
            set_code=c.get("set"),
            collector_number=c.get("collector_number"),
            name=c.get("name"),
        ))
    return out


def payload_from_mtgmaster(detail: dict) -> dict:
    """MTG Master ``deckDetail`` → the normalized deck payload. ``id`` is the deck's
    uuid, not its address, which is built from the name. An unnamed deck takes its
    commander's name, as on the site."""
    deck, cards = detail.get("deck") or {}, parse_mtgmaster(detail)
    name = deck.get("name")
    if name == _MTGMASTER_UNNAMED:
        name = " & ".join(c["name"] for c in cards if c["board"] == "commander" and c["name"]) or name
    return {"source": "mtgmaster", "id": deck.get("id"), "name": name,
            "author": _first(deck, "public_author_name", "owner_username"), "cards": cards}


PARSERS = {
    "moxfield": parse_moxfield,
    "archidekt": parse_archidekt,
    "mtggoldfish": parse_mtggoldfish,
    "manabox": parse_manabox,
    "scryfall": parse_scryfall,
    "mythichub": parse_mythichub,
    "moxgate": parse_moxgate,
    "mtgmaster": parse_mtgmaster,
}


def author_moxfield(data: dict) -> str | None:
    """Moxfield deck creator: ``createdByUser.userName`` (defensive to key drift)."""
    u = data.get("createdByUser") or data.get("author") or {}
    if isinstance(u, dict):
        return _first(u, "userName", "username", "displayName", "name")
    return u if isinstance(u, str) else None


def payload_from_moxfield(data: dict, deck_id: str | None = None) -> dict:
    """A Moxfield v3 deck JSON → the normalized deck payload every importer
    emits (``source``/``id``/``name``/``author``/``cards``) — shared by
    ``scripts/import_deck.py`` and the browser companion (which reads the deck
    in the user's own browser and sends only these fields)."""
    return {"source": "moxfield", "id": deck_id or data.get("publicId"), "name": data.get("name"),
            "author": author_moxfield(data), "cards": parse_moxfield(data)}


def author_archidekt(data: dict) -> str | None:
    """Archidekt deck owner: ``owner.username``."""
    o = data.get("owner") or {}
    if isinstance(o, dict):
        return _first(o, "username", "userName", "name")
    return o if isinstance(o, str) else None


def payload_from_archidekt(data: dict, deck_id: str | int | None = None) -> dict:
    """An Archidekt deck JSON (the ``/api/decks/{id}/`` shape) → the normalized
    deck payload — shared by ``scripts/import_deck.py`` and the browser companion
    (which reads the deck page in the user's own browser, so private decks work,
    and sends only these fields in the same shape)."""
    did = deck_id if deck_id is not None else data.get("id")
    return {"source": "archidekt", "id": None if did is None else str(did), "name": data.get("name"),
            "author": author_archidekt(data), "cards": parse_archidekt(data)}


# ---------------------------------------------------------------------------
# Shared resolve + write orchestrator
# ---------------------------------------------------------------------------

def _resolve_cards(cards: list[dict]) -> tuple[dict, dict, dict, list[str]]:
    """Resolve normalized cards against Scryfall.

    Returns ``(by_sid, by_setcn, by_name, warnings)``: three lookup indexes plus
    warnings. Resolution key per card, in priority order:
      1. ``scryfall_id`` — Moxfield/Archidekt carry it (exact printing).
      2. ``(set, collector_number)`` — exact printing without an id.
      3. ``name`` — the last resort. MTGGoldfish's text download is frequently
         name-only (no set/cn), so this tier is what makes those decks import;
         Scryfall returns its default printing for a bare name (like a pasted
         Moxfield block does today via ``parsers.resolve``).
    The tiered batch-resolve + index-build is the shared
    ``scryfall.resolve_identifiers`` seam; this function owns only the
    deck-specific tier-building (it submits all three tiers, name included — a
    name-only MTGGoldfish row is still importable).
    """
    id_idents: list[dict] = []
    setcn_idents: list[dict] = []
    name_idents: list[dict] = []
    seen_ids: set[str] = set()
    seen_setcn: set[tuple] = set()
    seen_names: set[str] = set()
    for c in cards:
        sid = c.get("scryfall_id")
        if sid:
            if sid not in seen_ids:
                seen_ids.add(sid)
                id_idents.append({"id": sid})
            continue
        setc, cn = c.get("set"), c.get("collector_number")
        if setc and cn:
            key = (setc.lower(), str(cn))
            if key not in seen_setcn:
                seen_setcn.add(key)
                setcn_idents.append({"set": setc.lower(), "collector_number": str(cn)})
            continue
        nm = c.get("name")
        if nm and nm.lower() not in seen_names:
            seen_names.add(nm.lower())
            name_idents.append({"name": nm})

    by_sid, by_setcn, by_name, warnings = scryfall.resolve_identifiers(
        id_idents, setcn_idents, name_idents
    )
    _retry_missed(cards, by_sid, by_setcn, by_name, warnings)
    return by_sid, by_setcn, by_name, warnings


def _retry_missed(cards: list[dict], by_sid: dict, by_setcn: dict, by_name: dict, warnings: list[str]) -> None:
    """Look up the cards whose best key found nothing by their other keys, so a
    retired Scryfall id or a wrong number doesn't drop the card from the deck. The
    indexes are filled in place; a card found this way gets a warning naming the
    printing it came in as."""
    missed = [c for c in cards if _best_key_missed(c, by_sid, by_setcn)]
    if not missed:
        return
    setcn = {(c["set"].lower(), str(c["collector_number"])) for c in missed
             if c.get("scryfall_id") and c.get("set") and c.get("collector_number")}
    names = {c["name"].lower(): c["name"] for c in missed if c.get("name")}
    _, more_setcn, more_name, _ = scryfall.resolve_identifiers(
        [], [{"set": s, "collector_number": n} for s, n in sorted(setcn)],
        [{"name": n} for _, n in sorted(names.items())])
    for index, more in ((by_setcn, more_setcn), (by_name, more_name)):
        for key, card in more.items():
            if key not in index or util.is_token_layout(index[key].get("layout")):
                index[key] = card
    for c in missed:
        card = _match(c, by_sid, by_setcn, by_name)
        if card is not None and _other_printing(c, card):
            warnings.append(f"{c.get('name')}: the listed printing isn't on Scryfall, so it came in as "
                            f"{(card.get('set') or '').upper()} {card.get('collector_number')}")


def _best_key_missed(c: dict, by_sid: dict, by_setcn: dict) -> bool:
    """Whether the key that names this card's printing (its id, else set + number)
    found nothing. A card listed by name alone names no printing."""
    if c.get("scryfall_id"):
        return c["scryfall_id"] not in by_sid
    return bool(c.get("set") and c.get("collector_number")
                and (c["set"].lower(), str(c["collector_number"])) not in by_setcn)


def _other_printing(c: dict, card: dict) -> bool:
    """Whether ``card`` isn't the set + number the deck listed."""
    return ((c.get("set") or "").lower(), str(c.get("collector_number") or "").lower()) != (
        (card.get("set") or "").lower(), str(card.get("collector_number") or "").lower())


def import_deck(cards: list[dict], *, slug: str, name: str | None = None,
                source_set_code: str | None = None, author: str | None = None,
                source: str | None = None, source_deck_id: str | None = None,
                force: bool = False, created_by_ingest_id: int | None = None,
                conn=None) -> dict:
    """Resolve normalized cards and write them into a deck (create-or-find).

    Every source funnels through here. Cards are resolved (id first, set+cn
    fallback), upserted into ``cards``, then written with ``decks.deck_add_card``
    (which owns board/finish validation, conflict-summing, and version routing).

    ``author`` (the source's deck creator/owner) is stamped on the deck row ONLY
    at creation — re-importing into an existing deck never overwrites it.

    **Re-pull dedup (V25).** When both ``source`` and ``source_deck_id`` are given,
    a deck already imported from that upstream is detected via
    ``decks.deck_find_by_source``:
      * without ``force`` → return ``{"duplicate": True, "existing_slug": …}`` and
        write NOTHING (the caller refuses). This is what stops a second pull of the
        same deck from silently doubling every card (``deck_add_card`` sums).
      * with ``force`` → target the EXISTING deck's slug, clear its current-version
        cards (``deck_replace_cards``), and re-add the fresh pull — a REPLACE, not a
        sum. The ``slug`` argument is ignored in this case (the dedup match wins).
    With no source keys (e.g. a hand-fed ``--file`` import) the historical
    create-or-append behavior is unchanged.

    ``created_by_ingest_id`` (V35) links a NEWLY created deck to the import event
    that added its cards in the same add, so reverting that import deletes it.

    Returns ``{"slug", "created", "added", "updated", "not_found", "swapped", "warnings"}``
    (``swapped`` = how many listed printings came in as another one),
    plus ``"replaced": bool``; or ``{"duplicate": True, "existing_slug", "source",
    "source_deck_id"}`` on a refused re-pull.
    """
    with db.transaction(conn) as conn:
        # Dedup gate — only when the caller supplied both source keys.
        existing = decks_mod.deck_find_by_source(source, source_deck_id, conn=conn)
        if existing is not None:
            if not force:
                return {
                    "duplicate": True, "existing_slug": existing.slug,
                    "source": source, "source_deck_id": source_deck_id,
                }
            slug = existing.slug  # a forced re-pull targets the matched deck

        by_sid, by_setcn, by_name, warnings = _resolve_cards(cards)
        matched = {m["id"]: m for c in cards if (m := _match(c, by_sid, by_setcn, by_name)) is not None}
        with db.catalog_first(conn):  # §25.3: cards commit before the deck writes below
            for card in matched.values():
                db.upsert_card(conn, card)

        created = replaced = False
        pinned: set[str] = set()
        if decks_mod.deck_get(slug, conn=conn) is None:
            decks_mod.deck_create(
                slug, name or slug, source_set_code=source_set_code,
                author=author, source=source, source_deck_id=source_deck_id,
                precon_state="deconstructed",  # an imported list is a recipe; built only once pledged
                conn=conn,
            )
            created = True
            if created_by_ingest_id is not None:
                conn.execute("UPDATE decks SET created_by_ingest_id = ? WHERE slug = ?", (created_by_ingest_id, slug))
        elif force and existing is not None:
            # Replace the matched deck's composition rather than summing onto it.
            # Cards you pinned to their printing stay pinned when the pull still lists them.
            pinned = decks_mod.pinned_printings(conn, slug)
            decks_mod.deck_replace_cards(slug, conn=conn)
            replaced = True

        added = updated = swapped = 0
        not_found: list[dict] = []
        for c in cards:
            card = _match(c, by_sid, by_setcn, by_name)
            if card is None:
                not_found.append({
                    "qty": c["qty"], "name": c.get("name"),
                    "set": c.get("set"), "collector_number": c.get("collector_number"),
                    "reason": "unresolved against Scryfall",
                })
                continue
            swapped += _best_key_missed(c, by_sid, by_setcn) and _other_printing(c, card)
            sid = card["id"]
            board = c["board"]
            if (board == "main" and (c.get("category") or "").lower() in _ARCHIDEKT_TOKEN_CATEGORIES
                    and util.is_token_layout(card.get("layout"))):
                board = "token"
            r = decks_mod.deck_add_card(slug, sid, board, _fit_finish(c["finish"], card), c["qty"], keep_exact=sid in pinned, conn=conn)
            if r["action"] == "inserted":
                added += 1
            else:
                updated += 1

    return {
        "slug": slug, "created": created, "replaced": replaced,
        "added": added, "updated": updated,
        "not_found": not_found, "swapped": swapped, "warnings": warnings,
    }


def _fit_finish(finish: str, card: dict) -> str:
    """``finish``, or the one the printing exists in when it doesn't come in that
    (text lists rarely say a foil-only printing is foil)."""
    if not card.get("finishes"):
        return finish
    made = util.owned_finishes(card["finishes"])
    return finish if finish in made else made[0]


def _match(c: dict, by_sid: dict, by_setcn: dict, by_name: dict) -> dict | None:
    sid = c.get("scryfall_id")
    if sid and sid in by_sid:
        return by_sid[sid]
    setc, cn = c.get("set"), c.get("collector_number")
    nm = c.get("name")
    if setc and cn:
        hit = by_setcn.get((setc.lower(), str(cn)))
        # Behind a retired id the number may be another card's now: the name decides.
        if hit is not None and not (sid and not parsers.name_matches_card(nm, hit)):
            return hit
    if nm:
        return by_name.get(nm.lower())
    return None
