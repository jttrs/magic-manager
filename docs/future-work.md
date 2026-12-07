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

- **Price history — web chart:** `price_trends.trend` already returns a weekly series and
  checkpoints. Surface it as a chart in the card inspector (one printing) and on Collection
  (the shown families, owned copies), via an `api/` adapter over the same engine.
- **Price history — daily capture on the server:** `mm prices capture` is manual for now (owner
  decision, 2026-12-04). Once the mini runs, add a `com.magic-manager.hosted.price-capture`
  agent (daily `mm prices capture` against `catalog.db`, notify on failure) following
  `catalog-backup`'s plist + `bin/*.sh` + `install.sh SERVICES` pattern. Until then, gaps
  close themselves while they're inside tcgcsv's archive (back to 2024-02-08).
- **Price history — families you start owning later:** `backfill` re-reads every kept archive
  when the owned-family set changes (local files only, ~5 min). If that gets annoying, top up
  only the new roots (`mm prices backfill --families <new>`) automatically instead.

- **Collection's all-families payload:** Collection now opens on every family you own, which
  sends every catalogued printing of ~37 families (~19 MB uncompressed, ~1.5 s on the owner's
  data) even though Missing is off by default. Let `GET /api/collection` skip unowned printings
  when only owned cards are shown, fetching the rest when Missing is switched on.

- **Edit counts draft on the server:** Collection's Edit counts draft lives in browser storage
  (`mm.collection.checklist`), so it doesn't follow you to another device or browser. Store it
  per user (a user table, so via the `db-upgrade` skill) and keep localStorage as the offline
  cache. Owner decision 2026-12-06: browser storage first, server side later.
- **Edit counts engine follow-ups (review of the Edit counts PR, 2026-12-07):** move
  `CountChange`/`StaleCounts`/`BelowPledged`/`plan_counts`/`apply_counts` out of the ~3.5k-line
  `sets.py` into their own module (re-exported); add `name` to `plan_counts`' stale rows (drops
  `apply_counts`' extra lookup and lets the Review dialog name moved cards); run the plan + write
  under `BEGIN IMMEDIATE` so a concurrent CLI write can't land between them; the sheet's running
  totals (`core/checklist.ts summarize`) and the server plan compute the same sums twice and can
  drift — consider showing only the server's in the strip; a web test for the Review dialog's
  stale path (preview stale → flag → Keep my counts → Approve).

- **CLI account delete and undo:** `mm auth delete-user` doesn't hold the web undo guard lock
  (the web route does) — a restore in flight could race the delete.
- **Split paths with spaces/symlinks:** `db._open_split` opens through `file:` URIs; no test covers
  a data dir whose path has spaces or symlinks.
