# `unk` — `Unknown Event` (MagicCon playtest cards)

> Per-family memory doc. Read this before answering set-specific questions about
> `unk` or working on `unk`-related commands. When new peculiarities emerge in
> chat, update the appropriate section here so the knowledge outlives the
> session. See `CLAUDE.md` § "Per-set knowledge" for the full convention.

**Anchor code:** `unk`
**Family root type:** `funny` (a **special product**, not a booster set: text-only playtest cards handed out at MagicCon "Unknown Event" play areas, wave by wave)
**Family released:** 2023-02-15 (Scryfall set date; first cards 2023-02-17) → ongoing (latest wave 2026-11-13)
**Last audit:** 2026-11-01 via `/characterize-set unk` (non-interactive batch run). **Refreshed:** 2026-12-27 — Scryfall renumbered every card, moved the planes to `ounk` and reused `punk` for Prismatic Pride.

**Read this first:** every one of the 694 prints carries `promo_types: [playtest]`,
has **no illustration** (`illustration_id` NULL, no artist, playtest frame), is
`not_legal` in every format, and is distributed only at in-person events. It is
the same "playtest card" genre as `cmb1`/`cmb2` (Mystery Booster Playtest
Cards), but those are separately-rooted sets, not part of this family.

---

## 1. Family map

Resolved via `mm set list-related unk`. Three codes (Scryfall, 2026-12-27).

| Code | `set_type` | Cards | Released | Notes |
|---|---|---:|---|---|
| `unk` | funny | 558 | 2023-02-15 | parent; event-wave playtest cards, CN = `YYYYMMNN` (see §7) |
| `ounk` | funny | 116 | 2024-02-24 | Black Lotus Unknown Planechase — oversized Plane/Phenomenon playtest cards (`layout: planar`, all common), CN `YYYYMMNN` |
| `punk` | funny | 20 | 2026-11-13 | **Prismatic Pride** — 20 rare playtest legends (Alesha, Chandra, Niko, …), CN `2027-01`–`2027-20` |

⚠️ **`punk` changed meaning.** At the 2026-11-01 audit `punk` was the Planechase set (CN `PLA…`); those cards are now `ounk`. A catalog synced before the change holds planes under `punk`.

Topology is **cleanly rooted** (`punk` and `ounk` both have `parent_set_code: unk`). No separately-rooted
bonus sheet. `cmb1` (2019) / `cmb2` (2021) are unrelated playtest sets with
`parent_set_code: null` — do NOT fold them in.

**`mm` invocations:**

```
mm set master-list unk          # whole family via normal resolve
mm query missing-set unk        # only after a [dupe_foil] entry exists (see §8)
```

