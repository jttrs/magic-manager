# Future work

The one list of work that is known, agreed and not yet done. Keep it current: when an item lands,
delete it in the same PR; when a review defers something or a decision parks it, add it here.
Design detail lives in the linked docs, not here.

Last reviewed: 2026-11-04 (main `0a15987`, companion 0.5.1).

## 1. Waiting on the owner (hardware, accounts, money)

Nothing here can be done from code alone. Agents can prepare and walk the owner through it, and
need an explicit OK at every irreversible step.

| # | Item | Notes / where |
|---|---|---|
| O1 | **Set up the Mac mini** | `docs/home-server.md` §1: non-admin user, FileVault, no sleep, firewall, key-only SSH, Homebrew (`git uv node@22 gnupg`), Tailscale (MagicDNS + HTTPS), Chrome, read-only deploy key. |
| O2 | **Create the accounts** | Discord + Google OAuth apps (redirects `https://<mini>.<tailnet>.ts.net/api/auth/callback/{discord,google}`); Cloudflare R2 bucket `magic-manager-backups` + read/write token (mini) + read-only token (laptop) + billing alert. Secrets go only in `.env` (`uv run mm secret status`). |
| O3 | **Install and cut over** | `deploy/macos/install.sh --origin … --trusted-proxy tailscale` (dry run, then `--apply`), then `cutover.sh prepare` → `install-data` → `finish` (rehearsed, never run for real). Afterwards the mini is the source of truth; the laptop works on `mm db pull` copies. Decide what happens to the laptop's own launchd serve/deploy. |
| O4 | **Live sign-in test** | Sign in with Discord and Google on the mini, `mm auth bind`, invite one friend, check isolation and that owner-only paths are refused. |
| O5 | **External access (step 11)** | Buy the domain, Cloudflare Tunnel (no open ports), `MM_PUBLIC_ORIGIN`, re-install with `--trusted-proxy cloudflare`, add the domain's OAuth redirects, re-pair the companion, then a focused security review before inviting outsiders (§25.0). |
| O6 | **Chrome Web Store** | **Paused until the rebrand** (owner, 2026-11-05) — the name, icons and listing copy change with it. Runbook (rebrand pre-flight, Chrome + Edge steps, post-approval PR, optional upload secrets): `docs/companion-store-publishing.md`. Developer account ($5) → `scripts/build_extension.py --store-zip` → listing from `extension/store/listing.md` → Unlisted → submit; then fill `extension/store/store.toml`. Check the listing's permission text matches 0.5.x (the optional `https://*/*` pool, one origin requested at Pair). Steps: `docs/browser-companion.md` § Chrome Web Store. |

## 2. Checks that need the live server

Live tests: the owner clicks in their own Chrome, an agent verifies (DB read-only with
`sqlite3 -readonly`; never press Import / Add during a check unless intended).

### Can run now (laptop live app `:8766`, companion paired)

