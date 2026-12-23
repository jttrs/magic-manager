"""Unified 4-column valuation across the sealed-value tools.

Cross-engine glue that produces ONE :class:`sealed.ProductValuation` per product,
whether it's a sealed product (booster box / commander display / intro pack / …)
or a Secret Lair drop. The single/batch/recent-N renderers all consume this so
the four columns mean the same thing everywhere:

  1. listing        — the store's asking price (provenance; passed in)
  2. sealed_market  — the product's own wider-secondary-market price (providers)
  3. exact_singles  — Σ market of the product's EXACT card printings
  4. floor_singles  — Σ cheapest printing of each card anywhere (by oracle_id)

Kept in a dedicated module (not in the engine modules) so ``sealed`` / ``construct``
/ ``sld`` stay single-purpose and there's no import cycle — this module imports
all three; none of them import it.

Two capabilities this module adds on top of the engines:
- **Sealed-product FLOOR (col4):** the sealed/construct path has no cheapest-
  anywhere floor. We reuse the generic ``sld.card_floors`` over the product's
  exact-printing cards' oracle_ids (fetched from the local ``cards`` table, whose
  ``oracle_id`` column is indexed — not by bloating ``construct.CardNeed``).
- **SLD SEALED-MARKET (col2):** Secret Lair drops resolve to real MTGJSON
  ``sealedProduct`` entries (base + foil editions, with tcgplayerProductId/uuid),
  so they CAN be priced through the same market-provider seam — ``sld_sealed_market``.
"""

from __future__ import annotations

from . import construct, db, mtgjson, sealed, sets, sld, util


# ---------- shared floor helpers (sealed-product col4) ----------

def _oracle_ids_for(scryfall_ids: list[str]) -> dict[str, str]:
    """Map ``scryfall_id -> oracle_id`` from the local cards table (indexed).

    The floor lookup keys on oracle_id (all printings of a card), but
    ``construct.CardNeed`` only carries scryfall_id. Rather than bloat CardNeed,
    resolve oracle_ids here in one query over the needs' scryfall_ids."""
    ids = [s for s in dict.fromkeys(scryfall_ids) if s]
    if not ids:
        return {}
    with db.connect() as conn:
        placeholders = ",".join("?" for _ in ids)
        return {
            r["scryfall_id"]: r["oracle_id"]
            for r in conn.execute(
                f"SELECT scryfall_id, oracle_id FROM cards "
                f"WHERE scryfall_id IN ({placeholders})",
                ids,
            ).fetchall()
            if r["oracle_id"]
        }


def _floor_sum(needs, *, floors_cache: dict) -> tuple[float | None, int, int]:
    """Σ cheapest-anywhere floor over a list of ``construct.CardNeed``.

    For each need, use the finish-appropriate floor (``min_usd`` / ``min_usd_foil``)
    from the cheapest printing of that card anywhere, ×qty — capped at the need's
    own (exact) price, since that printing is itself one of the card's printings. Floors are fetched in
    ONE batched pass (``sld.card_floors_many`` — chunked OR-search, not one call
    per card) and memoized in ``floors_cache`` across the run. Returns
    ``(total_or_None, n_priced, n_unpriced)``; total is None when nothing priced."""
    oid_by_sid = _oracle_ids_for([n.scryfall_id for n in needs])
    # Batch-fetch any oracle_ids not already cached (one query per ~60 ids). A
    # transient/persistent Scryfall failure here degrades the FLOOR column to
    # unpriced for this product — it must never abort the whole batch run.
    missing = [o for o in dict.fromkeys(oid_by_sid.values()) if o not in floors_cache]
    if missing:
        from . import scryfall
        try:
            floors_cache.update(sld.card_floors_many(missing))
        except scryfall.ScryfallError:
            floors_cache.update({o: (None, None) for o in missing})
    total = 0.0
    n_priced = n_unpriced = 0
    for n in needs:
        oid = oid_by_sid.get(n.scryfall_id)
        if oid is None:
            n_unpriced += n.qty
            continue
        nf_floor, foil_floor = floors_cache.get(oid, (None, None))
        floor = foil_floor if n.finish == "foil" else nf_floor
        # The product's own printing is one of the card's printings, so the floor
        # can never exceed it. The live floor search and the local exact price are
        # read at different times; without this clamp a single-printing card whose
        # price rose since the last sync showed a floor ABOVE its exact price.
        if n.unit_usd is not None and (floor is None or floor > n.unit_usd):
            floor = n.unit_usd
        if floor is None:
            n_unpriced += n.qty
            continue
        total += floor * n.qty
        n_priced += n.qty
    return (round(total, 2) if n_priced else None), n_priced, n_unpriced


# ---------- sealed-product producer ----------

