"""V32 earmark price history + Deals watching (watch, record reads, watchlist)."""
from __future__ import annotations

import sqlite3

import pytest

from magic_manager import db, deals, earmarks, market, sealed, valuation


@pytest.fixture
def stub_identity(monkeypatch):
    monkeypatch.setattr(earmarks, "resolve_identity", lambda set_code, name: {
        "kind": "sealed", "set_code": set_code, "name": name, "uuid": "u-1", "category": "deck"})
    monkeypatch.setattr(valuation, "value_sealed_product", lambda set_code, name, **kw: sealed.ProductValuation(
        label=name, kind="sealed", sealed_market=80.0, intrinsic=95.0))
    monkeypatch.setattr(sealed, "identify_product", lambda set_code, name: {"name": name, "category": "deck"})
    market._cost_memo.clear()
    yield
    market._cost_memo.clear()


def test_v32_seeds_history_from_existing_asking_prices(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    monkeypatch.setenv("MAGIC_MANAGER_DB", str(path))
    with db.connect():
        pass
    with sqlite3.connect(path) as c:      # pretend the DB predates V32, with one priced + one unpriced link
        c.execute("DROP TABLE earmark_prices")
        c.execute("DROP TABLE card_price_history")  # V38 would re-run on the rewound DB
        c.execute("DROP TABLE price_series")
        c.execute("DROP TABLE price_history_days")
        c.execute("DROP INDEX cards_tcgplayer_idx")
        c.execute("DROP INDEX cards_tcgplayer_etched_idx")
        c.execute("ALTER TABLE cards DROP COLUMN tcgplayer_id")
        c.execute("ALTER TABLE cards DROP COLUMN tcgplayer_etched_id")
        c.execute("ALTER TABLE cards DROP COLUMN layout")
        c.execute("ALTER TABLE cards DROP COLUMN back_image_uri")
        c.execute("ALTER TABLE decks DROP COLUMN printing_policy")
        c.execute("ALTER TABLE deck_cards DROP COLUMN keep_exact")
        c.execute("UPDATE schema_version SET version = 31")
        c.execute("INSERT INTO earmarked_products (set_code, product_name, earmarked_at) VALUES ('c13', 'Deck', '2026-09-05T00:00:00+00:00')")
        c.execute("INSERT INTO earmark_links (product_id, store_url, asking_price, captured_at) VALUES (1, 'https://a/x', 59.99, '2026-09-05T19:04:29+00:00')")
        c.execute("INSERT INTO earmark_links (product_id, store_url, asking_price, captured_at) VALUES (1, 'https://b/y', NULL, '2026-09-05T19:04:29+00:00')")
    with db.connect() as conn:
        rows = conn.execute("SELECT link_id, price, read_at, source FROM earmark_prices").fetchall()
        assert [tuple(r) for r in rows] == [(1, 59.99, "2026-09-05T19:04:29+00:00", "snapshot")]
        assert conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == db.CURRENT_VERSION
        # Concurrent first connections can each run the script before the version
        # bump lands; a second run must not duplicate the seed.
        conn.executescript(db.SCHEMA_V32)
        assert conn.execute("SELECT COUNT(*) FROM earmark_prices").fetchone()[0] == 1


def test_watch_records_history_and_reads_append(tmp_db, stub_identity):
    url = "https://cashcardsunlimited.com/products/2018-commander-deck?variant=1"
    deals.watch(url, {"kind": "sealed", "set_code": "c18", "name": "Commander 2018 Commander Deck Adaptive Enchantment"}, price=69.99)
    assert earmarks.record_reads([{"url": url, "price": 64.99, "currency": "USD", "available": True},
                                  {"url": "https://elsewhere/x", "price": 1.0}]) == 1
    w = deals.watchlist()
    assert len(w) == 1
    store = w[0]["stores"][0]
    assert (store["price"], store["first_price"], store["change"], store["read"], store["available"]) == (64.99, 69.99, -5.0, True, True)
    assert (w[0]["best_price"], w[0]["market"], w[0]["delta"], w[0]["pct"]) == (64.99, 80.0, -15.01, -18.8)
    assert [h["price"] for h in store["history"]] == [69.99, 64.99]
    deals.unwatch(url)
    with db.connect() as conn:                           # history goes with its link
        assert conn.execute("SELECT COUNT(*) FROM earmark_prices").fetchone()[0] == 0


def test_watch_a_single_printing(tmp_db, seed_cards, make_card):
    sid = "44444444-0000-0000-0000-000000000011"
    seed_cards([make_card(id=sid, name="Exemplar of Light", set="pfdn", collector_number="11p",
                          finishes=["nonfoil", "foil"], prices={"usd": "21.47", "usd_foil": "30.00"})])
    url = "https://pokeboxusa.com/products/exemplar"
    deals.watch(url, {"kind": "single", "set_code": "pfdn", "name": "Exemplar of Light (PFDN 11p)",
                      "scryfall_id": sid, "finish": "foil"}, price=29.99)
    [p] = earmarks.earmark_list()
    assert (p.kind, p.collector_number, p.finish, p.scryfall_id) == ("single", "11p", "foil", sid)
    [w] = deals.watchlist(values=False)
    assert (w["kind"], w["scryfall_id"], w["finish"], w["market"], w["best_price"]) == ("single", sid, "foil", 30.0, 29.99)
    assert deals.watched_identities([url])[url]["kind"] == "single"
    with pytest.raises(deals.NotWatchable):
        deals.watch("https://x/p", {"kind": "single", "set_code": "fdn", "name": "Card", "scryfall_id": "nope"}, price=1.0)
    with pytest.raises(deals.NotWatchable):
        deals.watch("https://x/q", {"kind": "unknown", "set_code": "x", "name": "Thing"}, price=1.0)


def test_watched_links_count_as_confirmed(tmp_db, stub_identity):
    url = "https://manyrealms.com/products/x"
    deals.watch(url, {"kind": "sealed", "set_code": "hob", "name": "The Hobbit Bundle"}, price=50.0)
    assert deals.watched_identities([url, "https://other"]) == {url: {"kind": "sealed", "set_code": "hob", "name": "The Hobbit Bundle"}}
    assert deals._earmark_choice("sld", "Secret Lair Commander Deck Goblin Storm", "commander") == {
        "kind": "sealed", "set_code": "sld", "name": "Secret Lair Commander Deck Goblin Storm"}
    assert deals._earmark_choice("sld", "Goblingram (Foil Edition)", "foil") == {"kind": "sld", "set_code": "sld", "name": "Goblingram", "finish": "foil"}


def test_watched_tcgplayer_link_reads_its_market_price(tmp_db, stub_identity, monkeypatch):
    """Market → Secret Lair watches a drop at its TCGplayer product page: no store recipe
    reads that page, so a refresh records the product's TCGplayer market price instead."""
    from magic_manager import storefetch
    url = "https://www.tcgplayer.com/product/694967"
    deals.watch(url, {"kind": "sealed", "set_code": "c18", "name": "Deck"}, price=75.0)
    monkeypatch.setattr(storefetch, "read", lambda *a, **k: pytest.fail("TCGplayer pages are never fetched"))
    rows = deals.read_and_compare([url, "https://www.tcgplayer.com/product/1"])
    watched, unwatched = rows
    assert (watched["price"], watched["signal"], watched["error"], watched["vendor"]) == (80.0, "market", None, "tcgplayer")
    assert unwatched["price"] is None and unwatched["error"] == "Not a product page of a catalogued store."
    store = deals.watchlist(values=False)[0]["stores"][0]
    assert (store["store"], store["price"], store["first_price"], store["read"]) == ("TCGplayer market", 80.0, 75.0, True)


def test_watched_tcgplayer_link_without_market_price(tmp_db, stub_identity, monkeypatch):
    url = "https://www.tcgplayer.com/product/694967"
    deals.watch(url, {"kind": "sealed", "set_code": "c18", "name": "Deck"}, price=75.0)
    monkeypatch.setattr(valuation, "value_sealed_product", lambda set_code, name, **kw: sealed.ProductValuation(
        label=name, kind="sealed", sealed_market=None))
    market._cost_memo.clear()
    row = deals.read_prices([url])[0]
    assert row["price"] is None and row["error"] == "TCGplayer has no market price for this yet."


def test_shopify_requested_variant_never_falls_back_to_another_variants_price():
    from magic_manager import storepage
    product = {"title": "Decks", "variants": [{"id": 1, "title": "Lorehold", "price": 5000, "available": True},
                                              {"id": 2, "title": "Quandrix", "price": 4000, "available": True}]}
    with pytest.raises(LookupError, match="no longer has this variant"):   # unknown variant: no price, not the cheapest
        storepage.read_shopify(product, "999")
    assert storepage.read_shopify(product, "1").price == 50.0
    assert storepage.read_shopify(product).price == 40.0                   # none requested: cheapest


def test_a_gone_shopify_variant_is_a_failed_read_not_a_down_recipe(tmp_db, monkeypatch):
    """A delisted variant must not flag the store's recipe as down (scrape.no_price)."""
    import json
    from magic_manager import scraper_health, storefetch
    product = {"title": "Decks", "variants": [{"id": 1, "title": "Lorehold", "price": 5000, "available": True}]}
    monkeypatch.setattr(storefetch, "_get", lambda url, **kw: (200, json.dumps(product)))
    uses = []
    monkeypatch.setattr(scraper_health, "record_uses", lambda u: uses.extend(u))
    [row] = deals.read_prices(["https://www.stompinggroundstcg.com/products/decks?variant=999"])
    assert row["price"] is None and row["error"] == "The store no longer has this variant"
    assert row["not_counted"] is False and uses == []