Done 2026-11-05 on companion 0.5.1→0.5.2: Moxfield collection read, Moxfield binder (list →
per-binder read), Archidekt deck via the companion, and a read with an unloaded Archidekt tab open
(the `archidekt.blocked` fix, #230).

- **Private Archidekt deck:** the 2026-11-05 run used a public deck (`private: false`); repeat
  Add cards → Add decklist or product → a *private* deck URL → Read deck, signed in to Archidekt.
- **Moxfield binder card count:** the binder-list approval's Cards column is blank —
  `extension/src/readers/moxfield-collection.js` guesses `totalCards` / `cardCount` /
  `totalOverall`. One signed-in probe of Moxfield's `/v1/trade-binders` response names the real
  field; then fix the reader (companion 0.5.3) and pin it with a fixture.

### After the mini (O3, some after O5)

- **Tailscale proxy header:** confirm `tailscale serve` sets `X-Forwarded-For` on the mini, so the
  login rate limiter keys on the real client (`MM_TRUSTED_PROXY=tailscale`; #206 deferred item).
- **Replica lag allowance:** measure real R2 replication timing against `offsite.LAG_SLACK`
  (5 min); the rehearsal only measures a `file://` replica. Watch `replica-check` for false alarms.
- **Monthly restore drill:** `mm-hosted host verify-replica`.
- **Companion update keeps pairing:** on a real Chrome update, an existing `*.ts.net` pairing keeps
  its permission and bridge.
- **`/api/ingest/precons` speed:** ~5 s on the owner's live server, not reproduced in tests —
  profile it live.
- **Vendor canary auto-close:** the step that closes issue #119 on a clean nightly run has not
  fired live yet (#208).

## 3. Engineering backlog (no owner hardware needed)

Small PRs, one per item.

- **Collection's all-families payload:** Collection now opens on every family you own, which
  sends every catalogued printing of ~37 families (~19 MB uncompressed, ~1.5 s on the owner's
  data) even though Missing is off by default. Let `GET /api/collection` skip unowned printings
  when only owned cards are shown, fetching the rest when Missing is switched on.

- **CLI account delete and undo:** `mm auth delete-user` doesn't hold the web undo guard lock
  (the web route does) — a restore in flight could race the delete.
- **Split paths with spaces/symlinks:** `db._open_split` opens through `file:` URIs; no test covers
  a data dir whose path has spaces or symlinks.
- **Flaky earmark migration test:** confirm
  `tests/test_card_earmarks.py::test_v37_migration_single_and_split` is stable in CI history
  (reported order-dependent before #196).
- **Set-doc owner decisions:** every paper family now has a `docs/sets/<anchor>.md` (#232). Each
  keep/exclude tier there is "kept (default) — pending owner review". The proposals are now in
  `config/families.toml`: the empty or fancy-foil `[dupe_foil]` entries are configured (they only
  let `mm query missing-set` run for those families), and the exclusion proposals are
  `[[unobtainable.<anchor>.rules]]` entries with `enabled = false` (`selectors.FAMILY_PROPOSED_RULES`).
  Each rule, active or proposed, now has a per-user Count / Chase / Hide switch (`collection_prefs.set_family_rule`,
  `mm prefs rule`, `/api/preferences/collection/families`); the shipped state is the default. Still open:
  the sync gaps the docs found (Scryfall `variation` prints and non-English-only sets are never synced;
  finish-split core sets 7ed–10e; rarity `special` sheets) and the code-fix rows (`ktk` Arena `Ny`
  prints, `m15` prerelease alt art, `pusg`, `pptk`).
- **Flag reads when auth.db is unreadable:** once `auth.db` exists, every `features.enabled()`
  reads it (`features.instance_flags`), and the first `auth.store.connect()` per process writes
  its schema. A corrupt, locked or foreign-owned file (e.g. an `mm …` CLI run on the mini as a
  different OS user than the server; the file is 0600) then fails every flag-gated route and
  command. Hardening: catch `sqlite3.Error` in `instance_flags()`, log it, fall back to the file
  layers; read `defaults()` through a read-only connection.
- **Deploy scripts key on a bare `auth.db`:** `deploy/macos/cutover.sh` (install-data),
  `bin/litestream.sh` and `bin/replica-check.sh` treat `$MM_DATA_DIR/auth.db` as "cut over".
  A local (non-hosted) `mm flags set` against that dir before `install-data` would create it.
  `offsite._is_hosted_dir` now checks for accounts instead; the scripts could do the same.
- **Flag picker leftovers:** `feature_defaults` rows for a flag removed from `features.toml` are
  never cleared (re-declaring the name brings the old value back); closing the picker mid-toggle
  and toggling the same flag again can send overlapping PUTs (last write wins); tests missing for
  clearing a just-me override via the API, a pinned flag via the API/CLI, and `mm flags ls`
  text output / `mm flags set --json`.
- **"What counts" preference leftovers** (`collection_prefs.py`, review of the prefs PR):
  `update()` reads and writes the one JSON blob on two connections with no transaction, so two
  concurrent PUTs on different keys (two tabs, or the CLI while the web app saves) can lose one —
  wrap both in one `BEGIN IMMEDIATE`; a `get()` that started before an `update()` can put the old
  value back in the cache for up to 30 s (a generation counter bumped by `clear_cache` fixes it);
  `mm prefs set` from a terminal reaches a running `mm serve` only after its 30 s cache expires;
  a forget function that raises after the write commits turns a saved PUT into a 500.
- **Product-cost memo spellings:** `market._forget_product` clears a refreshed product's memo across
  user scopes by its exact `(kind, set_code, name, finish)`; if Deals and Secret Lair ever key the
  same drop under different name spellings, the other spelling keeps pre-refresh totals for ≤30 min
  (unconfirmed — check the two callers' names).
- **Card tags picker, stale search rows:** `oracleTagsQuery` keeps the previous search's data
  (`keepPreviousData`), so for the 200 ms debounce (and on reopening the popover) *All Scryfall tags*
  can list the previous search's rows under the new text; only an empty list says *Searching…*.
  Rows are real tags, so nothing wrong is saved. Mark or hide placeholder rows while
  `needle !== text` or the query is placeholder data (`web/src/views/collection/CardTagPicker.tsx`).

- **Card-function catalog, steps 2–4** (`docs/card-functions.md`; step 1 = engine + the
  `sacrifice` family + mine/coverage scripts). Step 2: author the `dies`, `graveyard` (cards leave /
  enter from a graveyard, return-to-battlefield enablers) and `land` (landfall incl. subtypes and
  this-turn conditions, land to graveyard, fetch) families by the method, coverage clean + Scryfall
  parity, and restore their `pairs_with` edges (edicts → dies, self-sacrifice → graveyard). Step 3:
  `scripts/function_{search,tag,similar,commander}.py`, the `mm functions …` CLI group and one
  thin skill per use case. Step 4: `scripts/function_drift.py` + a committed baseline
  (`reference/card-functions/`) to flag new wording and errata when Scryfall's corpus changes, and
  `card-functions-drift` / `card-functions-author` skills. Later: store tags in a catalog table and
  filter Collection / the deck editor by them; similar-cards and commander views in the web app;
  decide whether the catalog replaces or feeds the Tagger function roots.

## 4. Deferred by decision

Agreed not to do now; revisit only when the reason changes.

| Item | Why deferred | Ref |
|---|---|---|
| Backup encryption (Litestream `age`) | Needs an off-box key escrow plan first | `docs/webapp-architecture-decision.md` §25.2 |
| Linux / systemd deploy kit (`deploy/linux/`) | Mac mini is the only host | §26, H7 |
| Docker vendor move | Same | §26, H7 |
| Price-freshness cues in the web app (Secret Lair *prices from <date>* / *pricing N…*, History *N sets older than a week* and *prices <date>*, Rankings *read <ago>*) | Removed with the header strip's stats text (owner decision, Nov 2026: no stats in the strip). If staleness should be visible again, show it as an in-sheet status line only when prices are stale, not as a header count. API fields `stale_sets`, `prices_as_of`, `prices_at` are still served. | PR 2 review (strip + copy picker) |
| Forced provider re-login before account delete | Owner kept the 10-min fresh sign-in + typed confirm (2026-11-03) | `docs/handoff/05-owner.md` |
