---
name: price-trends
description: "Script-driven price trend report from local card price history — how a card, a set/family, a rarity slice, or your whole collection moved in price over a window (value start → end, median card, up/down counts, breakdown by rarity/set/finish/treatment, biggest risers and fallers). Triggers: \"/price-trends\", \"has <set> dropped\", \"price trend of <card>\", \"how did my collection's value change\", \"mythics in <set> over 6 months\", \"biggest losers in my collection\", \"is <card> going up\"."
---

# price-trends

Deterministic, script-driven. Claude runs `scripts/price_trends.py`, then **relays the stdout markdown verbatim**. No arithmetic, no eyeballing prices or percentages in prose — the script is the single source of truth. Stderr notes are surfaced briefly beneath the output.

## The canonical recipe

```bash
uv run python scripts/price_trends.py <SELECTOR> [--owned] [--since 90d] [--until YYYY-MM-DD] [--by rarity|set|finish|treatment] [--top 10] [--xlsx]
uv run python scripts/price_trends.py --card "<name>" [--since 1y]
```

Exactly one of `SELECTOR` / `--card`. Read-only, local history only (no network).

## Words to flags

| User says | Flags |
|---|---|
| a card ("is Sol Ring going up") | `--card "<name>"` |
| a set | `set:<code>` |
| a whole family | `set:<code>+related` |
| a rarity ("mythics in <set>") | append ` rarity=<r>` to the selector |
| "my", "I own", "my collection" | `--owned` |
| the whole collection | `inventory --owned` |
| "biggest losers/gainers" | whole collection or set, read the fallers/risers tables |
| "by rarity / by set / by finish" | `--by rarity` / `set` / `finish` / `treatment` |
| time words ("6 months", "last week", "since March") | `--since 6m` / `7d` / `2026-03-01` (`m` = 30 days, `y` = 365, `all` = all history) |

Quote the selector when it has spaces.

## History must be loaded

If the script notes **"no history loaded"** (or the window is mostly empty), tell the user to run `uv run mm prices backfill` — a one-time ~0.7 GB download, resumable. **Never run it unprompted.** To bring history up to date later: `uv run mm prices capture`. `uv run mm prices status` shows what is loaded.

If backfill says no owned printings have TCGplayer ids, the fix is `uv run mm set backfill-tcgplayer-ids` — ask first, it streams the ~500 MB Scryfall bulk file once. For programmatic follow-ups use `--json` on the CLI (`mm prices trend|backfill|capture|status --json`) or the script.

## Guardrails

- **History is permanent.** Never delete or thin stored prices or `db/price-archive/` (CLAUDE.md core rule 6). If the last day loaded is more than a few days old, say so and offer `uv run mm prices capture --from-github` (loads the files the daily GitHub job stored, then any still missing).
- Relay stdout verbatim; do not recompute or round differently.
- "Priced N of M" matters: unpriced printings are left out of the totals, not counted as $0.
- Values are TCGplayer market prices (Scryfall prices fill gaps); a change is price movement on a constant basket, not buys or sells.

## Cross-references

- `scripts/price_trends.py`, `src/magic_manager/price_trends.py` (engine + renderer), `src/magic_manager/price_history.py` (the loaded series), `mm prices trend` (same output from the CLI).
- [[set-status]] — a family's ownership/missing status (not price movement).
