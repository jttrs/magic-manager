# Deals: reading open tabs and store prices — design + known failure modes

Status: design for the internal `deals` feature (plan item B). The rules below come from a real
session that hit every one of these; the deterministic tools MUST handle them, not an agent.

## Pipeline

1. **Tabs → URLs** (local, macOS, internal flag `deals`). Read every open tab of the user's
   browser with `osascript` (same approach as the `scrape-browser-tab-urls` skill). Output
   `{url, title, window, tab}`; **key everything by URL**, never by tab index.
2. **URL → vendor recipe.** A catalog (`magic_manager/vendors/`) matches the host to a recipe.
   Unknown shopping hosts are listed as "no recipe yet"; non-shopping hosts are dropped.
3. **Recipe → listing** `{title, price (face, USD), sold_out, identifiers?, source}` via the
   recipe's read mode (below).
4. **Listing → product.** Sealed products resolve to an MTGJSON `sealedProduct`; singles resolve
   to a printing. Unresolved listings ask the user to confirm a candidate.
5. **Deal** = face price vs market (sealed market / cards inside / single's price), in Market's
   engine.

**In the user's own browser (browser companion).** When the companion is connected, steps 1 and the
`rendered` read run in the user's browser instead of AppleScript: it lists tabs only on the Deals
store sites (an opt-in permission), reads each open-tab store page's title, price/stock tags, Product
JSON-LD and price/stock lines, and the server applies the same recipes (`deals.supplied_tabs`,
`storefetch.page_from_extract`). No macOS, no "Allow JavaScript from Apple Events", no one-window
latch. See `docs/browser-companion.md`. Open-tab recipes can't use `title_pattern` (the page body
isn't sent); a test enforces it. **Watching → Read watched prices** does the same for watched links
(companion `watched` request, below), with `tabs_on_mac=False` so a page it couldn't read is reported,
never read via AppleScript.

## Read modes (per recipe)

| Mode | How | When | CI-checkable |
|---|---|---|---|
| `shopify` | server GET `<product-url>.js` → variant price (cents) + `available` (`.json` has no stock) | Shopify stores (Many Realms, PokeBox, most card shops) | yes — live canary + fixtures |
| `meta` | server GET page → `meta[property="og:price:amount"]` / `product:price:amount`, JSON-LD `Product.offers.price` | stores that serve structured data to plain GETs | yes |
| `rendered` | read the **already-rendered tab** in the user's browser (browser companion, or AppleScript `execute javascript`) | bot-blocked and JS-priced retailers (Best Buy, Target, eBay, Amazon, Walmart, GameStop, Zulu's Games) | fixtures only (needs a real browser session) |

Never fetch a `rendered` vendor server-side: big retailers bot-block automated fetches (timeouts,
closed sockets) and their prices are JS-rendered, absent from raw HTML anyway.

## Failure modes the tools must handle

1. **AppleScript latches onto one Chrome window/instance.** A second Chrome (Playwright/automation,
   launched with `--user-data-dir=…/ms-playwright-mcp/…`) competes for the bundle id; `count windows`
   then under-reports. *Tool behavior:* enumerate per window; compare the window count to the number
   of windows that returned tabs; detect a second `MacOS/Google Chrome` process (non-Helper) via
   `ps` and report "another Chrome (automation) is running — quit it or bring your shopping window
   to the front, then read again". The state is flaky: re-read on demand, never cache tab sets.
   *Reproduced 2026-10-05:* with the Playwright MCP browser open (a Chrome with
   `--user-data-dir=…/ms-playwright-mcp/…`), the read attached to IT — 1 window, a localhost tab —
   and the warning fired; closing it restored all 3 windows / 62 product pages. **When verifying the
   deals UI with Playwright, read the tabs through the API with the Playwright browser closed.**
2. **localhost / dev-server tabs.** Always drop `localhost`, `127.0.0.1`, and the app's own origin
   (and other non-shopping hosts) programmatically.
