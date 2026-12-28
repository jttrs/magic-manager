# `slz` — `The Zeta Set` (Secret Lair x MSCHF)

> Per-family memory doc. Read this before answering set-specific questions about
> `slz` or working on `slz`-related commands. When new peculiarities emerge in
> chat, update the appropriate section here so the knowledge outlives the
> session. See `CLAUDE.md` § "Per-set knowledge" for the full convention.

**Anchor code:** `slz`
**Family root type:** `box` (a Secret Lair-subtype booster product, not an expansion)
**Family released:** 2026-09-02
**Last audit:** 2026-11-01 via `/characterize-set slz` (batch run; tier decisions pending owner review). **Refreshed:** 2026-12-27 — 17 bonus prints (364–380), prices and full booster data.

---

## 1. Family map

| Code | `set_type` | Cards | Released | Notes |
|---|---|---:|---|---|
| `slz` | box | 380 | 2026-09-02 | parent — standalone, `parent_set_code: null`, no children |

**What it is.** MTGJSON's only sealed product is *"Secret Lair x MSCHF - The Zeta Set Booster Pack"* (`category: booster_pack`, `subtype: secret_lair`). It is a randomized booster product of **121 reprints × 3 versions = 363 prints** (CN 1–363), plus a **17-card bonus sheet** (CN 364–380, below), every print credited to artist `MSCHF`, all `full_art: true`, black border, `frame: 2015`, nonfoil only, `security_stamp: oval`, `promo_types: null`, `booster: false` on Scryfall. Tournament-legal reprints (commander/legacy/vintage/modern legal, e.g. Dispatch); 6 cards are vintage-restricted (Brainstorm, Dig Through Time, Mental Misstep, Merchant Scroll, Sol Ring, Windfall).

**Version layout (CN bands).** The same 121-card list repeats three times in identical order — CN `N`, `N+121`, `N+242` are the same card (e.g. Dispatch = 2 / 123 / 244; Chrome Mox mythic in each band; Oboro = 361 in v3). All 363 have **distinct `illustration_id`s**, so each version is distinct art, not a dupe.

| Band | CNs | Pack frequency (MTGJSON weights) |
|---|---|---|
| v1 | 1–121 | ~85% (weight 17 / 51 / 34 on the C-U / rare / mythic sheets) |
| v2 | 122–242 | ~10% (weight 2 / 6 / 4) |
| v3 | 243–363 | ~5% (weight 1 / 3 / 2) |

Per band: 52 common, 39 uncommon, 20 rare, 10 mythic. Scryfall rarity is identical across the three versions of a card — **version scarcity is NOT encoded in `rarity` or any promo_type, only in CN band + booster weights.**

**Bonus sheet (CN 364–380, `promo_types: [sldbonus]`).** Wastes 364, Plains 365–367, Island 368–370, Swamp 371–373, Mountain 374–376, Forest 377–379 (all common, full-art) and Shivan Dragon 380 (rare, not full-art). One per pack, from its own MTGJSON `bonus` sheet (weight 30 per land, 1 for the Dragon: 1 in 481 packs); never on the wildcard sheet.

No separately-rooted bonus sheet (checked Scryfall `/sets` 2026-08-15 → 2026-09-30: `slz` is the only set in the window). No `--only` needed; `set:slz+related` = just `slz`.

---

## 2. Treatments

CN 1–363 and the 16 bonus lands compute to treatment **`fa`** (full-art); the bonus Shivan Dragon 380 is the one `regular` print. All nonfoil.

**Frame/finish treatment classes present:**

| Class | Count | CN band | Computed treatment | Preferred-filter disposition |
|---|---:|---|---|---|
| full-art, no frame effect | 300 | all bands | `fa` | KEPT (collectible-alt) — every print surfaces via the treatment sub-selector |
| full-art, `legendary` frame effect | 36 | all bands (12 cards × 3) | `fa` | KEPT — same class, legendary crown only |
| full-art, `enchantment` frame effect | 27 | all bands (9 cards × 3) | `fa` | KEPT — same class, enchantment frame only |
| bonus basics + Wastes (`sldbonus`) | 16 | 364–379 | `fa` | KEPT (default) — pending owner review |
| bonus Shivan Dragon (`sldbonus`) | 1 | 380 | `regular` | rare-regular sub-selector |
| showcase / borderless / extended-art / etched | 0 | — | — | none present |

**v2/v3 scarcity versions (CN 122–363, 242 prints): kept (default) — pending owner review.** These are distinct-art, pack-scarce (~10% / ~5% of slots) versions of the v1 cards; nothing in the metadata separates them other than CN.