def priced_tree(set_code: str, product: dict, *, market: str = "chain",
                refresh_stale: bool = False) -> tuple[sealed.ProductNode, sealed.MarketProvider]:
    """Build ``product``'s value tree with local prices ensured: a null-provider
    scout discovers the referenced sets, ``ensure_priced`` fills them, then the
    tree is rebuilt with the real market provider (mirrors scripts/sealed_value.py)."""
    provider = sealed.make_market_provider(market)
    scout = sealed.build_product_tree(set_code, product)
    try:
        sets.ensure_priced(sealed.referenced_set_codes(scout),
                           refresh_stale=refresh_stale, log=None)
    except Exception:  # noqa: BLE001 — pricing degrades, never fatal
        pass
    return sealed.build_product_tree(set_code, product, market_provider=provider), provider


def value_sealed_product(
    set_code: str, product_substr: str | None, *,
    listing: float | None = None, market: str = "chain",
    refresh_stale: bool = False, floors: bool = True,
    floors_cache: dict | None = None,
) -> sealed.ProductValuation:
    """The 4-column valuation of one sealed product.

    col2 = the product's own market price (``sealed.aggregate(...).market_whole``
    via the chosen provider); col3 = Σ exact-printing singles at local market
    (``construct.expand_sealed`` → ``net_against_loose``); col4 = Σ cheapest-
    anywhere floor (reusing ``sld.card_floors``). A pure random-booster product
    (no fixed singles) sets ``booster_only=True`` and reports the tree's EV as
    both col3/col4 (labeled), since there are no printings to sum.

    Raises ``LookupError`` if the product can't be identified."""
    if floors_cache is None:
        floors_cache = {}
    product = sealed.identify_product(set_code, product_substr)  # LookupError → caller

    tree, provider = priced_tree(set_code, product, market=market, refresh_stale=refresh_stale)
    totals = sealed.aggregate(tree)
    source = getattr(provider, "last_source", None) or getattr(provider, "name", None)

    # col3/col4: expand to exact-printing needs (local prices), sum + floor them.
    exp = construct.expand_sealed(set_code, product_substr, market="null",
                                  refresh_stale=False)
    rows = construct.net_against_loose(exp.needs)
    priced = [r for r in rows if r.unit_usd is not None]

    diagnostics = list(totals.diagnostics)
    booster_only = not exp.needs and bool(exp.packs_skipped)
    if booster_only:
        # No fixed singles to sum — the value is the random-booster EV (from the
        # tree's intrinsic). Report it as both col3/col4 with a labeling note.
        ev_val = totals.intrinsic
        return sealed.ProductValuation(
            label=tree.name, kind="sealed", listing=listing,
            sealed_market=totals.market_whole, sealed_market_source=source,
            exact_singles=ev_val, floor_singles=ev_val,
            coverage=totals.coverage, booster_only=True,
            diagnostics=diagnostics, intrinsic=totals.intrinsic, booster_ev=ev_val,
            note="random-booster product — cols 3/4 are the booster EV, not a fixed-singles sum",
        )

    exact = round(sum(r.unit_usd * r.need_qty for r in priced), 2) if priced else None
    total_cards = sum(r.need_qty for r in rows)
    unpriced_cards = total_cards - sum(r.need_qty for r in priced)
    if unpriced_cards:
        # e.g. a Collector's Edition deck: foil versions Scryfall has no foil
        # price for. Unknown is not $0 — say so instead of silently undercounting.
        diagnostics.append(
            f"{unpriced_cards} of {total_cards} cards have no price at their exact "
            f"printing — col 3 (and the contents value) count only the rest")
    floor_total = None
    if floors:
        floor_total, _fp, _fu = _floor_sum(exp.needs, floors_cache=floors_cache)

    # A MIXED container (fixed singles AND random boosters — e.g. a Bundle: N play
    # boosters + a collector booster + fixed lands/cards) must ADD the boosters'
    # EV back into cols 3/4, which the construct-from-singles expansion omits (a
    # random pack can't be built). Without this the fixed-singles sum alone makes
    # a bundle/scene-box/draft-night look card-poor even though most of its value
    # is the packs. The EV is the same figure the tree's intrinsic already carries.
    pack_ev = sealed.pack_ev_total(tree) if exp.packs_skipped else None
    if pack_ev is not None:
        exact = round((exact or 0.0) + pack_ev, 2)
        if floor_total is not None:
            floor_total = round(floor_total + pack_ev, 2)
        else:
            floor_total = pack_ev
        diagnostics.append(
            f"includes +{util.fmt_usd(pack_ev)} random-booster EV (cols 3/4) from "
            f"{len(exp.packs_skipped)} pack(s): {', '.join(exp.packs_skipped)}")
    return sealed.ProductValuation(
        label=tree.name, kind="sealed", listing=listing,
        sealed_market=totals.market_whole, sealed_market_source=source,
        exact_singles=exact, floor_singles=floor_total,
        coverage=totals.coverage, diagnostics=diagnostics, intrinsic=totals.intrinsic,
        unpriced_cards=unpriced_cards, total_cards=total_cards,
        booster_ev=pack_ev, card_needs=exp.needs,
    )


