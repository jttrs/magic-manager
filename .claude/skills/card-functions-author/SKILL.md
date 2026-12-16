---
name: card-functions-author
description: "Card-function catalog: add or extend a function, family or rule in config/card_functions.toml, following the mine, write, golden, coverage, parity method. Command checklist over deterministic scripts; the TOML edit is the only judgment step. Triggers: \"add a card function\", \"the catalog misses <card>\", \"extend the <family> family\", \"new wording for landfall\"."
---

# Card functions — author the catalog

The method is `docs/card-functions.md` section 4. Scripts decide everything except what goes into `config/card_functions.toml`; that edit is the one place judgment goes.

## Checklist

1. Mine the wording:
   `uv run mm functions mine --probe '<regex>'` or `uv run mm functions mine --family <F> --status unexplained`.
2. Read "Leaks seen before" in `docs/card-functions.md` section 4, then edit `config/card_functions.toml`: rules, excludes (each with a reason), family ignores (each with a reason and an `example` card only it explains), golden `must` / `must_not`, `scryfall` terms, `tagger` slugs (+ known misses), `pairs_with`.
3. Rebuild the offline fixture: `uv run python scripts/function_fixture.py`.
4. `uv run pytest tests/test_card_functions.py`.
5. `uv run mm functions coverage --family <F>` until exit 0. Then read EVERY row of the report's *Tagged only on wording a family ignore describes* lists (unsigned ones only): treat each as a leak until the card's text shows otherwise (guard the rule or add an exclude + `must_not` golden); tell the user which you judged intended.
6. `uv run mm functions coverage --family <F> --scryfall` (parity; no ignored terms).
7. `uv run mm functions drift` — expect retagged rows from your edit; review them.
8. After the user approves, `uv run mm functions drift --update-baseline` (it refuses unreviewed corpus drift; `--accept-drift` only after the user reviews it; `--accept-overlaps` only after every unsigned overlap was read) and commit the baseline with the catalog change ([[card-functions-drift]]).

Don't hand-edit the baseline or skip coverage to get a clean run.