**`promo_types` dupe-foil / stamped signals:** `sldbonus` on 364–380 only (a product-source tag, not a dupe signal); null on 1–363. There are no foils, so no dupe-foil candidate exists. Configured `[dupe_foil] slz = []` (2026-11-08).

**Full-art convention:** `full_art = TRUE` on 379 of 380 prints (all but Shivan Dragon 380).

**Missing-set consequence:** every print but Shivan Dragon 380 is `fa` (not `regular`), so the rare/mythic/uncommon-chase sub-selectors find only that card; the `treatment=preferred` sub-selector carries the whole set **including commons and uncommons** — an unconfigured→configured `missing-set slz` lists the whole set.

---

## 3. Chase variants

n/a in the `_modifier_chase` (uncommon-regular) sense — the only `regular` print is a rare (Shivan Dragon 380). Note that the bare `chase` modifier matches **all of CN 1–363** (each name has exactly 3 distinct-art `fa` prints), so `set:slz+related chase` is not a useful filter here. The real "chase" axis is the v2/v3 version scarcity (§1).

---

## 4. Scenes / posters / panoramas

None. No borderless/inverted prints, no `poster` promo_type; versions are per-card alternates, not multi-card panoramas.

---

## 5. Unobtainable rules

No rule is active.

| Candidate | Status | Rationale |
|---|---|---|
| v2 + v3 versions (CNs 122–363, pinned by `collector_numbers`) | kept (default) — pending owner review | Pack-scarcity tiers (~10% / ~5%) of distinct art; no promo_type/frame signal, so a rule would need the 242-CN list. Prices 2026-12-27 (sum of one of each): v1 $902.81, v2 $2,256.07, v3 $4,238.65, so v2 + v3 are 86% of the family's missing $. |

Missing total 2026-12-27: 380 prints, $7,523.81 (none owned); $1,029.09 if v2 + v3 were excluded. Top: Chrome Mox 340 $653.02 / 219 $348.28 / 98 $167.76, Urborg, Tomb of Yawgmoth 242 $207.70.

Filtered globally: none apply (no serialized, no digital/arena-stamped prints — `missing | grep -i arena` → 0).

---

## 6. PRM destinations

n/a — no promo/prerelease channel; the product is the Secret Lair-subtype booster itself.

---

## 7. Edge cases & gotchas

- **Prices filled in since the first audit.** All 380 prints are priced on 2026-12-27; a local catalog synced before that shows ~$0 until `mm set sync slz`.
- **Not a `sld` drop.** Although MTGJSON tags the pack `subtype: secret_lair`, Scryfall files it as its own `box` set `slz`, not under `sld`; the Secret Lair tools (`sld.recent_drops`, `secret-lair-value`) key on `sld` and won't see it.
- **Rarity ≠ scarcity.** A v3 common (weight 1) is far rarer than a v1 rare in pack terms; rarity filters (`rarity=rare`) don't express version scarcity — use CN bands.
- **Name collisions:** each CN 1–363 name appears exactly 3 times (CN N, N+121, N+242), all same rarity; the five bonus basics have 3 arts each; no cross-set siblings in-family.
- Artist field is the brand `MSCHF` on every print (no per-card artist credit).

---

## 8. Code refs

None configured yet (proposals pending owner review).

- `config/families.toml` `[dupe_foil] slz = []` — configured 2026-11-08 (enables `mm query missing-set slz`).
- `config/families.toml` `[[unobtainable.slz.rules]]` — none (v2/v3 scarcity rule pending owner review).
- Scenes — none.

---

## 9. Product types

| Product | Archetype (→ [product-types.md](../product-types.md)) | Family-specific detail |
|---|---|---|
| Secret Lair x MSCHF - The Zeta Set Booster Pack | Secret Lair (booster-pack subtype) | `contents.pack = [{code: default, set: slz}]`; no decklist; randomized, so value via booster EV, not deck value |

**Booster types (for `sealed-value` EV).**

| Booster type | Notes (what MTGJSON can't say) |
|---|---|
| `default` | 8 cards: 3 common + 2 uncommon + 1 rare/mythic + 1 wildcard (any of CN 1–363) + 1 bonus (CN 364–380). Version weights 17:2:1 (v1:v2:v3) per rarity sheet; rare/mythic sheet weights 51/6/3 rare, 34/4/2 mythic. `sealed_value.py slz --list-boosters` → EV $57.74 at 100% coverage (2026-12-27). |
