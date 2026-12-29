---
name: update-prices
description: "Bring the card price history (the price charts) up to date in the real database: copies the daily price files GitHub has stored, loads the missing days, and reports what was added. One command, safe from any checkout or worktree. Triggers: \"/update-prices\", \"update my prices\", \"update the price charts\", \"refresh price history\", \"load the latest prices\", \"catch up on prices\", \"pull the price files from GitHub\"."
---

# update-prices

Thin wrapper. Run the script and relay its stdout verbatim; it holds all the logic.

```bash
uv run python scripts/update_prices.py
```

Allow about 5 seconds a day of prices; use a long timeout, or the background for more than a few weeks. Run it only when the owner asks to update or load prices; that request is the OK to write to the real database. A question ("are my charts current?") isn't: answer it and offer to run this. The script only adds prices, never touches the collection, and never upgrades the database.

## If it doesn't exit 0

- **1** — it stopped early or a day failed. What loaded is kept. For a rate limit, wait 5 minutes and run it again once.
- **2** — refused, nothing changed: usually the code and the database are at different versions. Relay the message; don't work around it. A database upgrade goes through [[db-upgrade]].

It loads every missing day, for every card. Days loaded before 2026-12-28 hold only the set families owned then until `uv run mm prices backfill` has been run once (ask first; about 40 minutes, no downloads).

## Don't

- Don't run a plain `mm prices capture` from a worktree instead: it updates that worktree's own throwaway database.
- Don't delete price files or prices to "start clean" (CLAUDE.md core rule 6).
- For set prices used in reports (`mm set sync`, `--refresh`) this is the wrong skill. For how prices moved, use [[price-trends]].
