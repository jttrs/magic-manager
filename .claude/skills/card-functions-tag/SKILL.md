---
name: card-functions-tag
description: "Card-function catalog: what does a card DO? Tags one card with every catalogued function its text performs (sacrifice outlet, dies trigger, reanimation, landfall, …), each with the clause that earned it. Always invokes `uv run mm functions tag \"<card>\"`; offline. Triggers: \"what does <card> do\", \"tag <card> by function\", \"which functions does <card> have\", \"what roles does <card> fill\"."
---

# Card functions — tag a card

Deterministic, script-driven. `mm functions tag` reads the card's oracle text, runs the catalog's matchers (`config/card_functions.toml`) and lists each function with the matching clause. Offline: the corpus is Scryfall's daily-cached `oracle_cards` bulk file. The catalog covers twenty families (sacrifice, dies, graveyard, land, tokens, +1/+1 counters, removal, card draw, ramp, counterspells, protection, tutors, blink, discard, mill, lifegain, evasion, haste, anthems, burn); a card outside them reports no catalogued function.

## When to use

- "What does `<card>` do?" / "which functions does `<card>` have?"
- "Tag `<card>` by function."

**Don't** use for:
- Finding other cards with a function → [[card-functions-search]].
- Cards that do what a card does → [[card-functions-similar]].

## The canonical recipe

```bash
uv run mm functions tag "<card>"
```

`<card>` is a name, a face name, or a unique part of one; an ambiguous or unknown name exits 2 with candidates.

## Flags

| Flag | Effect |
|---|---|
| `--json` | Print the JSON only (both files are still written). |
| `--bulk PATH` | Read a local `oracle_cards` file instead of the cached bulk. |

## Output

Relay the markdown table and the `Full report: <path>` line (markdown + JSON under `output/card-functions/reports/`). Don't re-derive functions from the card text yourself.
