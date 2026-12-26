---
name: card-functions-similar
description: "Card-function catalog: cards that do the same things as a given card. Ranks every card whose catalogued functions overlap the card's (weighted Jaccard; a function earned by the card's own text counts 1.0, an inherited group 0.5), with what is shared and what is lacking. Always invokes `uv run mm functions similar \"<card>\"`; offline. Triggers: \"cards like <card>\", \"similar cards to <card>\", \"what else does what <card> does\", \"alternatives to <card>\"."
---

# Card functions — similar cards

Deterministic, script-driven. Offline: Scryfall's daily-cached `oracle_cards` bulk file. The catalog covers twenty families (sacrifice, dies, graveyard, land, tokens, +1/+1 counters, removal, card draw, ramp, counterspells, protection, tutors, blink, discard, mill, lifegain, evasion, haste, anthems, burn); a card outside them has no similar cards.

## When to use

- "Cards like `<card>`" / "similar cards to `<card>`" / "what else does what `<card>` does".

**Don't** use for:
- What one card does → [[card-functions-tag]].
- A commander's build-around cards → [[card-functions-commander]].

## The canonical recipe

```bash
uv run mm functions similar "<card>" [--ci WUBRG] [--commander-legal] [--mv-max N] [--type TEXT] [--limit N]
```

## Flags

| Flag | Effect |
|---|---|
| `--ci WUBRG` | Colour identity within these colours (`c` = colorless). |
| `--commander-legal` | Only Commander-legal cards. |
| `--mv-max N` / `--type TEXT` | Mana value ceiling / type-line substring. |
| `--min-score F` | Drop cards scoring below F (0–1, default 0). |
| `--limit N` | Rows shown (default 25, 0 = all). |
| `--json` | Print the JSON only (both files are still written). |

## Output

Relay the markdown table (Score, Shares, Lacks) and the `Full report: <path>` line. Don't recompute scores.
