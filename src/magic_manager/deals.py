"""Deals: open shopping tabs → store prices → what each listing is → vs market.

Composes :mod:`tabs` (read the browser), :mod:`vendors` + :mod:`storefetch`
(the recipe book), :mod:`listing_match` (what a listing is) and :mod:`valuation`
(what it is worth). Deltas are at FACE price — no-tax is a tiebreaker only.
"""
from __future__ import annotations

import json
import logging
import re
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from . import db, earmarks, listing_match, market, mtgjson, scryfall, sets, sld, storefetch, storepage, tabs as tabs_mod, vendors


def open_tabs(browser: str = "chrome", **read_kw) -> dict:
    """Your open tabs (read on this Mac) sorted by :func:`sort_tabs`."""
    return sort_tabs(tabs_mod.read_tabs(browser, **read_kw))


def supplied_tabs(rows: list[dict]) -> dict:
    """Tabs the browser companion read in the user's own browser (``url`` +
    ``title`` each, only the store sites it was allowed to see), sorted by
    :func:`sort_tabs` exactly like a local read."""
    return sort_tabs(tabs_mod.collect(
        [(r["url"], r.get("title") or "", int(r.get("window") or 1), i) for i, r in enumerate(rows, 1)],
        browser="extension"))


def sort_tabs(read: tabs_mod.TabRead) -> dict:
    """Tabs sorted into: product pages per catalogued store, Shopify-shaped
    stores without a recipe yet, and a count of everything else."""
    stores: dict[str, dict] = {}
    candidates: dict[str, list[dict]] = defaultdict(list)
    store_pages = other = 0
    for t in read.tabs:
        m = vendors.classify(t.host, urlsplit(t.url).path)
        entry = {"url": t.url, "title": t.title, "window": t.window, "tab": t.tab}
        if m.kind == "product":
            v = m.vendor
            s = stores.setdefault(v.key, {"key": v.key, "name": v.name, "mode": v.mode,
                                          "no_sales_tax": v.no_sales_tax, "tabs": []})
            s["tabs"].append(entry)
        elif m.kind == "store_page":
            store_pages += 1
        elif m.kind == "maybe_shopify":
            candidates[t.host].append(entry)
        else:
            other += 1
    order = [v.key for v in vendors.catalog()]
    return {
        "browser": read.browser, "windows": read.windows, "windows_read": read.windows_read,
        "warnings": read.warnings,
        "stores": sorted(stores.values(), key=lambda s: order.index(s["key"])),
        "uncatalogued": [{"host": h, "tabs": ts} for h, ts in sorted(candidates.items(), key=lambda kv: -len(kv[1]))],
        "store_pages": store_pages, "other": other,
        "dropped_local": read.dropped_local, "duplicates": read.duplicates,
    }


# A TCGplayer product page (what Market → Secret Lair's Watch saves). TCGplayer
# has no store recipe (rendered + bot-walled); a watched one is priced from its
# TCGplayer MARKET price instead of reading the page.
_TCGPLAYER_PRODUCT = re.compile(r"^https://(?:www\.)?tcgplayer\.com/product/\d+")
TCGPLAYER_MARKET = "TCGplayer market"


def is_market_link(url: str) -> bool:
    return bool(_TCGPLAYER_PRODUCT.match(url or ""))


def _market_read(row: dict, choice: dict | None) -> None:
    """Fill a TCGplayer-product row from the market price of the product it is watched as."""
    if choice is None or choice.get("kind") == "single":
        row["error"] = "Not a product page of a catalogued store."
        return
    c = market.product_cost(choice["kind"], choice["set_code"], choice["name"], choice.get("finish"))
    row.update(vendor="tcgplayer", price=c["market"], currency="USD", title=choice["name"], signal="market")
    if c["market"] is None:
        row["error"] = "TCGplayer has no market price for this yet."


