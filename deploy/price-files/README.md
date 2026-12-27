# Price files

A private repository that keeps every daily TCGplayer price file from tcgcsv.com for
magic-manager's price history: one release a year (`price-files-2026`), one file a day.
**Kept forever: never delete a release or a file, and keep this repository private** (the
data is tcgcsv's, not ours to publish).

- **Daily job:** `.github/workflows/price-files.yml` runs magic-manager's `mm prices store` at
  21:43 UTC. A day still missing after 2 days fails the run and opens an issue here.
- **Load the files at home:** in magic-manager, `uv run mm prices capture --from-github`.
- **Upload files a computer already has:** `uv run mm prices store --max-downloads 0`.

This README and the workflow come from magic-manager's `deploy/price-files/`; change them there
first, then copy them here. If magic-manager becomes private, the job needs a read-only deploy
key to check it out.
