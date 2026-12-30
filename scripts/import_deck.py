"""Fetch a deck from Moxfield / Archidekt / MTGGoldfish / ManaBox / Scryfall / MythicHub / Moxgate / MTG Master and emit normalized cards.

This is the NETWORK front door for deck import. It owns all external fetching (per
the repo's sanctioned-wrapper rule: the CLI does no network except rate-limited
Scryfall). It emits a normalized-cards JSON object to stdout; feed that to the CLI:

    uv run python scripts/import_deck.py <deck-url> \\
        | uv run mm deck import-deck --slug my-deck -

Per-source strategy (see the module-level design doc in decksource.py):
  - ARCHIDEKT   — plain GET archidekt.com/api/decks/{id}/  (open JSON API)
  - MTGGOLDFISH — plain GET mtggoldfish.com/deck/download/{id}  (text block)
  - MANABOX     — plain GET manabox.app/decks/{id}  (SSR page with an embedded
                  Astro hydration payload carrying full printing data; no browser)
  - SCRYFALL    — GET api.scryfall.com/decks/{id}/export/json via the scryfall
                  wrapper  (public export, full printing fidelity; no browser)
  - MOXFIELD    — Playwright authed context → api2.moxfield.com/v3/decks/all/{id}
                  (Cloudflare-gated; needs a real browser). Session cascade lives
                  in moxfield_session.py: persisted → auto-login → headed manual.
  - MYTHICHUB   — read from the deck's tab already open in Chrome (AppleScript;
                  the site's bot check refuses plain fetches, and we don't work
                  around it). A sleeping tab is reloaded in place.
  - MOXGATE     — plain GET moxgate.com/api/shared-decks/{code}  (open JSON: the
                  request a shared deck's page makes, a decklist text inside)
  - MTGMASTER   — plain GET mtgmaster.app/decks/{slug}  (the public page embeds the
                  deck; its /api is off limits to us in robots.txt)

Fallbacks that need no browser (always available if the above breaks):
  --file -/PATH  — pass through JSON the Moxfield BOOKMARKLET copied to clipboard.
  For any source, the site's own UI Export/Download block pastes straight into
  `mm deck import <slug> -` (the pre-existing text importer).

Output shape (stdout):
    {"source": "<src>", "id": "<deck-id>", "name": "<deck name|null>",
     "cards": [ <normalized-card dict>, ... ]}
The which-path-ran diagnostics go to stderr. Nothing here writes the DB.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from magic_manager import decksource  # noqa: E402

UA = "ClaudeCode-magic-manager-DeckImport/1.0 (personal collection tool; respects rate-limits)"


class EmptyDeck(RuntimeError):
    """The payload had the expected structure but no cards — a genuinely empty
    deck, not a changed page shape (so it must not flag the importer down)."""


def _cards_or_empty(cards: list[dict], empty: bool) -> list[dict]:
    """``empty`` = the payload's own card containers are present and hold nothing;
    entries that exist but don't parse stay "no cards parsed" (a changed shape)."""
    if not cards and empty:
        raise EmptyDeck("deck is empty")
    return cards