def read_prices(urls: list[str], *, progress=None, fresh: bool = False,
                pages: dict[str, dict] | None = None, tabs_on_mac: bool = True) -> list[dict]:
    """Price + stock for each product URL with its store's recipe. Never raises
    per URL: each row carries ``error`` (blocked, tab closed, JS events off, …)
    so one bad page doesn't sink the batch. A ``JsEventsOff`` is reported once
    and the remaining open-tab reads are skipped with the same message. A
    watched TCGplayer product link reads its product's TCGplayer market price.
    ``pages`` = rendered tabs the browser companion already read (url →
    ``{title, head, ld, text}``), used instead of reading the tab on this Mac;
    with ``tabs_on_mac=False`` (the companion read them) an open-tab page it
    couldn't read is reported, never read here."""
    rows: list[dict] = []
    js_off: str | None = None
    market_ids = watched_identities([u for u in urls if is_market_link(u)])
    for i, url in enumerate(urls, 1):
        if progress:
            progress(i, len(urls), url)
        row: dict = {"url": url, "price": None, "currency": None, "available": None, "title": None, "signal": "", "error": None}
        try:
            if is_market_link(url):
                _market_read(row, market_ids.get(url))
                rows.append(row)
                continue
            parts = urlsplit(url)
            m = vendors.classify(parts.hostname or "", parts.path)
            if m.vendor and m.vendor.mode == "rendered" and url not in (pages or {}):
                if not tabs_on_mac:
                    raise storefetch.TabGone(COMPANION_UNREAD)
                if js_off:
                    raise storefetch.JsEventsOff(js_off)
            v, listing = storefetch.read(url, fresh=fresh, rendered=(pages or {}).get(url))
            row.update(vendor=v.key, price=listing.price, currency=listing.currency,
                       available=listing.available, title=listing.title, signal=listing.signal)
            if listing.price is None:
                row["error"] = "No price found on the page — the store’s page may have changed."
        except storefetch.JsEventsOff as e:
            js_off = str(e)
            row["error"] = js_off
        except (storepage.Blocked, storefetch.TabGone, storefetch.TabUnreadable, LookupError) as e:
            row["error"] = str(e)[:1].upper() + str(e)[1:]
            row["not_counted"] = isinstance(e, storepage.NotCounted)  # a page the recipe skips isn't a failed read
        except Exception as e:  # noqa: BLE001 — one store's surprise never sinks the batch
            row["error"] = f"Couldn’t read this page ({type(e).__name__})."
        rows.append(row)
    _record_store_health(rows)
    return rows


COMPANION_UNREAD = "The browser companion couldn’t read this page — open it in this browser, then read again."


def reads_in_browser(url: str) -> bool:
    """A product page of an open-tab (``rendered``) store: read from a browser tab."""
    parts = urlsplit(url)
    m = vendors.classify(parts.hostname or "", parts.path)
    return bool(m.vendor and m.vendor.mode == "rendered" and m.kind == "product")


def _record_store_health(rows: list[dict]) -> None:
    """Each store read is a health signal (docs/scraper-health.md): a price
    read → ok, a page that loaded but had no price → the recipe is down.
    Blocked / closed-tab / JS-off reads say nothing about the recipe."""
    from . import scraper_health
    uses = []
    for r in rows:
        if not r.get("vendor"):
            continue
        key = scraper_health.store_key(r["vendor"])
        if r.get("price") is not None:
            uses.append((key, "ok", None))
        elif (r.get("error") or "").startswith("No price found"):
            uses.append((key, "fail", "scrape.no_price"))
    scraper_health.record_uses(uses)


# ---------- what each listing is, and what it's worth ----------

_MATCH_KEY = "deals.match:"


def confirmed_matches(urls: list[str]) -> dict[str, dict]:
    """Your confirmed matches (url → {kind, set_code, name, scryfall_id, finish})."""
    if not urls:
        return {}
    with db.connect() as conn:
        rows = conn.execute(f"SELECT key, value FROM settings WHERE key IN ({','.join('?' * len(urls))})",
                            [_MATCH_KEY + u for u in urls]).fetchall()
    return {r[0][len(_MATCH_KEY):]: json.loads(r[1]) for r in rows}


