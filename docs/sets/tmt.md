# `tmt` — Teenage Mutant Ninja Turtles

> Per-family memory doc. Read this before answering set-specific questions about
> `tmt` or working on `tmt`-related commands. When new peculiarities emerge in
> chat, update the appropriate section here so the knowledge outlives the
> session. See `CLAUDE.md` § "Per-set knowledge" for the full convention.

**Anchor code:** `tmt`
**Family root type:** `expansion`
**Family released:** 2026-03-06
**Last audit:** 2026-07-08 via `survey_treatment_signature.py` + Scryfall direct queries

---

## 1. Family map

| Code | `set_type` | Cards | Released | Notes |
|---|---|---:|---|---|
| `tmt` | expansion | 320 | 2026-03-06 | parent |
| `pza` | masterpiece | 20 | 2026-03-06 | **TMNT Source Material** — UB reskin sheet (~fca/mar equivalent), with `sourcematerial` promo_type. Small: only 20 cards vs FIN's 66 and SPM's 100. |
| `tmc` | eternal | 132 | 2026-03-06 | **Actually a Commander deck** — Scryfall classified it as `set_type: eternal` but functionally it's a preconstructed commander product ("Heroes in a Half Shell"). See §7 gotcha. |
| `atmt` | memorabilia | 54 | 2026-03-06 | Art Series |
| `ftmc` | memorabilia | 5 | 2026-03-06 | Front cards (beginner/eternal box) |
| `ttmt` | token | 10 | 2026-03-06 |  |
| `ttmc` | token | 31 | 2026-03-06 | Eternal (commander) tokens |

**Missing from list-related:** none currently observed — `mm set list-related tmt` returns the full set above. No SPM-style separately-rooted bonus sheet gotcha for TMT.

**`mm` invocations:** default `set:tmt+related` resolution works correctly.

---

## 2. Treatments

`selectors.FAMILY_DUPE_FOIL_PROMO_TYPES["tmt"]` — **configured** as `frozenset({"fracturefoil", "surgefoil"})` (`config/families.toml` `[dupe_foil] tmt`). See §8.

> **Note (2026-10-02):** `surgefoil` does double duty in this family. As a **dupe-foil** marker it collapses the same-art fancy-foil basic-land twins (e.g. TMT 309 Forest ↔ TMT 195, shared illustration_id). But the `tmc` CN 83-97 **borderless surgefoil showcase sheet** (15 prints) is DISTINCT art, NOT a dupe — it is excluded as a `tier="chase"` unobtainable rule (`surgefoil` + `border_color="borderless"`), surfaceable via `mm query missing-set tmt --chase include|only`. The two uses don't collide: the dupe-foil basics are black-bordered, the chase sheet is borderless. See §5.

TMT ships two dupe-foil signals per audit:

| promo_type | Treatment keyword | Dupe of a sibling? | Notes |
|---|---|---|---|
| `surgefoil` (black-border) | `ff` | **yes** → DUPE_FOIL | Example: TMT 309 Forest (BEMOCS artist, `surgefoil+universesbeyond`) has TMT 195 Forest (same BEMOCS artist, no surgefoil) — same art, fancy-foil sheet. |
| `surgefoil` (borderless, tmc 83-97) | `b\|ff` | **no — DISTINCT art** → UNOBTAINABLE (tier=chase) | The 15-print `tmc` CN 83-97 borderless showcase sheet (Leonardo the Balance 83, …, Big Mother Mouser 97), foil-only, $37-$310 each. Distinct illustration_ids from their base siblings — a premium showcase chase, NOT a dupe. Excluded by default via a `surgefoil`+`borderless` `tier="chase"` rule; surfaceable with `--chase include/only`. See §5. |
| `fracturefoil` | `ff` | **yes** → add to DUPE_FOIL | Example: TMT 291 Leonardo (A4Mitsuori, `fracturefoil+japanshowcase+universesbeyond`) has TMT 281 Leonardo (A4Mitsuori, `japanshowcase+universesbeyond`) — same art, fancy-foil sheet. |
| `japanshowcase` | (base treatment, unique art) | **no — unique art** | TMT 281 Leonardo (A4Mitsuori) is a DIFFERENT art than TMT 15 (Chris Seaman, base) and TMT 211 (Jim Cheung, boosterfun). Japan-showcase-frame chases carry unique art. In scope for missing-set always; in Collection and on checklists only while the `japan_showcase` print kind is on show, which the owner chose 2026-12-31 (see §7). |
| `sourcematerial` | `sm` | n/a (part of pza masterpiece sheet) | 20 prints on the `pza` "TMNT Source Material" reskin sheet. |
| `headliner` | (attached to premium) | **excluded** → UNOBTAINABLE (tier=chase) | 4 prints — the borderless Turtle headliners TMT 301-304 (Leonardo/Donatello/Raphael/Michelangelo), foil-only, ~$2,175-$2,957 each. Ultra-rare chase; excluded from missing-set by default via `FAMILY_UNOBTAINABLE_RULES["tmt"]` (see §5), surfaceable via `--chase include/only`. `headliner` matches exactly these 4 in the family. |

