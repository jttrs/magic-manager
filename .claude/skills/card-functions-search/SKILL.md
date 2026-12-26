---
name: card-functions-search
description: "Card-function catalog: find cards by what their text does. Lists every card tagged with all (or any) of the named functions, filtered by colour identity / Commander legality / mana value / type, most played first; can also print the Scryfall search for each function. Always invokes `uv run mm functions search <function…>`; offline. Triggers: \"find cards that <sacrifice/landfall/…>\", \"cards with <function>\", \"search by function\", \"cards that trigger when an opponent's creature dies\"."
---

# Card functions — search by function

Deterministic, script-driven. Function ids look like `dies.trigger.opponent`; a group id (`dies.trigger`) covers every function below it. Offline: Scryfall's daily-cached `oracle_cards` bulk file. The catalog covers twenty families (sacrifice, dies, graveyard, land, tokens, +1/+1 counters, removal, card draw, ramp, counterspells, protection, tutors, blink, discard, mill, lifegain, evasion, haste, anthems, burn).

## When to use

- "Find cards that `<do X>`" / "cards with `<function>`" / "search by function".
- "Give me the Scryfall search for `<function>`."

**Don't** use for:
- What one card does → [[card-functions-tag]].
- Cards like one card → [[card-functions-similar]]; a commander's cards → [[card-functions-commander]].

## The canonical recipe

First pick the ids:

```bash
uv run mm functions list                       # every function, its role and how many cards it tags
uv run mm functions search <function…> [filters]
```

## Flags

| Flag | Effect |
|---|---|
| `--any` | Cards with ANY listed function (default: ALL). |
| `--ci WUBRG` | Colour identity within these colours (`c` = colorless). |
| `--commander-legal` | Only Commander-legal cards. |
| `--mv-max N` | Mana value at most N. |
| `--type TEXT` | Type line contains TEXT. |
| `--limit N` | Rows shown (default 50, 0 = all). |
| `--scryfall` | Add each function's Scryfall query + link. |
| `--json` | Print the JSON only (both files are still written). |

## Output

Relay the markdown table and the `Full report: <path>` line (markdown + JSON under `output/card-functions/reports/`). Don't re-rank or re-filter the rows.