def _http_get(url: str, *, accept: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8")


# ---------- Archidekt: open JSON API ----------

def fetch_archidekt(deck_id: str) -> tuple[list[dict], str | None, str | None]:
    url = f"https://archidekt.com/api/decks/{deck_id}/"
    data = json.loads(_http_get(url, accept="application/json"))
    p = decksource.payload_from_archidekt(data, deck_id)
    return _cards_or_empty(p["cards"], data.get("cards") == []), p["name"], p["author"]


# ---------- MTGGoldfish: per-deck text download ----------

def fetch_mtggoldfish(deck_id: str) -> tuple[list[dict], str | None, str | None]:
    url = f"https://www.mtggoldfish.com/deck/download/{deck_id}"
    text = _http_get(url, accept="text/plain")
    # The text download carries no author.
    return decksource.parse_mtggoldfish(text), None, None


# ---------- ManaBox: plain-GET SSR page with embedded payload ----------

def fetch_manabox(deck_id: str) -> tuple[list[dict], str | None, str | None]:
    # manabox.app is Archidekt-tier (no Cloudflare/auth/browser): the deck page's
    # SSR HTML embeds the full card payload. The payload carries no author.
    url = f"https://manabox.app/decks/{deck_id}"
    html_text = _http_get(url, accept="text/html")
    return decksource.parse_manabox(html_text), decksource.deck_name_manabox(html_text), None


# ---------- Scryfall: public deck export via the sanctioned wrapper ----------

def fetch_scryfall(deck_id: str) -> tuple[list[dict], str | None, str | None]:
    # Scryfall's /decks/{id}/export/json is public + full-fidelity. It's on
    # api.scryfall.com, so it MUST go through the rate-limited/cached scryfall
    # wrapper (a bare GET would trip the scryfall guard hook), not _http_get.
    from magic_manager import scryfall
    deck = scryfall.deck_export(deck_id)
    cards = _cards_or_empty(decksource.parse_scryfall(deck), isinstance(deck.get("entries"), dict) and not any(deck["entries"].values()))
    return cards, decksource.deck_name_scryfall(deck), None


# ---------- Moxgate: open JSON of a shared deck ----------

def fetch_moxgate(code: str) -> tuple[list[dict], str | None, str | None]:
    if not (code.isascii() and code.isalnum()):
        raise ValueError("That isn't a Moxgate share link (moxgate.com/d/<code>).")
    try:
        data = json.loads(_http_get(f"https://www.moxgate.com/api/shared-decks/{code}", accept="application/json"))
    except urllib.error.HTTPError as e:
        if e.code == 410:
            raise RuntimeError("Moxgate says this deck is private now: its owner stopped sharing it.") from e
        raise
    deck = data.get("deck") or {}
    p = decksource.payload_from_moxgate(deck)
    return _cards_or_empty(p["cards"], deck.get("deckText") == ""), p["name"], p["author"]


# ---------- MTG Master: public deck page with the deck embedded ----------

def fetch_mtgmaster(slug: str) -> tuple[list[dict], str | None, str | None, str | None]:
    """Also returns the deck's own id: the address changes when the deck is renamed."""
    if not re.fullmatch(r"[A-Za-z0-9-]+", slug):
        raise ValueError("That isn't an MTG Master deck link (mtgmaster.app/decks/<name>).")
    detail = decksource.mtgmaster_deck(_http_get(f"https://mtgmaster.app/decks/{slug}", accept="text/html"))
    p = decksource.payload_from_mtgmaster(detail)
    if p["cards"] and not p["id"]:  # "KeyError" is what flags the importer down (scraper_health)
        raise RuntimeError("MTG Master's page no longer gives the deck's own id, so its format changed (KeyError: id).")
    return _cards_or_empty(p["cards"], detail.get("cards") == []), p["name"], p["author"], p["id"]


# ---------- Moxfield: Playwright authed context ----------

def fetch_moxfield(deck_id: str, *, fresh: bool) -> tuple[list[dict], str | None, str | None]:
    from magic_manager.browser_launch import NO_SERVER_BROWSER_MESSAGE, refused
    if refused():
        # --no-browser / MM_NO_SERVER_BROWSER / hosted (every hosted fetch, admins too):
        # Moxfield needs a browser on this machine, so never start one — the companion reads it.
        raise RuntimeError(NO_SERVER_BROWSER_MESSAGE)
    from moxfield_session import MoxfieldSession
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    deck_page = f"https://www.moxfield.com/decks/{deck_id}"

    def _read(ctx):
        # Piggyback on the request the SPA ITSELF makes: visiting the deck page
        # triggers the app's own GET to api2/decks/all/<id> to render the deck.
        # We intercept THAT response — it carries the correct origin, CORS,
        # cookies, and Cloudflare clearance automatically. This is far more robust
        # than injecting our own fetch (which trips CORS/CSP → "Failed to fetch")
        # or ctx.request (a separate HTTP stack that lacks CF clearance → 403).
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        matcher = lambda r: ("/decks/all/" in r.url) and (deck_id in r.url)
        try:
            with page.expect_response(matcher, timeout=30_000) as info:
                page.goto(deck_page, wait_until="domcontentloaded")
            resp = info.value
            status = resp.status
            body = resp.json() if status < 400 else None
            return status, body
        except PlaywrightTimeout:
            # No api2 call fired — likely a Cloudflare interstitial or an empty
            # SPA shell. Report what we landed on for diagnosis.
            print(f"moxfield: no api2 deck response seen; page title={page.title()!r} "
                  f"url={page.url!r}", file=sys.stderr)
            return 0, None

    # 1. Anonymous browser first — a real browser clears Cloudflare, and PUBLIC
    #    decks need no login. This is the common case and avoids any login prompt.
    if not fresh:
        # Headed real-Chrome clears Cloudflare's managed challenge without any
        # interaction for a public deck; headless is what gets the interstitial.
        with MoxfieldSession(anonymous=True, headless=False) as ctx:
            status, data = _read(ctx)
        if status and status < 400 and data is not None:
            print("moxfield: read as public deck (no login)", file=sys.stderr)
            return _moxfield_cards(data), data.get("name"), decksource.author_moxfield(data)
        if status and status not in (401, 403):
            raise RuntimeError(f"Moxfield api2 returned HTTP {status}")
        why = "is private" if status in (401, 403) else "did not load (timeout)"
        print(f"moxfield: anonymous read {why} — authenticating…", file=sys.stderr)

    # 2. Private (or --fresh): escalate to the authenticated session cascade.
    with MoxfieldSession(fresh=fresh) as ctx:
        status, data = _read(ctx)
        if status == 403:
            raise RuntimeError(
                "Moxfield returned 403 even through an authenticated browser context "
                "— Cloudflare likely changed its challenge. Use the bookmarklet "
                "fallback: click it on the deck page, then `pbpaste | uv run python "
                "scripts/import_deck.py --file -`."
            )
        if not status:
            raise RuntimeError(
                "Moxfield deck page never fired its api2 call (Cloudflare "
                "interstitial or private deck you're not logged into). Use the "
                "bookmarklet fallback: click it on the deck page, then `pbpaste | "
                "uv run python scripts/import_deck.py --file -`."
            )
        if status >= 400 or data is None:
            raise RuntimeError(f"Moxfield api2 returned HTTP {status}")
    return _moxfield_cards(data), data.get("name"), decksource.author_moxfield(data)


# ---------- MythicHub: the deck's open Chrome tab ----------

# The page embeds the deck it was loaded with. Only the entry whose id is the
# address's deck counts: after in-page navigation the embedded data is the old deck.
# ``state``: deck | absent (the page holds no such deck) | unloaded (an error,
# offline or check page) | changed (a deck page whose data we can't read).
_MYTHICHUB_JS = """(function(id){
var state = 'unloaded', d = null, el = document.getElementById('__NEXT_DATA__');
try {
  var data = el && JSON.parse(el.textContent);
  if (data && data.page === '/decks/[deckId]') {
    state = 'changed';
    d = data.props.pageProps.trpcState.json.queries.map(function(q){return q.state.data})
      .filter(function(x){return x && x.id === id})[0];
    if (!d) state = 'absent';
    else if (Array.isArray(d.cards)) state = 'deck';
  } else if (data && data.page !== '/_error') state = 'absent';
} catch (e) {}
return JSON.stringify({title: document.title, state: state, deck: state !== 'deck' ? null :
  {id: d.id, name: d.name, owner: {username: (d.owner || {}).username}, cards: d.cards.map(function(c){
    var m = c.multiverseCard || {};
    return {amount: c.amount, finish: c.finish, role: c.role, multiverseCard: {scryfallId: m.scryfallId, name: m.name,
      setCode: m.setCode, collectorNumberStr: m.collectorNumberStr}}})}});
})('%s')"""


def _is_mythichub(url: str) -> bool:
    try:
        return decksource.source_of(url) == "mythichub"
    except ValueError:
        return False


def fetch_mythichub(deck_id: str) -> tuple[list[dict], str | None, str | None]:
    from magic_manager import storefetch, tabs
    from magic_manager.browser_launch import refused
    if refused():
        raise RuntimeError("MythicHub decks are read from an open Chrome tab on your own Mac, which this app can't "
                           "reach. Use the deck's Export on MythicHub and paste the list instead.")
    uuid.UUID(deck_id)  # goes into the page script: never anything but a uuid
    read = tabs.read_tabs("chrome")
    url = next((t.url for t in read.tabs if f"/decks/{deck_id}" in t.url.lower() and _is_mythichub(t.url)), None)
    gone = "Open the MythicHub deck in Chrome, then import it again: it's read from the open tab."
    if url is None:
        raise RuntimeError(" ".join([gone, *read.warnings]))
    storefetch.wake_tab(url, gone=gone)
    data = storefetch.run_in_tab(url, _MYTHICHUB_JS % deck_id, gone=gone)
    if not data["deck"]:
        storefetch.wake_tab(url, gone=gone, reload=True)
        data = storefetch.run_in_tab(url, _MYTHICHUB_JS % deck_id, gone=gone)
    if not data["deck"]:
        if "just a moment" in str(data.get("title")).lower():
            raise RuntimeError("MythicHub blocked the page behind its browser check: finish the check in the tab, then import again.")
        if data["state"] == "absent":
            raise RuntimeError("MythicHub's page doesn't show this deck: it may be private or removed.")
        if data["state"] == "unloaded":
            raise RuntimeError("MythicHub's page didn't load: check the tab in Chrome, then import again.")
        return [], None, None  # → "no cards parsed": the page's data changed shape
    p = decksource.payload_from_mythichub(data["deck"])
    return _cards_or_empty(p["cards"], data["deck"]["cards"] == []), p["name"], p["author"]


def _moxfield_cards(data: dict) -> list[dict]:
    boards = data.get("boards")
    known = [b for k, b in boards.items() if str(k).lower() in decksource.MOXFIELD_BOARD_MAP] if isinstance(boards, dict) else []
    empty = bool(known) and all(isinstance(b, dict) and b.get("cards") == {} for b in known)
    return _cards_or_empty(decksource.parse_moxfield(data), empty)


# ---------- --file passthrough (bookmarklet / manual JSON) ----------

def fetch_from_file(path: str) -> tuple[list[dict], str | None, str | None]:
    raw = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    payload = json.loads(raw)
    if isinstance(payload, dict):
        cards = payload.get("cards") or []
        return cards, payload.get("name"), payload.get("author")
    return payload, None, None


def main() -> int:
    ap = argparse.ArgumentParser(description="Fetch a deck from a supported deck site.")
    ap.add_argument("url", nargs="?", help=f"Deck URL ({'/'.join(s.key for s in decksource.DECK_SITES)}).")
    ap.add_argument("--file", help="Read normalized-cards JSON from a file, or '-' for stdin (bookmarklet path).")
    ap.add_argument("--fresh", action="store_true", help="Moxfield: force re-login (ignore persisted session).")
    ap.add_argument("--no-browser", action="store_true",
                    help="Never open a browser on this machine (Moxfield is then refused; the web app passes "
                         "it for non-admins when hosted — they read Moxfield with the browser companion).")
    args = ap.parse_args()
    if args.no_browser:
        from magic_manager.browser_launch import NO_SERVER_BROWSER_ENV
        os.environ[NO_SERVER_BROWSER_ENV] = "1"

    if args.file is not None:
        cards, name, author = fetch_from_file(args.file)
        source, deck_id = "file", None
    elif args.url:
        source = decksource.source_of(args.url)
        deck_id = decksource.deck_id_from_url(args.url)
        print(f"import_deck: source={source} id={deck_id}", file=sys.stderr)
        try:
            options = {"fresh": args.fresh} if source == "moxfield" else {}
            cards, name, author, *own_id = globals()[f"fetch_{source}"](deck_id, **options)
            deck_id = next(filter(None, own_id), deck_id)  # the site's lasting id, when the address isn't one
        except (urllib.error.HTTPError, urllib.error.URLError) as e:
            print(f"import_deck: fetch failed: {e}", file=sys.stderr)
            return 1
        except json.JSONDecodeError as e:  # "non-JSON" is what flags the importer down (scraper_health)
            print(f"import_deck: the site returned non-JSON, so its page or API changed: {e}", file=sys.stderr)
            return 1
        except (RuntimeError, ValueError) as e:  # includes EmptyDeck → "import_deck: deck is empty"
            print(f"import_deck: {e}", file=sys.stderr)
            return 1
    else:
        ap.error("provide a deck URL or --file")
        return 2

    name = (name or "").strip() or None  # Moxfield names can carry line breaks
    if not cards:
        print("import_deck: no cards parsed (empty deck, or the payload shape changed)", file=sys.stderr)
        return 1

    print(f"import_deck: parsed {len(cards)} card rows"
          + (f" (author: {author})" if author else ""), file=sys.stderr)
    json.dump({"source": source, "id": deck_id, "name": name, "author": author, "cards": cards},
              sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