**Full-art convention:** the 61 borderless `tmt` prints (CN 196-304) have `full_art: false`; `full_art: true` marks 30 black-bordered prints (CN 191-314) and the 10 white-bordered fracture foils (291-300). Checked in the local DB 2026-12-31.

**Auto-dropped classes (noted for `audit_treatment_coverage.py` coverage):** `extendedart` prints (treatment `ext`) and `etched`-finish prints (treatment `b|ff`) exist in this family but are **auto-dropped by the preferred filter** — `ext` is excluded as its own class and `etched` collapses in the ff-dupe step — so they never reach `missing-set` and need no per-family rule.

---

## 3. Chase variants

Detected by `selectors._modifier_chase`. TMT ships each main character in **4 prints per name** (base + boosterfun + japanshowcase + japanshowcase-fracturefoil). After DUPE_FOIL filtering (fracturefoil→dupe), each name resolves to **3 distinct-art prints** — exactly at the default threshold.

| Card name | Distinct-art count | Prints (pre-dupe-filter) | Rarity |
|---|---:|---:|---|
| Leonardo, Cutting Edge | 3 | 4 | ? (TMT 15/211/281/291) |
| Michelangelo, Weirdness to 11 | 3 | 4 | ? |
| Donatello, Gadget Master | 3 | 4 | ? |
| Krang, Utrom Warlord | 3 | 4 | ? |
| Dark Leo & Shredder | 3 | 4 | ? |
| Casey Jones, Vigilante | 3 | 4 | ? |
| April O'Neil, Hacktivist | 3 | 4 | ? |

These are rare/mythic, not uncommon — the `mm query missing-set tmt` `uncommon-chase` sub-selector doesn't apply. However the base `rare-regular` and `mythic-regular` sub-selectors DO surface all missing distinct-art prints per name, so completion tracking works via the standard pipeline.

Also chase-worthy (3+ same-name prints):
- Mikey & Leo, Chaos & Order (3)
- Michelangelo, Improviser (3)
- Leonardo, Sewer Samurai (3)
- Krang & Shredder (3)
- Donatello, Mutant Mechanic (3)
- Don & Raph, Hard Science (3)
- Bebop & Rocksteady (3)
- Basic lands (Plains, Island, Mountain, Forest — 5 each; not shopping targets)

---

## 4. Scenes / posters / panoramas

**Not yet audited.** The family is synced (2026-12-31), so the LTR scene-detection recipe (`docs/sets/ltr.md` §4a) can be run.

Candidate: the 4-turtle character multi-print pattern (§3) could resemble a themed set rather than a spatial scene, similar to TLA's neonink 4-card themed chase.

Update this section when a scene audit runs.

---

## 5. Unobtainable rules

`selectors.FAMILY_UNOBTAINABLE_RULES["tmt"]` (both `tier="chase"` — excluded by default, surfaceable via `mm query missing-set tmt --chase include|only`):
- `{"promo_types_any_of": frozenset({"headliner"}), "tier": "chase"}` (added 2026-09-13; tiered 2026-10-02) — the 4 borderless Turtle headliners TMT 301-304 (Leonardo/Donatello/Raphael/Michelangelo), foil-only, ~$2,175-$2,957 each, ~$10,232 total = ~92% of tmt's distinct-missing $. Distinct borderless art (dupe-foil filter keeps them; this rule removes them). Direct analog of TLA Avatar Aang / EOE Sothera / ECL / SOS headliner chase. `headliner` matches exactly these 4 prints in the family and nothing else (verified DB); each Turtle keeps its base + showcase prints (e.g. Leonardo TMT 17/215) in scope.
- `{"promo_types_any_of": frozenset({"surgefoil"}), "border_color": "borderless", "tier": "chase"}` (added 2026-10-02) — the `tmc` CN 83-97 borderless surgefoil showcase sheet, 15 prints (Leonardo the Balance 83 … Big Mother Mouser 97), all surgefoil+borderless+inverted, foil-only, $37-$310 each (~$1,870 total). Distinct illustration_ids from their base siblings — a premium showcase chase. The `surgefoil`+`borderless` signature matches exactly these 15 (the black-bordered surgefoil basic-land dupes are untouched — they drop via the dupe-foil step). **Why the rule was needed:** before it, the art-blind dupe-foil filter (`_filter_treatment_preferred` Step 3) wrongly dropped 6 of the 15 (CN 83/85/89/91/92/96, whose base sibling is also borderless → identical treatment codes) and kept the other 9 — an inconsistent split the user flagged. This rule makes the full sheet a coherent chase tier; `--chase only` surfaces all 15 (sourced via the art-aware `missing._chase_printings`, which bypasses Step 3). Analog of MSH surgefoil / OTJ textured. A deferred follow-up (art-aware dupe-foil via `illustration_id`) would fix the Step-3 false positive at its root.