3. **Server fetches are blocked for big retailers** → `rendered` mode (above).
4. **Chrome "Allow JavaScript from Apple Events" is off by default.** The error text is *"Executing
   JavaScript through AppleScript is turned off."* *Tool behavior:* detect it and show the one-time
   fix: Chrome menu → View → Developer → Allow JavaScript from Apple Events. Only `rendered`
   recipes need it.
5. **Reading the right price.** A body-wide `$NN.NN` regex catches installments (price ÷ 4),
   free-shipping thresholds, banners, shipping. Per recipe:
   - Shopify → `og:price:amount` / `product:price:amount` (or the `.json` variant price).
   - eBay → the **first** `US $NN.NN` (primary price element); ignore installment/shipping lines.
   - Best Buy → JSON-LD price; text fallback = the first line that is exactly `$NN.NN`.
   - Target → the first line that **starts** with `$NN.NN` (`$39.99 was $43.99`; "Pay in 4 … $10.00" doesn't).
   - Always capture **sold out** (`/sold out|out of stock/i`).
6. **Tabs move and close.** Indices shift between reads; tabs close mid-session. Key by URL; a URL
   missing from a fresh read is reported as *closed*, not guessed.
7. **Store title ≠ MTGJSON product name / wrong set guess.** Resolve through the sealed-product
   resolver with a substring, refining on ambiguity ("draft booster" → 3 matches → "Draft Booster
   Pack"). Known traps: *Final Fantasy Starter Kit* is `fin`, not `fic`; *Secrets of Strixhaven* is
   `sos`, not `stx`. Brand-new products may not be in MTGJSON yet → "not in the catalog yet".
8. **Singles aren't sealed products.** Value them as printings (set + collector number, batched
   Scryfall collection lookup) at the **finish shown** (foil vs nonfoil). Report sealed and singles
   separately.
9. **Store metadata mislabels set/collector number.** If the set+CN lookup's card name doesn't match
   the listing title, distrust the store: search the exact card name across its set family and
   disambiguate by price (and image) — same-name variants (base / borderless / stamped / extended
   art) differ wildly (e.g. PFDN 11p stamped $21 vs FDN 11 $2.53). Flag for confirmation, never
   silently pick.
10. **Marketplace sellers, used offers, no offer** (Amazon, Walmart, GameStop — owner, 2026-10-10;
    Best Buy Marketplace added 2026-10-12).
    Count only an offer the store itself sells, new. Recipe keys: `sellers` (the store's own seller
    names), `new_only`, `seller_pattern` / `condition_pattern` (visible text) — JSON-LD
    `offers.seller` / `itemCondition` win when the page has them — and `no_offer_pattern`. A seller-gated
    store whose page shows no seller at all is not counted either (fail closed). A listing
    that fails is **read but not counted**: `storefetch.read` raises `storepage.NotCounted` and the
    Deals row says why ("Sold by a third-party seller (CardsHQ) — Deals only counts Walmart itself.",
    "A used / pre-owned offer (Restored: Like New) — …", "Amazon has no offer on this page right
    now …"). No price is recorded, so a watched link's history never gets a marketplace or carousel
    price. Per store:
    - **Amazon** — no page tags: the **first** `$NN.NN` is the buy box ("Under $10" in the menu has no
      cents; "List Price", card offers, "Other sellers" and carousels come after). Seller =
      `Sold by` / `Shipper / Seller` (next line) or `Ships from and sold by X.`; own = `Amazon.com`.
      "Ships from Amazon · Sold by X" (FBA) is third-party; *Amazon Resale* (used) is too.
      `Currently unavailable.` = no buy box → not counted (the page's prices are other items').
      Title noise `Amazon.com: … : Toys & Games` stripped (`title_strip`).
    - **Walmart** — price from the hero `itemprop="price"` ("Now $109.99"); the visible text starts
      with the **cart total `$0.00`**, and "As low as $20/mo" is financing, so the text fallback is
      anchored on "Current price is". Seller "Sold and shipped by X" (own = `Walmart.com`), condition
      from the "Condition / New" tile. Walmart walls every automated browser ("Robot or human?"),
      even a headed throwaway Chrome — its fixtures are pages the owner saved from their own Chrome.
    - **GameStop** — Product JSON-LD has price, stock, `seller` (GameStop) and `itemCondition`; the
      visible "$NN.NN for Pros" is a member price (never read). Cloudflare walls headless browsers.
    - **Best Buy** (real tabs 2026-10-12) — JSON-LD has price + `seller` (Best Buy) but says
      **`InStock` on every page, sold out or not**, so the buy box decides: the FIRST buy-box state
      before any `Add to cart` / `Pre-order` line — `Sold Out`, `Coming Soon`, `Unavailable Nearby` (Best Buy's
      sold-out state shown by location) and `In Store Only` (can't be ordered) read sold out;
      carousels below carry their own `Add to cart` / `Sold Out` buttons, so a later one never flips
      the main offer. "Shipping not available" + `Add to cart` (pickup only) reads in stock. Seller =
      JSON-LD, else the `Sold by` line's next line (Best Buy Marketplace). A Chrome *Save Page As →
      HTML Only* page has none of the rendered buy box (only JSON-LD), so its fixtures are live reads
      in a headed throwaway browser (headless gets an HTTP/2 error).
    - **Target** (real tabs 2026-10-12) — no page tags. Sold out = `Out of stock` before the first
      `Add to cart` / `Pre-order`; an in-stock page says nothing reliable in the lines the reader keeps → stock
      **unknown** (not "in stock"). `There was a temporary issue` = Target's price module failed (it
      shows this to automated browsers most of the time), when it sits in the buy box → **not counted** (`no_offer_pattern`), never
      a carousel price. A saved *HTML Only* page has no price at all (`isProductDetailServerSideRenderPriceEnabled: false`).
11. **Pack counts in titles.** "Play Booster Box | 30 Packs" tied *Box* with *Pack*;
    `listing_match` drops a pack count from box/display titles before scoring.
12. **Tax.** Deltas are **face price vs pre-tax market** — never pre-discount a no-tax store's price.
    "No sales tax" is a per-vendor attribute used only as a cross-store tiebreaker for the SAME
    item (gross up taxed competitors ≈ × 1.10).

## Matching listings to products (B3 — `listing_match.py`)

Measured on 237 real store titles (2026-10-05/06): 204 matched (86%), 17 ambiguous (nearly all genuinely —
"Commander Deck" with no deck name, a "Prerelease Kit" of several colleges, Japanese products), 10 skipped
(other games, custom/graded/uncut/supplies), 6 unmatched (not in MTGJSON yet / not Magic). Rules learned:
the **longest** set name wins (*Secrets of Strixhaven* ≠ *Strixhaven*); also try set names without their first
word (stores drop *Marvel's*); score only words some family product uses (drops "presale", "expected
release date", "Brand New"); Display=Box, Decks=Deck, Pre-Release=Prerelease; foil/non-foil twins decided by
the title's finish (and `sld.strip_finish_marker` now strips *Non-Foil Edition* / *Nonfoil* before *Foil*);
HTML entities in titles are unescaped (eBay `LEGEND&#039;S`); singles accept the card's flavor name and offer
the set+CN printing to confirm when no card carries the store's name (SLD 609 "Hawkins National Laboratory"
= Havengul Laboratory). Never silently pick: ambiguous → you choose, and your choice is remembered per URL.

## Watching + price history (B4)

A matched sealed product or Secret Lair drop can be **watched**: it becomes an earmark (the same
`earmarked_products`/`earmark_links` rows `mm earmark add` writes), and every read of its link appends a
row to `earmark_prices` (V32). Singles are watched as one exact printing + finish (V31 single earmarks,
validated by `earmarks.resolve_single`). Rules that carry over from above: key by URL
(a watched link is a URL), keep the face price (the history is the store's price, never tax-adjusted),
and a `rendered` store can only be re-read while its tab is open — the watchlist keeps the last price
and says *saved*/*read N days ago* rather than guessing. **With the browser companion connected**, Read
watched prices asks it for the watched `rendered` links (`WatchStoreOut.read_in_browser`, ≤ 50): you
approve the list first, it reads each from your open tab or from a background tab it opens and always
closes, you approve the readings, then the `deals.watchlist` job gets them as `pages` + `in_browser`.
Server-readable stores (shopify/meta) still read server-side; without the companion everything reads as
before (AppleScript for open tabs). A page that loaded but had no price flags its store down via the
normal `scrape.no_price` health signal. Multi-variant Shopify links keep their
`?variant=` so the history follows that variant.

**Price targets (V33).** Each watched product may carry ONE target in `earmark_targets`: a price (USD)
or a percentage under its market price (sealed market; a single's printing price). It is **met** when the
best IN-STOCK price (stock unknown counts; sold out never does) is at or under it. "Newly met" is never
stored — `deals.read_watched` compares the watchlist just before and just after a read, so a target that
was already met doesn't notify again, and one that drops back out and returns does. Local app: the notice
is in-app only (no email/push).

## Approved stores (owner, 2026-10-05)

`config/vendors.toml`: **Shopify** — Many Realms, PokeBox USA, Stomping Grounds TCG, Double Infinity Gaming,
Gamers Guild USA · **page tags** — Forge and Fire Gaming, CoolStuffInc, Star City Games, Miniature Market,
GameNerdz, Noble Knight Games, Dragon's Lair Hobbies, Costco, Card Kingdom · **open tab** — Best Buy,
Target, eBay · added 2026-10-06: Cash Cards Unlimited (Shopify; where the owner's earmarks live —
multi-deck pages, so `?variant=<id|name>` links read that variant) · added 2026-10-10: **Amazon,
Walmart, GameStop** (open tab; own new offers only — failure mode 10) · added 2026-12-22: Zulu's Games
(Shopify, but its server answers automated reads with 429 → open tab; JSON-LD price + stock). Considered, not added: DA Card
World (bot-walled — an open-tab candidate), Face to Face Games (CAD), Troll and Toad (mid-relaunch),
ChannelFireball / Barnes & Noble (no current sealed found).

## Recipe book + CI

- Each recipe ships with saved fixture pages (`tests/fixtures/vendors/<vendor>/…`) and unit tests
  that parse them (every PR).
- `shopify` / `meta` recipes also get a **nightly live canary** (one known URL per vendor) that opens
  an issue when title or price stops parsing. `rendered` recipes can't run in CI; their fixtures
  are real tab reads: `scripts/capture_store_tab.py <vendor>-<case> --url … [--headed]` (a throwaway
  Chrome profile) or `--html <page you saved>` (stores that wall every automated browser), with
  `--redact OLD=NEW` for your town/ZIP. Each `tests/fixtures/vendors/rendered/*.json.gz` holds BOTH
  read paths — the companion reader's extract and the AppleScript tab read — and
  `tests/test_vendor_recipes.py::RENDERED` checks every expectation against each.
- Locally, the **daily scrape canary** (docs/scraper-health.md) reads every store's sample —
  `rendered` ones in a real Chrome (samples in `config/scraper_canaries.toml`) — and flags a store
  that stops reading as *temporarily down* in Deals (a rust `DOWN` mark). Your own reads in Deals
  flag and clear it too.
- Fetching is polite: cached (30 min; only 200/404 are cached), rate-limited to 1 request/s per host, a browser-like
  User-Agent with a `magic-manager` suffix. It does **not** check robots.txt.