def confirm_match(url: str, choice: dict | None) -> None:
    """Remember (or, with ``None``, forget) what a listing is."""
    with db.connect() as conn:
        if choice is None:
            conn.execute("DELETE FROM settings WHERE key = ?", (_MATCH_KEY + url,))
        else:
            keep = {k: choice.get(k) for k in ("kind", "set_code", "name", "scryfall_id", "finish")}
            with db.catalog_first(conn):  # §25.3: the printing commits before the user write
                _ensure_local_printing(conn, keep)
            conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                         (_MATCH_KEY + url, json.dumps(keep)))


def _ensure_local_printing(conn, choice: dict) -> None:
    """A single offered from a Scryfall fallback may not be in ``cards`` yet; add
    it so ``_value`` can price it."""
    sid = choice.get("scryfall_id")
    if choice.get("kind") != "single" or not sid:
        return
    if conn.execute("SELECT 1 FROM cards WHERE scryfall_id = ?", (sid,)).fetchone():
        return
    try:
        found, _ = scryfall.collection([{"id": sid}])
    except scryfall.ScryfallError:
        return                      # offline: the confirmation is still kept, just unpriced
    sets.upsert_lookup_cards(conn, found)


def _cand(c: listing_match.Candidate, kind: str) -> dict:
    return {"kind": kind, "set_code": c.set_code, "name": c.name, "scryfall_id": c.scryfall_id,
            "finish": c.finish, "price": c.price}


def _value(choice: dict, cache: dict | None = None) -> dict:
    """Market + contents for a matched listing. Sealed products and Secret Lair
    drops go through ``market.product_cost`` (memoized 30 min — the same figures
    the product inspector shows); a single is its printing's price."""
    if choice["kind"] == "single":
        price = choice.get("price")
        if price is None and choice.get("scryfall_id"):
            with db.connect() as conn:
                r = conn.execute("SELECT prices_usd, prices_usd_foil FROM cards WHERE scryfall_id = ?", (choice["scryfall_id"],)).fetchone()
            if r:
                price = r[1] if choice.get("finish") == "foil" else r[0]
        return {"market": price, "contents": None, "partial": False}
    c = market.product_cost(choice["kind"], choice["set_code"], choice["name"], choice.get("finish"))
    return {"market": c["market"], "contents": c["contents"], "partial": bool(c["unpriced"])}


def compare(row: dict, *, confirmed: dict | None = None, cache: dict | None = None) -> dict:
    """Add what the listing is and what it's worth to a price row: ``kind``,
    ``status`` (matched | ambiguous | unmatched | skipped | confirmed), ``match``,
    ``candidates``, ``note``, ``market``, ``contents``, ``delta`` (face price −
    market; never pre-discounted for tax) and ``pct``."""
    cache = {} if cache is None else cache
    out = {**row, "kind": None, "status": None, "match": None, "candidates": [], "note": "",
           "market": None, "contents": None, "partial": False, "delta": None, "pct": None}
    if confirmed:
        out.update(kind=confirmed["kind"], status="confirmed", match=confirmed)
    elif row.get("title"):
        m = listing_match.match(row["title"], row.get("price"))
        out.update(kind=m.kind, status=m.status, note=m.note,
                   match=_cand(m.match, m.kind) if m.match else None,
                   candidates=[_cand(c, m.kind) for c in m.candidates])
    if out["match"]:
        try:
            out.update(_value(out["match"], cache))
        except Exception as e:  # noqa: BLE001 — a valuation miss shouldn't hide the price
            out["note"] = f"Couldn’t value it: {e}"
    if out["market"] is not None and row.get("price") is not None:
        out["delta"] = round(row["price"] - out["market"], 2)
        out["pct"] = round(out["delta"] / out["market"] * 100, 1) if out["market"] else None
    return out


def watched_identities(urls: list[str]) -> dict[str, dict]:
    """Watched (earmarked) links → the product you watch them as (a confirmation)."""
    if not urls:
        return {}
    with db.connect() as conn:
        rows = conn.execute(
            f"SELECT l.store_url, p.set_code, p.product_name, p.subtype, p.kind, p.scryfall_id, p.finish FROM earmark_links l "
            f"JOIN earmarked_products p USING (product_id) WHERE l.store_url IN ({','.join('?' * len(urls))})", urls).fetchall()
    return {r[0]: _earmark_choice(r[1], r[2], r[3], kind=r[4], scryfall_id=r[5], finish=r[6]) for r in rows}