Not configured: no LTR-style scroll-frame equivalent surfaced yet; `japanshowcase` prints are in scope by the owner's choice (see §7).

Globally filtered:
- `serialized` promo_type.
- `rebalanced` / `alchemy` promo_types.

---

## 6. PRM destinations

**TMT audit incomplete.** No promo set (`ptmt`?) observed via `mm set list-related tmt`. The family may not have a dedicated prerelease-promo set code, or the release-window audit hasn't surfaced one yet. Query `.claude/skills/scryfall-search/scryfall.sh raw '/sets' ''` filtered to 2026-03 release date if the user presents a TMT PRM card.

Fill this section on next audit.

---

## 7. Edge cases & gotchas

- **`tmc` set_type=eternal but content=Commander** — the canonical UB `set_type` gotcha (per `docs/scryfall-set-families-and-bonus-sheets.md` §3). "Heroes in a Half Shell" is a preconstructed Commander deck; Scryfall classified it as `set_type: eternal` for reasons unclear to us. Don't hard-code assumptions like "commander decks are `set_type: commander`" — walk the family graph. (As of the 2026-08 protocol change, `eternal` is in `DEFAULT_INVENTORY_SET_TYPES`, so `tmc` is now pulled into the default master-list family automatically — no `--include` needed.)
- **`pza` has only 20 cards** — much smaller than FIN's `fca` (66) and SPM's `mar` (100). Suggests TMT's masterpiece sheet is a lightweight reskin — fewer distinct arts to catalog.
- **`japanshowcase` prints (TMT 281-300, foil-only) are in scope everywhere** — the shipped default hides this print kind from Collection and checklists, while missing lists keep it (`family_prints.MISSING_KEEPS_KINDS`). On 2026-12-31 the owner turned it on with `uv run mm prefs kind japan_showcase show` (Settings → What counts), so Collection and new checklists include all 20. It is a per-user setting: another copy of the app (hosted) needs its own switch. Missing lists still name only 281-290; 291-300 are the same art in `fracturefoil`, dropped as dupes.
- **Local DB synced** — as of 2026-12-31: `tmt` 320, `tmc` 132, `pza` 20, `ttmc` 31, `ttmt` 10. `atmt` and `ftmc` are not synced.

---

## 8. Code refs

- `config/families.toml` `[dupe_foil] tmt = ["fracturefoil", "surgefoil"]` → `selectors.FAMILY_DUPE_FOIL_PROMO_TYPES["tmt"]` — **configured** (both are same-art dupes of black-bordered siblings per audit). NOTE: `surgefoil` is also the signal for the borderless `tmc` 83-97 showcase chase, which is handled by a separate `tier="chase"` unobtainable rule (see §5), not dupe-foil.
- `config/families.toml` `[[unobtainable.tmt.rules]]` → `selectors.FAMILY_UNOBTAINABLE_RULES["tmt"]` — two `tier="chase"` rules: `{"promo_types_any_of": {"headliner"}, "tier": "chase"}` (the 4 Turtle headliners TMT 301-304) and `{"promo_types_any_of": {"surgefoil"}, "border_color": "borderless", "tier": "chase"}` (the 15 tmc 83-97 showcases); see §5. If the user later wants japanshowcase excluded too, add `{"promo_types_any_of": {"japanshowcase"}}` (default tier=hard, or `tier="chase"` to keep it surfaceable).
- Related docs: [`../scryfall-set-families-and-bonus-sheets.md`](../scryfall-set-families-and-bonus-sheets.md) §3 (the tmc set_type-eternal gotcha).