# ---------- SLD col2: drop → sealedProduct market price ----------

def sld_sealed_product(drop_name: str, edition: str = "auto", *, strict: bool = False) -> dict | None:
    """The MTGJSON ``sealedProduct`` that sells a Secret Lair drop (base or foil edition).

    Secret Lair drops DO have MTGJSON ``sealedProduct`` entries (base + foil
    editions, carrying tcgplayerProductId/uuid, and the drop's BONUS card as
    ``contents.card`` or a bonus ``pack``). Matching is robust to the naming
    differences between the DeckList drop name and the sealedProduct name — the
    shared ``sld.normalize_name`` (``&``→``and``, punctuation-insensitive) plus
    ``sld.strip_finish_marker`` (drops the ``Secret Lair x`` scaffold + a trailing
    Rainbow/Traditional/plain Foil / Non-Foil marker). Matching is TIERED —
    exact-core > suffix > loose containment — and only the STRONGEST non-empty tier
    is considered, so a short drop name never bleeds into a longer sibling (the
    drop "City Styles" must not match the sealedProduct "City Styles 2 Dressed to
    Kill"; "Marvel's Storm" still matches "Secret Lair x Marvels Storm" via the
    weaker tiers when no exact core exists); several matches in that tier are
    settled by release date (:func:`_released_with_drop`). Prefers the requested ``edition``
    ("foil" / else nonfoil); with ``strict`` returns None when that edition has no
    product, else falls back to the base (then any) match. None when nothing
    matches (older drops predate the entries)."""
    try:
        products = mtgjson.sealed_products("sld")
    except Exception:  # noqa: BLE001
        return None
    want = sld.strip_finish_marker(sld.normalize_name(drop_name))

    def _core(p: dict) -> str:
        return sld.strip_finish_marker(sld.normalize_name(p.get("name") or ""))

    def _is_foil(p: dict) -> bool:
        return sld.edition_from_name(p.get("name") or "") == "foil"

    cored = [(p, c) for p in products if (c := _core(p))]
    exact = [p for p, c in cored if c == want]
    suffix = [p for p, c in cored if c != want and c.endswith(want)]
    contains = [p for p, c in cored if want != c and not c.endswith(want) and want in c]
    matches = exact or suffix or contains
    if not matches:
        return None
    want_foil = edition == "foil"
    hits = [p for p in matches if _is_foil(p) == want_foil]
    if not hits and strict:
        return None
    return _released_with_drop(hits or [p for p in matches if not _is_foil(p)] or matches, drop_name)


def _released_with_drop(products: list[dict], drop_name: str) -> dict:
    """Of several equally good name matches, the one released the same day as the
    drop, else the first: "Marvel's Deadpool" (2025) is contained in both "… x
    Marvel's Deadpool April Pools Day" and the 2026 "Marvel's Deadpool I Fixed It"."""
    if len({p.get("releaseDate") for p in products}) > 1:
        try:
            released = sld.identify_drop(drop_name).get("release_date")
        except LookupError:
            released = None
        if released:
            return next((p for p in products if p.get("releaseDate") == released), products[0])
    return products[0]


def sld_sealed_market(drop_name: str, edition: str = "auto",
                      *, market: str = "chain") -> tuple[float | None, str | None]:
    """Price a Secret Lair drop's SEALED product (:func:`sld_sealed_product`) on
    the wider market via ``sealed._market_meta`` + the provider chain. Returns
    ``(price_or_None, source_or_None)`` — None when no sealedProduct matches or
    nothing prices it."""
    picked = sld_sealed_product(drop_name, edition)
    if picked is None:
        return None, None
    try:
        set_data = mtgjson.set_file("sld")
    except Exception:  # noqa: BLE001
        return None, None
    provider = sealed.make_market_provider(market)
    meta = sealed._market_meta(picked, set_data)
    price = provider.price(meta)
    source = getattr(provider, "last_source", None) or getattr(provider, "name", None)
    return price, (source if price is not None else None)


# ---------- SLD producer ----------