- **Flaky earmark migration test:** confirm
  `tests/test_card_earmarks.py::test_v37_migration_single_and_split` is stable in CI history
  (reported order-dependent before #196).
- **Set-doc owner decisions:** every paper family has a `docs/sets/<anchor>.md` (#232); each
  keep/exclude tier there is "kept (default) — pending owner review". The 127 exclusion proposals
  are `enabled = false` rules in `config/families.toml` (#235) that each user can already switch on
  under Settings → What counts → Customize by family (#236). Owner to decide:
  - which proposals become shipped defaults (delete the rule's `enabled = false` line);
  - whole families to track or skip outright (hho, psal, phuk, cst, rqs, sum, …) — today a family
    can only be thinned rule by rule;
  - `trk` 327–331 crew foils: which product they ship in is unconfirmed (`docs/sets/trk.md`);
  - `bro` `brr` schematic-art row: described in the doc, not encoded as a rule.
  Some docs still say "proposed" in prose where the rule now exists; the event-promo rules infer
  promo types from the docs' row text; `prix` keeps a 5-of-6 choice; `soi`'s `psoi` rule matches 5
  prints vs the doc's 6 (one print isn't in the local catalog).
- **Set-doc sync gaps** (found while characterizing; prints the app never sees):
  - Scryfall `variation` prints are never synced — 95 across 33 sets, incl. `fin` Kuja ×4, `mkm`
    ×11, `soi` ×5, `ons` 200★ (its own art), `pulg` 122†, `arn` ×14, `trk` 450†.
  - Non-English-only sets/prints can't be synced: `rin`, `ren`, `bchr`, `fbb`, `4bb`, `ps11`,
    `psal`, `pjud`, `ptor`, the `inv`/`pls`/`apc`/`ody` novelty-language prereleases, the
    `schinesealtart` zhs prints in `5ed`/`6ed`/`7ed`/`usg`/`inv`/`por`, `mir` 120†.
  - Finish-split core sets `7ed`–`10e`; rarity `special` sheets (`tsb`, `mps`, `mp2`, `tsr`) are
    selectable via the `missing_rarities` preference but off by default.
- **Set-doc code fixes:** `ktk` Arena `Ny` prints aren't detected as digital; `jmp`'s `ajmp`
  (a `set_codes` proposal exists); `pusg`, `pptk`. The datestamped drop
  (`missing.drop_datestamped_with_sibling`) matches name + treatment, not art, so alt-art
  prereleases are hidden with their sibling (`m15` `pm15`, the Kaldra cycle) — the `datestamped`
  preference turns the drop off globally, but a per-art match would fix it.
- **Set-doc refreshes due:** re-characterize `nau` after its 2027-02-05 release (then add its
  `[dupe_foil]` entry) and `mdd` after 2027-04-09; read `trc` 132–177's source decks from MTGJSON.
  (`pf27`/`pw27` annual promo roots are left undocumented by design.)
- **Per-family rule switches, leftovers** (#236 review): the Serialized kind's Include is vetoed by
  shipped hard rules matching serialized prints while *Customize by family* is off; family rules
  apply to Collection and missing lists but not to generated checklists (`mm set master-list`);
  `set_targets.include_variants` stores only the group switch, not per-kind choices; scene-panel
  prints ignore Hide in Collection; a hand-typed cross-family `treatment=preferred` selector refuses
  more often. Tests missing: hosted cross-user Collection/missing output, `FamilyRulesSettings`
  rollback and failure paths, the `db.user_scope()` memo per env var, scene panel + serialized.
  Next step from the original idea: switches for the product rules (`config/precon.toml`,
  `config/product_priority.toml`).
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
  a forget function that raises after the write commits turns a saved PUT into a 500. The same
  lost-update race applies to `collection.family_rules` / `collection.variant_kinds` (#236).
- **Product-cost memo spellings:** `market._forget_product` clears a refreshed product's memo across
  user scopes by its exact `(kind, set_code, name, finish)`; if Deals and Secret Lair ever key the
  same drop under different name spellings, the other spelling keeps pre-refresh totals for ≤30 min
  (unconfirmed — check the two callers' names).
- **Card tags picker, stale search rows:** `oracleTagsQuery` keeps the previous search's data
  (`keepPreviousData`), so for the 200 ms debounce (and on reopening the popover) *All Scryfall tags*
  can list the previous search's rows under the new text; only an empty list says *Searching…*.
  Rows are real tags, so nothing wrong is saved. Mark or hide placeholder rows while
  `needle !== text` or the query is placeholder data (`web/src/views/collection/CardTagPicker.tsx`).

- **Card-function catalog, later** (`docs/card-functions.md`). Store tags in a catalog table and
  filter Collection / the deck editor by them; similar-cards and commander views in the web app;
  decide whether the catalog replaces or feeds the Tagger function roots.
  More families, authored the same way (`card-functions-author`): the six so far cover about a
  third of Commander cards; next by EDHREC weight are removal, card draw, ramp, counterspells and
  protection.
- **Card-function probe gaps** (found by comparing unlisted Tagger tags against the catalog). The
  family probes never see these wordings, so no function can tag them — widen each probe, then
  bring coverage back to zero unexplained shapes:
  - graveyard hate worded "exile all graveyards" / "exile target player's graveyard" / "exile …
    cards **in** your graveyard" (the probe only reads "**from** … graveyard"; ~60 cards: Thraben
    Charm, Kaya's Guile, Mizzix's Mastery) → `graveyard.exile.hate` / `.yours`;
  - collect evidence (24 cards; its reminder text is stripped) → `graveyard.exile.cost`;
  - "put there from the battlefield this turn" and gravestorm (27: Brought Back, Second Sunrise,
    Faith's Reward) → `dies.trigger.this_turn`;
  - moving counters of any kind (18: The Ozolith, Nesting Grounds, Resourceful Defense) →
    `counters.move`;
  - small: shuffle a graveyard into a library (3), reanimate cards "in/of" an opponent's graveyard
    (4: Supper for Spiders, Bone Dancer), "each player …, then creates" (Awaken the Erstwhile).

## 4. Deferred by decision

Agreed not to do now; revisit only when the reason changes.

| Item | Why deferred | Ref |
|---|---|---|
| Backup encryption (Litestream `age`) | Needs an off-box key escrow plan first | `docs/webapp-architecture-decision.md` §25.2 |
| Linux / systemd deploy kit (`deploy/linux/`) | Mac mini is the only host | §26, H7 |
| Docker vendor move | Same | §26, H7 |
| Price-freshness cues in the web app (Secret Lair *prices from <date>* / *pricing N…*, History *N sets older than a week* and *prices <date>*, Rankings *read <ago>*) | Removed with the header strip's stats text (owner decision, Nov 2026: no stats in the strip). If staleness should be visible again, show it as an in-sheet status line only when prices are stale, not as a header count. API fields `stale_sets`, `prices_as_of`, `prices_at` are still served. | PR 2 review (strip + copy picker) |
| Forced provider re-login before account delete | Owner kept the 10-min fresh sign-in + typed confirm (2026-11-03) | `docs/handoff/05-owner.md` |