def _earmark_choice(set_code: str, name: str, subtype: str | None, *, kind: str = "sealed",
                    scryfall_id: str | None = None, finish: str | None = None) -> dict:
    if kind == "single":
        return {"kind": "single", "set_code": set_code, "name": name, "scryfall_id": scryfall_id,
                "finish": finish or "nonfoil", "price": None}
    if set_code == "sld" and not sld.is_commander_deck(name):
        return {"kind": "sld", "set_code": "sld", "name": sld.strip_foil_edition(name.replace(" (Foil Edition)", "")),
                "finish": subtype or "nonfoil"}
    return {"kind": "sealed", "set_code": set_code, "name": name}


def read_and_compare(urls: list[str], *, progress=None, fresh: bool = False,
                     pages: dict[str, dict] | None = None, tabs_on_mac: bool = True) -> list[dict]:
    """Read every product page's price, then what it is and what it's worth.
    Prices of watched links are added to their history."""
    rows = read_prices(urls, progress=progress, fresh=fresh, pages=pages, tabs_on_mac=tabs_on_mac)
    earmarks.record_reads(rows)
    watched = watched_identities(urls)
    confirmed = {**watched, **confirmed_matches(urls)}
    cache: dict = {}
    out = []
    for i, r in enumerate(rows, 1):
        if progress:
            progress(i, len(rows), f"valuing {r.get('title') or r['url']}")
        out.append({**compare(r, confirmed=confirmed.get(r["url"]), cache=cache), "watching": r["url"] in watched})
    return out



# ---------- watching (earmarks + price history) ----------

class NotWatchable(ValueError):
    """Only sealed products, Secret Lair drops and single printings can be watched."""


def watch(url: str, choice: dict, *, price: float | None, currency: str | None = "USD") -> dict:
    """Earmark the product a listing sells at that store (validated through
    :func:`earmarks.resolve_identity`); the asking price starts its history."""
    kind = choice.get("kind")
    if kind == "single":
        return _watch_single(url, choice, price=price, currency=currency)
    if kind not in ("sealed", "sld"):
        raise NotWatchable("Only sealed products, Secret Lair drops and single cards can be watched.")
    name = choice["name"]
    if kind == "sld" and choice.get("finish") == "foil":
        name += " Foil Edition"
    ident = earmarks.resolve_identity(choice["set_code"], name)
    return earmarks.earmark_add(
        ident["set_code"], ident["name"], url, product_uuid=ident.get("uuid"), category=ident.get("category"),
        subtype=ident.get("subtype"), release_date=ident.get("release_date"), card_count=ident.get("card_count"),
        asking_price=price, currency=currency or "USD")


def _watch_single(url: str, choice: dict, *, price: float | None, currency: str | None) -> dict:
    """Earmark one printing (V31 single earmark), validated by ``earmarks.resolve_single``."""
    with db.connect() as conn:
        row = conn.execute("SELECT set_code, collector_number FROM cards WHERE scryfall_id = ?",
                           (choice.get("scryfall_id"),)).fetchone()
    if row is None:
        raise NotWatchable("Pick the exact printing first, then watch it.")
    ident = earmarks.resolve_identity(row[0], None, collector_number=row[1], finish=choice.get("finish") or "nonfoil")
    return earmarks.earmark_add(
        ident["set_code"], ident["name"], url, category=ident.get("category"), subtype=ident.get("subtype"),
        release_date=ident.get("release_date"), asking_price=price, currency=currency or "USD", kind="single",
        scryfall_id=ident["scryfall_id"], collector_number=ident["collector_number"], finish=ident["finish"])


def unwatch(url: str) -> dict:
    return earmarks.earmark_remove_link(url)