def value_sld_drop(
    drop_or_substr, *, listing: float | None = None, market: str = "chain",
    edition: str = "auto", floors: bool = True,
    _card_by_id: dict | None = None, _floors_cache: dict | None = None,
) -> sealed.ProductValuation:
    """The 4-column valuation of one Secret Lair drop.

    ``drop_or_substr`` is either a resolved drop dict (from ``sld.recent_drops``)
    or a name substring (resolved via ``sld.identify_drop``). ``edition`` ("foil"
    / else) selects which finish cols 3/4 (and the col2 sealed product) reflect —
    a foil-edition tab uses the drop's foil own-printing/floor totals and prices
    the foil sealed product. Raises ``LookupError`` if the drop can't be resolved."""
    drop = drop_or_substr if isinstance(drop_or_substr, dict) \
        else sld.identify_drop(drop_or_substr)
    v = sld.value_drop(drop, floors=floors, _card_by_id=_card_by_id,
                       _floors_cache=_floors_cache)
    foil = edition == "foil"
    diagnostics = []
    # Finish handling with fallback: Secret Lair cards come in both finishes but
    # Scryfall often prices them under a single `usd` (usd_foil null), so a foil
    # edition's foil_total can be $0 while nonfoil_total is the real value. Use
    # the requested finish when it has a value, else fall back to the other —
    # never blank a perfectly-good priced sum.
    exact, used_finish = _pick_with_fallback(
        v.foil_total, v.nonfoil_total, "foil" if foil else "nonfoil")
    floor, _ = _pick_with_fallback(
        v.foil_floor_total, v.nf_floor_total, "foil" if foil else "nonfoil")
    if foil and used_finish == "nonfoil":
        diagnostics.append("foil edition, but Scryfall prices these cards under "
                           "nonfoil (usd_foil null) — singles/floor use nonfoil")

    sealed_mkt, source = sld_sealed_market(v.name, edition, market=market)
    if sealed_mkt is None:
        diagnostics.append("no matching Secret Lair sealedProduct priced on the "
                           "market (older drop, or not stocked) — sealed-market blank")
    # `finish` reflects the EDITION the user is valuing (foil vs nonfoil product) —
    # the honest label for the report. When the singles price had to fall back to
    # the other finish (usd_foil null), that's noted in `diagnostics`, not hidden
    # by relabeling the edition.
    return sealed.ProductValuation(
        label=v.name, kind="sld", listing=listing,
        sealed_market=sealed_mkt, sealed_market_source=source,
        exact_singles=round(exact, 2) if exact else None,
        floor_singles=round(floor, 2) if floor else None,
        finish="foil" if foil else "nonfoil",
        diagnostics=diagnostics,
        note="live Scryfall singles; sealed-market via tcgcsv/manapool by product id",
    )


# ---------- sanity guard: container-size mismatch ----------

# When singles exceed the listing by more than this factor AND no sealed-market
# comp was found, the resolved product is probably a larger CONTAINER (e.g. a
# 6-deck Display case) than the single unit the listing is priced for.
_CONTAINER_MISMATCH_FACTOR = 3.0


def container_mismatch_warning(pv: "sealed.ProductValuation") -> str | None:
    """Flag a likely container-size resolution error, else ``None``.

    The tell (learned from a Duel Decks listing resolving to the 6-count Display
    case instead of one deck): the product's exact singles dwarf the listing
    (> ``_CONTAINER_MISMATCH_FACTOR`` ×) AND there is NO sealed-market comp. Both
    conditions matter — singles far above the listing is otherwise just a great
    deal, but a real single-unit product that cheap would still HAVE a market
    price; the missing comp is what fingers a wrong-size container. A booster-only
    product's cols 3/4 are EV, not a fixed-singles sum, so it's exempt. Returns a
    human-readable warning string a renderer can surface, or ``None``."""
    if pv.booster_only:
        return None
    listing, singles = pv.listing, pv.exact_singles
    if listing is None or listing <= 0 or singles is None:
        return None
    if pv.sealed_market is not None:
        return None
    if singles > _CONTAINER_MISMATCH_FACTOR * listing:
        return (f"sanity: exact singles ({util.fmt_usd(singles)}) are "
                f"{singles / listing:.1f}× the listing ({util.fmt_usd(listing)}) with no "
                f"sealed-market comp — likely resolved to a larger container "
                f"(e.g. a multi-deck display) than the listed unit; re-check the "
                f"product name/size")
    return None


def _pick_with_fallback(foil_val: float, nonfoil_val: float,
                        prefer: str) -> tuple[float, str]:
    """Pick the ``prefer`` finish's value if it's truthy, else fall back to the
    other finish. Returns ``(value, finish_actually_used)`` — so a foil edition
    whose cards are only priced nonfoil reports the nonfoil sum, not $0."""
    if prefer == "foil":
        return (foil_val, "foil") if foil_val else (nonfoil_val, "nonfoil")
    return (nonfoil_val, "nonfoil") if nonfoil_val else (foil_val, "foil")