**Release waves** (`cards.released_at` per print — each is one event's batch):
2023-02-17 (62), 2023-05-06/07 (62), 2023-07-29/30 (62), 2023-08-05 (1),
2023-09-23 (34), 2024-02-24 (51), 2024-06-29 (29), 2024-08-03 (3),
2024-10-25 (49), 2025-02-21 (45), 2025-06-20 (44), 2025-08-02 (12),
2025-09-26 (18), 2026-05-01 (41), 2026-07-17 (14), 2026-07-30 (1), 2026-11-13 (30).
`ounk`: 2024-02 (10), 2024-06-28 (17), 2024-10-25 (14), 2025-02-21 (11), 2025-06-20 (16),
2025-09-26 (11), 2026-05-01 (15), 2026-07-17 (12), 2026-11-13 (10). `punk`: 2026-11-13 (20).
New waves keep landing — re-sync (`mm set sync unk`) after each MagicCon.

---

## 2. Treatments

There is effectively **one treatment**: plain playtest-frame, nonfoil, no art.
`promo_types` is uniformly `playtest` on `unk` and `punk`, so axis 1 carries no signal.

| Class | Count | CN band | Computed treatment | Preferred-filter disposition |
|---|---:|---|---|---|
| base (playtest, black border) | 651 | `unk` (557), `ounk` (74), `punk` (20) | `regular` | handled by rarity/base sub-selectors |
| gold border (`ounk`) | 42 | the 2024-06, 2024-10 and 2025-02 waves | `regular` | no alt class — gold border is not a treatment keyword; see below |
| white border | 1 | `unk` 20260504 The Whiteboarder (a joke card about white borders) | `regular` | n/a — single card, the border is the joke |
| enchantment frame | 5 | `unk` 20241022, 20241027, 20241048, 20250611, 20250908 ("Fear of …") | `regular` | n/a — `frame_effects: enchantment`, normal card frame flag |
| legendary frame | 2 | `unk` | `regular` | n/a — normal card frame flag. No foil finish anywhere in the family now |
| showcase / borderless / extended-art / etched | 0 | — | — | **none present** |

No showcase, borderless, extended-art, etched or fancy-foil tier exists, so there is
**no kept-by-default alt-treatment tier to review**. PREFERRED PREVIEW (fallback
`collectible-alt`): *no rows*.

**Gold-bordered `ounk` planes.** The 2024-06-28, 2024-10-25 and 2025-02-21 waves are gold-bordered;
every other wave is black. Several names appear in both borders. All are common and compute
`regular`, so they never reach the rare/mythic missing sub-selectors.

**`promo_types` dupe-foil / stamped signals:**

| promo_type | Treatment keyword | Dupe of a sibling? | Notes |
|---|---|---|---|
| `playtest` | none | no | on every print; generic umbrella, not a dupe signal |

**Full-art convention:** `full_art` FALSE everywhere (694/694).

---

## 3. Chase variants

`chase` here is **not art-based** (nothing has art) — it fires on repeated
printings of the same card name across waves:

| Card name | Count | CN range | Rarity | Treatment |
|---|---:|---|---|---|
| The Keeper of Favorite Cards | 5 | `unk` 20240205, 20241005, 20250606, 20250904, 20260501 (one per wave) | rare | regular |
| The Art of Magic | 3 | `ounk` 20240201, 20240601, 20260513 | common | regular |

`unk` pairs: The Asker of More Mana, The Sprinkler of Stardust, Sharp Eraser. Twelve more
`ounk` planes have 2 prints each (Black Lotus Lounge, City Hall, The Bean, The Sphere, …).

---

## 4. Scenes / posters / panoramas

n/a — no art, no borderless prints, so no scene/poster runs exist.

---

## 5. Unobtainable rules

No rule is active. **Owner decision pending:** the whole family is a scarcity tier
— event-attendance-only cards (MagicCon play areas), 694 prints, only 189 priced
on 2026-12-27 ($6,264.20 total; top: Snapsail Rider 20230231 $499.99, Seventh Stage of Magic
Design 20241039 $139.95, Polis the Planeshifter 20230528 $136.62). Rare+mythic alone = 391
prints ($4,863.22 priced across 127). If configured as-is, `missing-set unk` would list
all 391 rare/mythic prints, most unpriced. Options: keep (family is wanted) —
`[dupe_foil] unk = []` only; or exclude everything via a
`promo_types_any_of = ["playtest"]` unobtainable rule (the family is then
effectively tracked-but-never-missing). Status: **kept (default) — pending owner review**.

Concentration check (`scripts/set_status.py unk`) could not run the missing
figure: family not configured (owned none at the 2026-11-01 audit).

---

## 6. PRM destinations

n/a — no promo channels. Cards come only from event play areas. The codes printed on the
cards (`RW90b`, `PLA012`, …) were Scryfall's CNs until it renumbered; look cards up by name now.

---

## 7. Edge cases & gotchas

- **CN scheme** `YYYYMMNN` in `unk` and `ounk`: release month + a number within that wave (matches
  `released_at` on all 674 prints). The old `<rarity><colour><NN>` CNs (`RW90b`, `UL01`, `PLA012`) are
  gone from Scryfall, so nothing about rarity or colour can be read from a CN. `punk` uses `2027-NN`.
- **No art anywhere** — `illustration_id`/artist NULL, so art-tag, art-swap and
  "same art" reasoning don't apply; gallery tiles are text-only scans.
- **Not legal in any format** (all `legalities` = not_legal). 37 `unk` prints carry `security_stamp: oval`; none `arena` (no
  digital-only leak; no tokens).
- Hyper-long name: `ounk` 20241001 "Asmoranomardicadaistinaculdacar's Kitchen".
- `unk` card_count on Scryfall (558) grows with each wave — the family is not closed.

---

## 8. Code refs

- `config/families.toml` `[extra_sets] unk = ["punk"]` — `punk` counts in Collection, checklists and missing lists although its set type isn't in the default "What counts" list.
- `config/families.toml` `[dupe_foil] unk = []` — configured 2026-11-08 (enables `mm query missing-set unk`).
- `config/families.toml` `[[unobtainable.unk.rules]]` — None configured yet (proposals pending owner review).
- `config/families.toml` `[[scenes.unk]]` — n/a (no scenes).

---

## 9. Product types

| Product | Archetype (→ [product-types.md](../product-types.md)) | Family-specific detail |
|---|---|---|
| Unknown Event playtest cards | none (event giveaway) | not sold sealed; obtained at MagicCon Unknown Event play areas, one wave per event |
| Black Lotus Unknown Planechase (`ounk`) | none (event giveaway) | Plane/Phenomenon cards; black-border and gold-border waves |
| Prismatic Pride (`punk`) | not confirmed | MTGJSON lists no sealed product; how it was distributed is unverified |

**Booster types:** none — `sealed_value.py unk --list-boosters` → "no booster data in MTGJSON".