def _store_name(url: str, saved: str | None) -> str | None:
    """The catalogue's store name for a link (earmarks saved before the catalogue keep a host)."""
    if is_market_link(url):
        return TCGPLAYER_MARKET
    parts = urlsplit(url)
    v = vendors.classify(parts.netloc, parts.path).vendor
    return v.name if v else saved


def watchlist(*, progress=None, values: bool = True) -> list[dict]:
    """Every watched product: each store's latest price + stock + when read, the
    first price seen there (a failed read — NULL price — is skipped, flagged
    ``read_failed``), the best current in-stock price, and — with
    ``values`` — market + cards inside and the face-price gap. Best deals first.
    ``values=False`` is instant (no valuation): the web app fills values per
    product from ``market.product_cost``."""
    products = earmarks.earmark_list()
    history = earmarks.price_history([l.link_id for p in products for l in p.links])
    targets = earmarks.targets()
    cache: dict = {}
    out = []
    for i, p in enumerate(products, 1):
        if progress:
            progress(i, len(products), p.product_name)
        choice = _earmark_choice(p.set_code, p.product_name, p.subtype, kind=p.kind,
                                 scryfall_id=p.scryfall_id, finish=p.finish)
        try:
            value = _value(choice, cache) if values or choice["kind"] == "single" else {}
        except Exception as e:  # noqa: BLE001 — still show the prices
            value = {"market": None, "contents": None, "partial": False, "error": str(e)}
        stores = []
        for l in p.links:
            h = history.get(l.link_id) or []
            # A NULL-price row is a failed read: the store's figures come from its newest
            # NON-NULL row, and ``read_failed`` flags that the latest read didn't land.
            good = [x for x in h if x["price"] is not None]
            snapshot = {"price": l.asking_price, "available": None, "read_at": l.captured_at, "source": "snapshot"}
            last = good[-1] if good else snapshot
            first = good[0] if good else last
            seen = [x["price"] for x in (good or [last]) if x["price"] is not None]
            stores.append({
                "url": l.store_url, "store": _store_name(l.store_url, l.store_name), "price": last["price"], "available": last["available"],
                "read_in_browser": reads_in_browser(l.store_url),
                "read_at": last["read_at"], "read": last["source"] == "read",
                "read_failed": bool(h) and h[-1]["price"] is None,
                "first_price": first["price"], "first_at": first["read_at"],
                "change": None if last["price"] is None or first["price"] is None else round(last["price"] - first["price"], 2),
                "low": min(seen, default=None), "high": max(seen, default=None),
                "history": [{"price": x["price"], "at": x["read_at"]} for x in h],
            })
        live = [s for s in stores if s["price"] is not None and s["available"] is not False]
        best = min(live or [s for s in stores if s["price"] is not None], key=lambda s: s["price"], default=None)
        market = value.get("market")
        delta = None if best is None or market is None else round(best["price"] - market, 2)
        target = targets.get(p.product_id)
        threshold = earmarks.target_threshold(target, market)
        out.append({
            "product_id": p.product_id, "target": target, "target_price": threshold,
            "target_met": _target_met(stores, threshold),
            "set_code": choice["set_code"], "name": choice["name"], "kind": choice["kind"], "finish": choice.get("finish"),
            "scryfall_id": choice.get("scryfall_id"), "category": p.category, "subtype": p.subtype,
            "release_date": p.release_date, "market": market, "contents": value.get("contents"),
            "partial": value.get("partial", False), "best_price": best["price"] if best else None,
            "best_store": best["store"] if best else None, "best_url": best["url"] if best else None,
            "delta": delta, "pct": None if delta is None or not market else round(delta / market * 100, 1),
            "stores": sorted(stores, key=lambda s: (s["price"] is None, s["price"] or 0)),
            "error": value.get("error"),
        })
    return sorted(out, key=lambda r: (r["pct"] is None, r["pct"] if r["pct"] is not None else 0))


def _fresh(read_at: str | None, now: datetime) -> bool:
    try:
        at = datetime.fromisoformat(read_at or "")
    except ValueError:
        return False
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return now - at <= timedelta(days=earmarks.TARGET_FRESH_DAYS)


