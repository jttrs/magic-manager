# Card-function baseline

`baseline.json.gz` records what the card-function catalog
(`config/card_functions.toml`) saw in one Scryfall `oracle_cards` corpus: every
tracked card (name, text hash, functions) and, per family, the wording shapes
the catalog left unexplained.
`mm functions drift` compares today's corpus with it to flag new cards, errata
and new wording (`docs/card-functions.md` section 7).

- Written only by `uv run mm functions drift --update-baseline`, after a
  reviewed drift run. Never hand-edited. It refuses to absorb new cards,
  errata, gone cards or new wording unless `--accept-drift` is passed.
- It changes whenever the catalog changes (it holds the catalog fingerprint),
  so a catalog PR refreshes it in the same PR.
