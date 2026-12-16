---
name: card-functions-drift
description: "Card-function catalog: did new sets or errata change what cards do? Compares today's Scryfall oracle corpus with the committed baseline and lists new cards, errata, retagged cards, new unexplained wording and unsigned overlaps. Always invokes `uv run mm functions drift`; offline apart from the cached bulk file. Triggers: \"a new set came out\", \"check card functions for drift\", \"did errata change any card functions\", \"refresh the card-function baseline\"."
---

# Card functions — drift

Deterministic, script-driven. `mm functions drift` tags the current `oracle_cards` corpus with the catalog (`config/card_functions.toml`) and diffs it against `reference/card-functions/baseline.json.gz`. Details: `docs/card-functions.md` section 7.

## When to use

- A new set released, or errata may have landed.
- "Check card functions for drift" / "refresh the card-function baseline".

**Don't** use to change the catalog → [[card-functions-author]].

## The canonical recipe

1. `uv run mm functions drift` — exit 0 clean, 1 needs review, 2 no baseline or bad args, 3 data source unreadable.
2. For each item, relay the report and inspect with `uv run mm functions tag "<card>"` and `uv run mm functions mine --family <f> --status unexplained`.
3. Changing the catalog is the author skill's job → [[card-functions-author]].
4. After the user approves the catalog changes and `uv run mm functions coverage --scryfall` is clean, run `uv run mm functions drift --update-baseline` (add `--accept-drift` once the user has reviewed the new cards / errata / gone / new wording, and `--accept-overlaps` once every unsigned overlap was read — it refuses them otherwise) and commit the baseline with the catalog change.

Never update the baseline to make drift "pass" without reviewing.

## Flags

| Flag | Effect |
|---|---|
| `--json` | Print the JSON only (both report files are still written). |
| `--limit N` | Rows per section in the markdown (default 40, 0 = all). |
| `--update-baseline` | Write today's snapshot as the baseline. Compares first: refuses (exit 1) unreviewed new cards, errata, gone cards, new wording or unsigned overlaps, and lists the tags a catalog edit lost and gained. |
| `--accept-drift` | With `--update-baseline`: absorb that reviewed drift too. Only after the user approves. |
| `--accept-overlaps` | With `--update-baseline`: sign off the listed tags that rest only on wording a family ignore describes. Only after reading each card; a leak is fixed in the catalog instead. |
| `--bulk PATH` / `--baseline PATH` | Use a local corpus / baseline file. |

## Output

Relay the markdown and the `Full report: <path>` line (markdown + JSON under `output/card-functions/reports/`). Don't re-derive functions from card text yourself.