def _trusted(stores: list[dict], failed: frozenset[str], now: datetime) -> list[dict]:
    """In-stock stores whose price can be trusted: latest read didn't fail
    (persisted ``read_failed``, or this job's ``failed`` URLs) and is fresh."""
    return [s for s in stores if s["price"] is not None and s["available"] is not False
            and not s.get("read_failed") and s["url"] not in failed and _fresh(s.get("read_at"), now)]


def _target_met(stores: list[dict], threshold: float | None, failed: frozenset[str] = frozenset(),
                *, now: datetime | None = None) -> bool | None:
    """Met: the best in-stock price is at or under ``threshold``. Only a price we
    can trust counts: not from a store whose latest read FAILED (``failed``
    URLs), and read or saved within ``earmarks.TARGET_FRESH_DAYS``."""
    if threshold is None:
        return None
    now = now or datetime.now(timezone.utc)
    in_stock = min((s["price"] for s in _trusted(stores, failed, now)), default=None)
    return in_stock is not None and in_stock <= threshold


def _with_target_prices(rows: list[dict], failed: frozenset[str] = frozenset()) -> list[dict]:
    """Fill each percentage target's price from the product's market price
    (``market.product_cost``, memoized) — a sealed product's market isn't in
    the instant watchlist — and re-judge ``target_met`` without ``failed`` stores."""
    for r in rows:
        if failed:
            r["target_met"] = _target_met(r["stores"], r["target_price"], failed)
        if r["target"] and r["target_price"] is None and r["kind"] != "single":
            try:
                market_price = _value(_earmark_choice_of(r))["market"]
            except (LookupError, scryfall.ScryfallError, mtgjson.MtgJsonError):
                continue  # expected: no market, no threshold
            except Exception:  # noqa: BLE001 — a code bug, not "no market price"; keep the instant watchlist alive
                logging.getLogger(__name__).exception("BUG: target price for %r failed unexpectedly", r.get("name"))
                continue
            r["target_price"] = earmarks.target_threshold(r["target"], market_price)
            r["target_met"] = _target_met(r["stores"], r["target_price"], failed)
    return rows


def _earmark_choice_of(row: dict) -> dict:
    return {"kind": row["kind"], "set_code": row["set_code"], "name": row["name"], "finish": row.get("finish"),
            "scryfall_id": row.get("scryfall_id")}


def read_watched(*, progress=None, pages: dict[str, dict] | None = None, tabs_on_mac: bool = True) -> dict:
    """Read every watched link's price (its history grows), then report the
    products whose target was met by THIS read: met now (best in-stock price at
    or under the target) and not met just before. A store this read failed on
    can't meet a target (its price is an old one; the failed read is kept in the
    history, so the watchlist says so too). Reads bypass the page cache. Returns ``{rows, read,
    newly_met}`` — ``rows`` is the instant watchlist, ``read`` the price rows.
    ``pages``/``tabs_on_mac``: open-tab store pages the browser companion read
    (see :func:`read_prices`)."""
    before = {r["product_id"]: r for r in _with_target_prices(watchlist(values=False))}
    read = read_and_compare(watched_urls(), progress=progress, fresh=True, pages=pages, tabs_on_mac=tabs_on_mac)
    failed = frozenset(x["url"] for x in read if x.get("error") or x.get("price") is None)
    rows = _with_target_prices(watchlist(values=False), failed)
    newly = []
    for r in rows:
        if not r["target_met"]:
            continue
        prev = before.get(r["product_id"])
        if prev is None or prev["target_met"] is not True:
            now = datetime.now(timezone.utc)
            best = min(_trusted(r["stores"], failed, now), key=lambda s: s["price"])
            newly.append({"product_id": r["product_id"], "name": r["name"], "kind": r["kind"], "set_code": r["set_code"],
                          "finish": r.get("finish"), "scryfall_id": r.get("scryfall_id"),
                          "price": best["price"], "store": best["store"], "url": best["url"], "target_price": r["target_price"]})
    return {"rows": rows, "read": read, "newly_met": newly}


def watched_urls() -> list[str]:
    return [l.store_url for p in earmarks.earmark_list() for l in p.links]
