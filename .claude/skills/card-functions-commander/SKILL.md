---
name: card-functions-commander
description: "Card-function catalog: cards of interest for a commander, by what its text does. One section per function the commander performs (more of the same) and per function linked to it by the catalog's pairs_with edges, either direction (payoffs that use what it does, enablers that feed it), within its colour identity and Commander-legal; cards in several sections first. Always invokes `uv run mm functions commander \"<commander>\"`; offline. Triggers: \"cards of interest for <commander>\", \"what synergizes with <commander>\", \"build around <commander> by function\"."
---

# Card functions — a commander's cards of interest

Deterministic, script-driven. Offline: Scryfall's daily-cached `oracle_cards` bulk file. The catalog covers twenty families (sacrifice, dies, graveyard, land, tokens, +1/+1 counters, removal, card draw, ramp, counterspells, protection, tutors, blink, discard, mill, lifegain, evasion, haste, anthems, burn); a commander outside them reports no catalogued function.

## When to use

- "Cards of interest for `<commander>`" / "what synergizes with `<commander>`".
- "Build around `<commander>` by function."

**Don't** use for:
- Community inclusion data (what decks actually run) → [[edhrec-commander]].
- Cards like one card → [[card-functions-similar]].

## The canonical recipe

```bash
uv run mm functions commander "<commander>" [--per-function N] [--overlap N] [--mv-max N] [--type TEXT]
```

Colour identity and Commander legality always come from the commander. Sections: *Same as the commander*, *Pays off what it does*, *Feeds what it does*.

## Flags

| Flag | Effect |
|---|---|
| `--per-function N` | Cards per section (default 15, 0 = all). |
| `--overlap N` | Rows in the *In several sections* table (default 25). |
| `--mv-max N` / `--type TEXT` | Mana value ceiling / type-line substring. |
| `--json` | Print the JSON only (both files are still written). |

## Output

Relay the markdown and the `Full report: <path>` line (markdown + JSON under `output/card-functions/reports/`). Don't re-rank the sections.
