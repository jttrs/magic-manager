"""SQLite store for magic-manager.

Live DB at ``db/magic_manager.db`` under the repo root. Snapshots land in
``db/bak/``, files displaced by a restore land in ``db/replaced/``. SQLite's
``-wal`` and ``-shm`` siblings are colocated with the live file. Schema is
created on first connect; subsequent versions add migrations to the
``MIGRATIONS`` list and bump ``CURRENT_VERSION``.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import sqlite3
import sys
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, Iterator

from . import layout as _layout
from . import util as _util

DB_DIR_NAME = "db"
BAK_SUBDIR = "bak"
REPLACED_SUBDIR = "replaced"
DB_FILENAME = "magic_manager.db"


def db_dir() -> Path:
    """Directory holding the live DB, its WAL/SHM siblings, and bak/+replaced/.

    Honors ``MAGIC_MANAGER_DB`` as a file-path override (the test/rehearsal
    flow sets it to a temp file); the parent of that override path becomes
    the effective ``db_dir()`` for the process.
    """
    override = os.environ.get("MAGIC_MANAGER_DB")
    if override:
        return Path(override).parent
    return _repo_root() / DB_DIR_NAME


def db_path() -> Path:
    override = os.environ.get("MAGIC_MANAGER_DB")
    if override:
        return Path(override)
    return db_dir() / DB_FILENAME


def bak_dir() -> Path:
    return db_dir() / BAK_SUBDIR


def replaced_dir() -> Path:
    return db_dir() / REPLACED_SUBDIR


def _repo_root() -> Path:
    # walk up from this file until we find pyproject.toml; fall back to cwd
    here = Path(__file__).resolve()
    for parent in [here, *here.parents]:
        if (parent / "pyproject.toml").exists():
            return parent
    return Path.cwd()


SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS cards (
    scryfall_id        TEXT PRIMARY KEY,
    oracle_id          TEXT,
    name               TEXT NOT NULL,
    set_code           TEXT NOT NULL,
    collector_number   TEXT NOT NULL,
    rarity             TEXT NOT NULL,
    mana_cost          TEXT,
    cmc                REAL,
    type_line          TEXT,
    colors             TEXT,           -- JSON array
    color_identity     TEXT,           -- JSON array
    prices_usd         REAL,
    prices_usd_foil    REAL,
    prices_updated_at  TEXT,
    image_uri          TEXT,
    scryfall_uri       TEXT,
    is_promo           INTEGER NOT NULL DEFAULT 0,
    is_token           INTEGER NOT NULL DEFAULT 0,
    frame_effects      TEXT,           -- JSON array
    finishes           TEXT,           -- JSON array (e.g. ["nonfoil","foil"])
    oracle_text        TEXT,
    UNIQUE (set_code, collector_number)
);

CREATE INDEX IF NOT EXISTS cards_name_idx ON cards (name);
CREATE INDEX IF NOT EXISTS cards_set_idx  ON cards (set_code);

CREATE TABLE IF NOT EXISTS lists (
    label       TEXT PRIMARY KEY,
    kind        TEXT NOT NULL DEFAULT 'other',
    source      TEXT NOT NULL DEFAULT 'manual',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    notes       TEXT
);

CREATE TABLE IF NOT EXISTS list_rows (
    label        TEXT NOT NULL,
    scryfall_id  TEXT NOT NULL,
    finish       TEXT NOT NULL CHECK (finish IN ('nonfoil','foil')),
    quantity     INTEGER NOT NULL CHECK (quantity >= 0),
    priority     INTEGER,
    notes        TEXT,
    PRIMARY KEY (label, scryfall_id, finish),
    FOREIGN KEY (label) REFERENCES lists(label) ON DELETE CASCADE,
    FOREIGN KEY (scryfall_id) REFERENCES cards(scryfall_id)
);

CREATE INDEX IF NOT EXISTS list_rows_card_idx ON list_rows (scryfall_id);

CREATE TABLE IF NOT EXISTS imports (
    run_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    command       TEXT NOT NULL,
    source_path   TEXT,
    rows_changed  INTEGER NOT NULL DEFAULT 0,
    at            TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key    TEXT PRIMARY KEY,
    value  TEXT
);
"""


SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS ingest_log (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    at            TEXT NOT NULL,           -- ISO timestamp (UTC)
    label         TEXT NOT NULL,
    mode          TEXT NOT NULL CHECK (mode IN ('replace','additive')),
    source_path   TEXT NOT NULL,           -- input/<slug>-<slice>.xlsx (pre-archive)
    archived_path TEXT,                    -- input/processed/...; NULL if archive failed
    file_sha256   TEXT NOT NULL,
    rows_added    INTEGER NOT NULL DEFAULT 0,
    rows_updated  INTEGER NOT NULL DEFAULT 0,
    rows_zeroed   INTEGER NOT NULL DEFAULT 0,
    status        TEXT NOT NULL CHECK (status IN ('success','failed')),
    error         TEXT
);

CREATE INDEX IF NOT EXISTS ingest_log_hash_idx ON ingest_log (file_sha256);
"""


# V1.3: Universes Beyond awareness — flavor names + treatment fields.
# ALTER TABLE ADD COLUMN is not idempotent in SQLite, but _ensure_schema()
# runs migrations only once (MIGRATIONS[have:]).
SCHEMA_V3 = """
ALTER TABLE cards ADD COLUMN flavor_name     TEXT;
ALTER TABLE cards ADD COLUMN promo_types     TEXT;
ALTER TABLE cards ADD COLUMN border_color    TEXT;
ALTER TABLE cards ADD COLUMN full_art        INTEGER;
ALTER TABLE cards ADD COLUMN security_stamp  TEXT;
ALTER TABLE cards ADD COLUMN is_reskin       INTEGER NOT NULL DEFAULT 0;
CREATE INDEX IF NOT EXISTS cards_is_reskin_idx ON cards (is_reskin);
"""


# V2.0 (schema V4): split list_rows into proper fact tables.
#
# This migration creates new tables and translates the V1 list_rows data
# into them. The OLD list_rows / lists tables are LEFT IN PLACE for one
# session of safety — V5 (a future migration) drops them once V4 has been
# in production long enough to confirm nothing depends on the old shape.
#
# The Python post-migration helper (``_run_v4_python_migration``) runs
# AFTER this SQL block to handle two operations SQL alone can't do
# cleanly: deck_id allocation (per deck:* label) and set_targets seeding
# (which needs Scryfall family resolution).
SCHEMA_V4 = """
-- INVENTORY: physical cards owned. ONE row per (scryfall_id, finish).
-- This is THE source of truth for "do I own this card?" — no other table
-- answers it. Replaces the role of `set:*` rows with qty>0 plus `owned:*`
-- rows in the V1 list_rows model.
CREATE TABLE IF NOT EXISTS inventory (
    scryfall_id   TEXT NOT NULL,
    finish        TEXT NOT NULL CHECK (finish IN ('nonfoil','foil')),
    quantity      INTEGER NOT NULL CHECK (quantity > 0),
    acquired_at   TEXT,                       -- ISO date when first added
    notes         TEXT,
    PRIMARY KEY (scryfall_id, finish),
    FOREIGN KEY (scryfall_id) REFERENCES cards(scryfall_id)
);

CREATE INDEX IF NOT EXISTS inventory_scryfall_idx ON inventory (scryfall_id);

-- WISHLIST_ENTRIES: cards I want. Many wishlists can target the same card,
-- so this table has a category column instead of an FK to a 'wishlists'
-- table. Replaces the V1 `wishlist:*` / `buy:*` / `idea:*` label kinds.
CREATE TABLE IF NOT EXISTS wishlist_entries (
    scryfall_id   TEXT NOT NULL,
    finish        TEXT NOT NULL CHECK (finish IN ('nonfoil','foil','either')),
    category      TEXT NOT NULL DEFAULT 'default',
    qty_wanted    INTEGER NOT NULL CHECK (qty_wanted > 0),
    priority      INTEGER,
    notes         TEXT,
    added_at      TEXT NOT NULL,
    PRIMARY KEY (scryfall_id, finish, category),
    FOREIGN KEY (scryfall_id) REFERENCES cards(scryfall_id)
);

CREATE INDEX IF NOT EXISTS wishlist_category_idx ON wishlist_entries (category);
CREATE INDEX IF NOT EXISTS wishlist_scryfall_idx ON wishlist_entries (scryfall_id);

-- DECKS: compositions, independent of ownership.
CREATE TABLE IF NOT EXISTS decks (
    deck_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    slug          TEXT UNIQUE NOT NULL,        -- 'atraxa-superfriends'
    name          TEXT NOT NULL,                -- 'Atraxa Superfriends'
    format        TEXT,                          -- 'commander', 'modern', 'cube'
    archetype     TEXT,
    notes         TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

-- DECK_CARDS: deck composition. ONE row per (deck_id, scryfall_id, board, finish).
CREATE TABLE IF NOT EXISTS deck_cards (
    deck_id       INTEGER NOT NULL,
    scryfall_id   TEXT NOT NULL,
    board         TEXT NOT NULL CHECK (board IN ('main','side','commander','companion','maybe')),
    finish        TEXT NOT NULL CHECK (finish IN ('nonfoil','foil','either')),
    count         INTEGER NOT NULL CHECK (count > 0),
    PRIMARY KEY (deck_id, scryfall_id, board, finish),
    FOREIGN KEY (deck_id) REFERENCES decks(deck_id) ON DELETE CASCADE,
    FOREIGN KEY (scryfall_id) REFERENCES cards(scryfall_id)
);

CREATE INDEX IF NOT EXISTS deck_cards_deck_idx ON deck_cards (deck_id);
CREATE INDEX IF NOT EXISTS deck_cards_scryfall_idx ON deck_cards (scryfall_id);

-- SET_TARGETS: which sets the user is actively tracking. Populated when
-- `mm set master-list <name>` runs. Selectors like `set:fin missing` use
-- this to know the family scope. The list of printings in the family lives
-- in `cards`; set_targets just records intent.
CREATE TABLE IF NOT EXISTS set_targets (
    anchor_code       TEXT PRIMARY KEY,        -- 'fin'
    related_codes     TEXT NOT NULL,            -- JSON array of family codes
    include_variants  INTEGER NOT NULL DEFAULT 0,
    rarity_filter     TEXT,                     -- JSON array if --rarity used; NULL = all
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);

-- Migrate inventory: every list_row from set:* or owned:* labels with
-- qty>0 → inventory. SUM by (scryfall_id, finish) so multi-label tracking
-- collapses cleanly. Conflict resolution: SUM is deterministic and matches
-- the "every list_row qty represents a physical card" model.
INSERT OR IGNORE INTO inventory (scryfall_id, finish, quantity, acquired_at)
SELECT lr.scryfall_id, lr.finish, SUM(lr.quantity),
       MIN(COALESCE(l.created_at, datetime('now')))
FROM list_rows lr
JOIN lists l ON l.label = lr.label
WHERE lr.quantity > 0
  AND (lr.label LIKE 'set:%' OR lr.label LIKE 'owned:%')
GROUP BY lr.scryfall_id, lr.finish;

-- Migrate wishlist entries: V1's wishlist:/buy:/idea: prefixes get
-- their suffix as `category`. The prefix itself is preserved as a
-- category-name option (e.g. 'wishlist:edh-staples' becomes
-- category='edh-staples'; 'buy:reserved-list' becomes 'reserved-list').
-- Cross-prefix collisions (same suffix in wishlist: and buy:) get one
-- category each because PRIMARY KEY is (scryfall_id, finish, category).
INSERT OR IGNORE INTO wishlist_entries
    (scryfall_id, finish, category, qty_wanted, added_at)
SELECT lr.scryfall_id, lr.finish,
       SUBSTR(lr.label, INSTR(lr.label, ':') + 1) AS category,
       lr.quantity,
       COALESCE(l.created_at, datetime('now'))
FROM list_rows lr
JOIN lists l ON l.label = lr.label
WHERE lr.quantity > 0
  AND (lr.label LIKE 'wishlist:%'
       OR lr.label LIKE 'buy:%'
       OR lr.label LIKE 'idea:%');

-- Note: deck:* labels and set_targets are migrated by Python helpers
-- (see _run_v4_python_migration) because they need INSERT...RETURNING
-- semantics and Scryfall family resolution respectively.
"""


# V5: split deck composition (`deck_cards`, the recipe) from card assignment
# (`deck_assignments`, which physical inventory currently fulfills the recipe).
# Before V5, "the deck's cards" and "the physical cards standing in for the
# deck" were the same rows in `deck_cards`, which forced `deck import-precon
# --copies 2` to fabricate `-2` slug clones. Under V5, the recipe is unchanged
# by physical composition/decomposition; only `deck_assignments` moves.
#
# No back-fill: every pre-existing deck starts with zero assignments. Users
# who want to bind inventory to an existing deck run `mm deck compose <slug>`
# explicitly.
SCHEMA_V5 = """
CREATE TABLE IF NOT EXISTS deck_assignments (
    deck_id       INTEGER NOT NULL,
    scryfall_id   TEXT NOT NULL,
    finish        TEXT NOT NULL CHECK (finish IN ('nonfoil','foil')),
    count         INTEGER NOT NULL CHECK (count > 0),
    assigned_at   TEXT NOT NULL,
    PRIMARY KEY (deck_id, scryfall_id, finish),
    FOREIGN KEY (deck_id) REFERENCES decks(deck_id) ON DELETE CASCADE,
    FOREIGN KEY (scryfall_id) REFERENCES cards(scryfall_id)
);

CREATE INDEX IF NOT EXISTS deck_assignments_card_idx ON deck_assignments (scryfall_id, finish);
CREATE INDEX IF NOT EXISTS deck_assignments_deck_idx ON deck_assignments (deck_id);
"""


# V6: record which set a deck came from. import_precon knows the MTGJSON source
# set (deck_data['code'], e.g. 'NCC') but previously discarded it, so a deck's
# only tie to a family was via its cards' set_code — a heuristic. This column is
# the hard link: set_status and any family-scoped deck query can filter decks by
# source_set_code directly. Nullable; hand-created decks (mm deck create) leave
# it NULL. Existing precon decks are backfilled from their dominant card set.
SCHEMA_V6 = """
ALTER TABLE decks ADD COLUMN source_set_code TEXT;
"""


# V7: precon unit ledger. The precon checklist (`mm set precon-list`) tracks
# preconstructed decks AS UNITS — how many built (constructed) vs torn-down
# (deconstructed) copies of each product the user has. Keyed by the MTGJSON
# deck fileName (stable, unique per product). This is a recorded ledger the
# checklist ingest writes to; it is NOT inferred from loose inventory (that
# reconciliation is a separate future effort). The `modify` precon checklist
# prefills its two fill columns from this table.
SCHEMA_V7 = """
CREATE TABLE IF NOT EXISTS precon_ledger (
    file_name         TEXT PRIMARY KEY,
    constructed_qty   INTEGER NOT NULL DEFAULT 0 CHECK (constructed_qty >= 0),
    deconstructed_qty INTEGER NOT NULL DEFAULT 0 CHECK (deconstructed_qty >= 0),
    updated_at        TEXT NOT NULL
);
"""


# V8: Jumpstart front/title cards (e.g. "Scarlet", "DOOM") live in a dedicated
# memorabilia set (fmsc for MSH, jtla for TLE) and are NOT in MTGJSON deck
# JSON — the link is by name match into the front-card set. They add to a
# pack's singles value and feed a bulk-output command, but must NEVER appear
# in `set:*`/`missing-set`/master-list/inventory queries. The isolation is
# structural: front cards live ONLY in this table, never in `cards`, so every
# query that reads `cards` is automatically blind to them. Re-derivable via
# `front_cards.sync_front_cards()` — a Scryfall fetch, nothing precious.
SCHEMA_V8 = """
CREATE TABLE IF NOT EXISTS front_cards (
    scryfall_id       TEXT PRIMARY KEY,
    set_code          TEXT NOT NULL,
    family_anchor     TEXT NOT NULL,
    name              TEXT NOT NULL,
    normalized_name   TEXT NOT NULL,
    collector_number  TEXT,
    prices_usd        REAL,
    prices_usd_foil   REAL,
    finishes          TEXT,
    scryfall_uri      TEXT,
    fetched_at        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS front_cards_anchor_idx ON front_cards (family_anchor, normalized_name);
"""


# V9: front-card price provenance. Scryfall carries no USD price for most
# Jumpstart front cards (fmsc/jtla are `nonfoil` memorabilia it doesn't
# track), but Mana Pool does. `front_cards.sync_front_cards()` now falls back
# to the Mana Pool catalog price ONLY for front cards (never for `cards`), and
# records which source each price came from here. NULL/'scryfall' = Scryfall
# (or unpriced); 'manapool' = filled from the Mana Pool fallback.
SCHEMA_V9 = """
ALTER TABLE front_cards ADD COLUMN price_source TEXT;
"""


# V10: reconcile precon tracking to a SINGLE source of truth. The V7
# `precon_ledger` (keyed by MTGJSON fileName) drifted from the `decks` table
# (keyed by slug, no fileName link) because they shared no join key and were
# written by different paths. Fix: put the join key ON the deck row and derive
# unit counts from decks, then drop the ledger.
#   - source_precon_file_name: the MTGJSON deck fileName the deck came from
#     (the missing join key; NULL for hand-built decks).
#   - is_deconstructed: 0 = built/kept-assembled, 1 = torn-down-for-parts (the
#     recipe is kept as a deck row but its cards are loose, not pledged).
# constructed_qty(X)   = COUNT(decks WHERE source_precon_file_name=X AND is_deconstructed=0)
# deconstructed_qty(X) = COUNT(decks WHERE source_precon_file_name=X AND is_deconstructed=1)
# The V10 Python hook back-derives the fileName for existing decks and DROPs
# precon_ledger (see `_run_v10_python_migration`).
SCHEMA_V10 = """
ALTER TABLE decks ADD COLUMN source_precon_file_name TEXT;
ALTER TABLE decks ADD COLUMN is_deconstructed INTEGER NOT NULL DEFAULT 0;
CREATE INDEX IF NOT EXISTS decks_precon_fn_idx ON decks (source_precon_file_name);
"""


# V11: widen the built/torn-down BOOLEAN into a named precon STATE. Originally a
# 3-value enum ('built', 'deconstructed', 'pool') where 'pool' marked card-POOL
# products (Starter Collection, Scene Boxes) that were never playable decks. The
# 'pool' state was later RETIRED — the live model is 2-value ('built' /
# 'deconstructed'), and pool-shaped products now default to 'deconstructed'
# (a Scene Box kept intact is just 'built'). See decks._PRECON_STATES.
#   - 'built'         : a real deck, assembled (cards pledged via deck_assignments)
#   - 'deconstructed' : a deck torn down for parts (recipe kept, cards loose)
# The V11 Python hook backfills precon_state from is_deconstructed (0→built,
# 1→deconstructed); no 'pool' rows ever existed pre-migration, and pool was
# retired before any were written, so no data migration was needed. The old
# is_deconstructed column was left in place as a deprecated dead column through
# V18 and DROPPED in V19 (SQLite ≥3.35 ALTER TABLE DROP COLUMN); precon_state is
# the source of truth.
SCHEMA_V11 = """
ALTER TABLE decks ADD COLUMN precon_state TEXT NOT NULL DEFAULT 'built';
CREATE INDEX IF NOT EXISTS decks_precon_state_idx ON decks (source_precon_file_name, precon_state);
"""


# V12: a sealed-product WATCHLIST ("earmarks"). Two tables so the same product
# on multiple storefronts collates to one product identity:
#   - earmarked_products : one row per MTGJSON sealed-product identity
#                          (set_code + product_name, uuid when known). Carries
#                          only high-level facts pulled from mtgjson.sealed_products.
#   - earmark_links      : one row per storefront URL, joined to a product. Stores
#                          the NON-DERIVABLE facts only — the store URL and a
#                          snapshot of the asking price + when it was captured.
# Market/intrinsic value is deliberately NOT stored here: it's recomputed live by
# scripts/review_earmarks.py via the sealed engine (DRY — one source of price
# truth). asking_price is the whole point of an earmark and can't be derived, so
# it (plus captured_at as a staleness signal) is what we persist.
SCHEMA_V12 = """
CREATE TABLE IF NOT EXISTS earmarked_products (
    product_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    set_code      TEXT NOT NULL,
    product_uuid  TEXT,
    product_name  TEXT NOT NULL,
    category      TEXT,
    subtype       TEXT,
    release_date  TEXT,
    card_count    INTEGER,
    notes         TEXT,
    earmarked_at  TEXT NOT NULL,
    UNIQUE (set_code, product_name)
);
CREATE INDEX IF NOT EXISTS earmarked_products_set_idx ON earmarked_products (set_code);

CREATE TABLE IF NOT EXISTS earmark_links (
    link_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id    INTEGER NOT NULL,
    store_url     TEXT NOT NULL UNIQUE,
    store_name    TEXT,
    asking_price  REAL,
    currency      TEXT NOT NULL DEFAULT 'USD',
    captured_at   TEXT NOT NULL,
    notes         TEXT,
    FOREIGN KEY (product_id) REFERENCES earmarked_products (product_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS earmark_links_product_idx ON earmark_links (product_id);
"""


# V13: index cards.oracle_id — the "mechanically-unique card" key. The functional-
# completeness metric (missing.functional_missing) groups printings by oracle_id
# (own ≥1 printing of every mechanically-unique card) and joins inventory→cards on
# it; without an index those are full scans. Re-derivable table, always-safe op.
SCHEMA_V13 = """
CREATE INDEX IF NOT EXISTS cards_oracle_idx ON cards (oracle_id);
"""

# V14: add 'token' to deck_cards.board CHECK so precon token cards (the MTGJSON
# `tokens` board) can ride the deck recipe. SQLite can't alter a CHECK in place,
# so rebuild the table (copy-rebuild dance). Safe: no other table FK-references
# deck_cards (deck_assignments references decks), so DROP has no cascade; the
# table's own outbound FKs are re-declared verbatim. Both indexes recreated.
SCHEMA_V14 = """
CREATE TABLE deck_cards__new (
    deck_id       INTEGER NOT NULL,
    scryfall_id   TEXT NOT NULL,
    board         TEXT NOT NULL CHECK (board IN ('main','side','commander','companion','maybe','token')),
    finish        TEXT NOT NULL CHECK (finish IN ('nonfoil','foil','either')),
    count         INTEGER NOT NULL CHECK (count > 0),
    PRIMARY KEY (deck_id, scryfall_id, board, finish),
    FOREIGN KEY (deck_id) REFERENCES decks(deck_id) ON DELETE CASCADE,
    FOREIGN KEY (scryfall_id) REFERENCES cards(scryfall_id)
);
INSERT INTO deck_cards__new (deck_id, scryfall_id, board, finish, count)
    SELECT deck_id, scryfall_id, board, finish, count FROM deck_cards;
DROP TABLE deck_cards;
ALTER TABLE deck_cards__new RENAME TO deck_cards;
CREATE INDEX IF NOT EXISTS deck_cards_deck_idx ON deck_cards (deck_id);
CREATE INDEX IF NOT EXISTS deck_cards_scryfall_idx ON deck_cards (scryfall_id);
"""

# V15: re-derive cards.is_token for rows synced before the V14 broadening (which
# added double_faced_token/emblem to the token classification but only at
# sync-time), and move any pre-V14 precon tokens still mis-filed on the 'main'
# board to the 'token' board. Both are DATA fixes, done in the _run_v15 python
# hook (they need util.TOKEN_LAYOUTS + the decks helper); the SQL body is empty.
SCHEMA_V15 = ""


# V16: card fields needed for deck-legality validation + Commander-bracket
# classification. All three are pulled from the Scryfall card JSON but were
# previously discarded by ``_card_row``. Always-safe ADD COLUMNs; populated on
# the next ``mm set sync`` (re-sync required — pre-V16 rows read legalities=NULL
# / game_changer=0, so legality/bracket code emits a freshness warning when a
# referenced card's ``legalities IS NULL``). Re-derivable (``cards`` is rebuilt
# by sync), so no data migration.
#   - legalities   : JSON obj {format: legal|not_legal|banned|restricted}. Answers
#                    per-format legality (incl. vintage 'restricted' → max 1) for
#                    every format in one field.
#   - keywords     : JSON array of keyword abilities (e.g. 'Companion', 'Partner').
#   - game_changer : Scryfall's boolean flag mirroring the official Commander
#                    "Game Changers" list (the bracket-3+ gate). Named to match
#                    the Scryfall field 1:1 (a deliberate exception to the
#                    is_/has_ boolean convention — see docs/data-model.md).
SCHEMA_V16 = """
ALTER TABLE cards ADD COLUMN legalities   TEXT;   -- JSON {format: legal|not_legal|banned|restricted}
ALTER TABLE cards ADD COLUMN keywords     TEXT;   -- JSON array
ALTER TABLE cards ADD COLUMN game_changer INTEGER NOT NULL DEFAULT 0;
CREATE INDEX IF NOT EXISTS cards_game_changer_idx ON cards (game_changer);
"""


# V17: deck VERSIONING via a Slowly Changing Dimension Type 2 table. A deck's
# card composition changes over time (brewing → tuning → rebrewing); we keep
# EVERY version as an immutable snapshot so any two can be diffed. The `decks`
# row is the durable logical identity (stable slug across all versions); each
# `deck_versions` row is one version of that deck, and (after V18) `deck_cards`
# hangs off `deck_version_id`.
#   - status ('brew'/'tuned') : per-version composition-lifecycle confidence
#     label. Finalizing (brew→tuned) runs legality+bracket validation and
#     records the report on the row (warn-only; never blocks).
#   - is_current + effective_from/effective_to : SCD-2 dating. Exactly one
#     current version per deck (effective_to IS NULL). `decks.current_version_id`
#     is the fast pointer every read path resolves through.
#   - legality_report / suggested_bracket / bracket_detail : derived, warn-only
#     metadata written at finalize time (NULL until then).
# The PHYSICAL-state axis (built/deconstructed) needs no new column — it reuses
# the existing deck-level `decks.precon_state` (generalized from precon-only to
# all decks) and, per design, stays deck-level (assignments reconcile against the
# deck's CURRENT version). The V17 Python hook creates a v1 'tuned' current
# version for every existing deck and points `decks.current_version_id` at it.
SCHEMA_V17 = """
CREATE TABLE IF NOT EXISTS deck_versions (
    deck_version_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    deck_id           INTEGER NOT NULL,
    version_number    INTEGER NOT NULL,
    status            TEXT NOT NULL DEFAULT 'brew' CHECK (status IN ('brew','tuned')),
    is_current        INTEGER NOT NULL DEFAULT 1,
    effective_from    TEXT NOT NULL,
    effective_to      TEXT,                 -- NULL = current version
    change_reason     TEXT,
    legality_report   TEXT,                 -- JSON; NULL until finalized
    suggested_bracket INTEGER,              -- 1..5; NULL until finalized / non-commander
    bracket_detail    TEXT,                 -- JSON; NULL until finalized
    created_at        TEXT NOT NULL,
    FOREIGN KEY (deck_id) REFERENCES decks(deck_id) ON DELETE CASCADE,
    UNIQUE (deck_id, version_number)
);
CREATE INDEX IF NOT EXISTS deck_versions_deck_idx    ON deck_versions (deck_id);
CREATE INDEX IF NOT EXISTS deck_versions_current_idx ON deck_versions (deck_id, is_current);
ALTER TABLE decks ADD COLUMN current_version_id INTEGER REFERENCES deck_versions(deck_version_id);
"""


# V18: version-scope `deck_cards`. Composition now belongs to a VERSION, not a
# deck: the `deck_id` column is replaced by `deck_version_id`. SQLite can't drop
# a column / change a PK in place, so rebuild the table (copy-rebuild dance, as
# V14 did for the board CHECK). The INSERT...SELECT re-homes every existing row
# onto its deck's v1 version (created by the V17 hook) via a join on
# (deck_id, version_number=1) — so V17 MUST precede V18 (guaranteed by list
# order + the UNIQUE(deck_id, version_number) constraint). Safe: no other table
# FK-references deck_cards (deck_assignments references `decks`, not `deck_cards`,
# and is therefore untouched by this rebuild); the table's own outbound FKs are
# re-declared (scryfall_id kept; deck_id→deck_version_id). Both non-PK indexes
# recreated (the old deck_cards_deck_idx is replaced by deck_cards_version_idx).
SCHEMA_V18 = """
CREATE TABLE deck_cards__new (
    deck_version_id INTEGER NOT NULL,
    scryfall_id     TEXT NOT NULL,
    board           TEXT NOT NULL CHECK (board IN ('main','side','commander','companion','maybe','token')),
    finish          TEXT NOT NULL CHECK (finish IN ('nonfoil','foil','either')),
    count           INTEGER NOT NULL CHECK (count > 0),
    PRIMARY KEY (deck_version_id, scryfall_id, board, finish),
    FOREIGN KEY (deck_version_id) REFERENCES deck_versions(deck_version_id) ON DELETE CASCADE,
    FOREIGN KEY (scryfall_id) REFERENCES cards(scryfall_id)
);
INSERT INTO deck_cards__new (deck_version_id, scryfall_id, board, finish, count)
    SELECT dv.deck_version_id, dc.scryfall_id, dc.board, dc.finish, dc.count
    FROM deck_cards dc
    JOIN deck_versions dv ON dv.deck_id = dc.deck_id AND dv.version_number = 1;
DROP TABLE deck_cards;
ALTER TABLE deck_cards__new RENAME TO deck_cards;
CREATE INDEX IF NOT EXISTS deck_cards_version_idx  ON deck_cards (deck_version_id);
CREATE INDEX IF NOT EXISTS deck_cards_scryfall_idx ON deck_cards (scryfall_id);
"""


# V19: provenance ledger. Two goals in one migration.
#
# (1) SUBSUME ingest_log into a universal star schema:
#     - ingest_events  (dimension): ONE row per ingest INSTANCE, for EVERY write
#       path (checklist/precon/intake/adhoc/import-block/deck-assign/…), not just
#       the 4 that ingest_log covered. Carries ingest_log's file-ingest columns
#       (mode/sha/rows_*) so nothing is lost.
#     - inventory_events (fact): append-only SIGNED deltas. inventory.quantity
#       becomes the deterministic projection SUM(delta) GROUP BY (scryfall_id,
#       finish). The ledger is ground truth; inventory is a rebuildable cache.
#   The 247 existing ingest_log rows are COPIED FORWARD (not dropped) into
#   ingest_events, deriving `method` from the label prefix, before ingest_log is
#   dropped — a data-preserving copy-rebuild (cf. V14/V18). The carried rows get
#   NO inventory_events here; their per-card deltas are reconstructed by the
#   one-off scripts/backfill_provenance.py from the archived checklist files.
#
# (2) DROP the dead decks.is_deconstructed column (deprecated by precon_state
#     since V11; zero readers outside this file). SQLite ≥3.35 supports ALTER
#     TABLE DROP COLUMN directly — used here INSTEAD of a decks table rebuild,
#     because rebuilding `decks` would cascade-delete deck_versions/
#     deck_assignments via their ON DELETE CASCADE FKs. DROP COLUMN is in-place
#     and touches no other table.
#
# Pure-additive otherwise; no Python hook (kept dependency-light — the historical
# backfill lives in scripts/backfill_provenance.py, which needs openpyxl/mtgjson).
SCHEMA_V19 = """
CREATE TABLE IF NOT EXISTS ingest_events (
    ingest_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    at            TEXT NOT NULL,                    -- ISO UTC
    method        TEXT NOT NULL CHECK (method IN (
                    'checklist','precon','intake','adhoc','import-block',
                    'deck-assign','deck-unassign','migration-backfill',
                    'unattributed-backfill')),
    label         TEXT,                             -- 'set:fin', 'deck:atraxa', …
    source_path   TEXT,                             -- nullable (adhoc/intake have none)
    archived_path TEXT,                             -- carried from ingest_log
    source_sha256 TEXT,                             -- = old ingest_log.file_sha256
    mode          TEXT,                             -- 'replace'|'additive'|NULL
    rows_added    INTEGER NOT NULL DEFAULT 0,
    rows_updated  INTEGER NOT NULL DEFAULT 0,
    rows_zeroed   INTEGER NOT NULL DEFAULT 0,
    status        TEXT NOT NULL DEFAULT 'success'
                    CHECK (status IN ('success','failed','backfill')),
    error         TEXT,
    notes         TEXT
);
CREATE INDEX IF NOT EXISTS ingest_events_method_idx ON ingest_events (method);
CREATE INDEX IF NOT EXISTS ingest_events_at_idx     ON ingest_events (at);
CREATE INDEX IF NOT EXISTS ingest_events_sha_idx    ON ingest_events (source_sha256);

CREATE TABLE IF NOT EXISTS inventory_events (
    event_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ingest_id     INTEGER NOT NULL,
    scryfall_id   TEXT NOT NULL,
    finish        TEXT NOT NULL CHECK (finish IN ('nonfoil','foil')),
    delta         INTEGER NOT NULL CHECK (delta <> 0),   -- signed: +N add, -N remove
    at            TEXT NOT NULL,
    FOREIGN KEY (ingest_id)   REFERENCES ingest_events(ingest_id),
    FOREIGN KEY (scryfall_id) REFERENCES cards(scryfall_id)
);
CREATE INDEX IF NOT EXISTS inventory_events_ingest_idx ON inventory_events (ingest_id);
CREATE INDEX IF NOT EXISTS inventory_events_card_idx   ON inventory_events (scryfall_id, finish);

-- Copy the 247 ingest_log rows forward, deriving `method` from the label prefix.
-- ORDER BY id so ingest_id ordering follows original chronology.
INSERT INTO ingest_events
    (at, method, label, source_path, archived_path, source_sha256,
     mode, rows_added, rows_updated, rows_zeroed, status, error)
SELECT
    at,
    CASE
        WHEN label LIKE 'deck-assigned:%'   THEN 'deck-assign'
        WHEN label LIKE 'deck-unassigned:%' THEN 'deck-unassign'
        WHEN label LIKE 'set:%'             THEN 'checklist'
        WHEN label LIKE 'jumpstart:%'       THEN 'precon'
        WHEN label LIKE 'precon:%'          THEN 'precon'
        WHEN label LIKE 'global_precons:%'  THEN 'precon'
        ELSE 'checklist'
    END,
    label, source_path, archived_path, file_sha256,
    mode, rows_added, rows_updated, rows_zeroed, status, error
FROM ingest_log
ORDER BY id;

DROP TABLE ingest_log;

ALTER TABLE decks DROP COLUMN is_deconstructed;
"""


# V20: a "not-owned" product registry for the pool true-up. When a product's
# cards OVERLAP something the user owns (an LTR jumpstart deck borrowing cards
# from an LTR starter kit the user actually owns; a TLE jumpstart "(2)" variant
# borrowing from the "(1)" the user owns), card-overlap matching falsely claims
# it. Only the user knows they never opened it — so they record it ONCE here and
# `mm deck trueup` skips it on every future run (the mirror of how an
# already-registered deck is skipped). Keyed by MTGJSON fileName. Pure additive.
SCHEMA_V20 = """
CREATE TABLE IF NOT EXISTS excluded_products (
    file_name     TEXT PRIMARY KEY,   -- MTGJSON deck fileName, e.g. Marauders1_LTR
    name          TEXT,               -- display name at exclude time (informational)
    reason        TEXT,               -- optional user note / the pattern that added it
    excluded_at   TEXT NOT NULL
);
"""


# V21: drop the V20 "not-owned" registry. It encoded a NEGATIVE assertion
# ("I don't own product X") that goes stale the moment the user buys it. The
# pool true-up was reworked to match candidate products against the
# unattributed-backfill LEDGER BALANCE (copy-accounting: a card already
# attributed to a product you own has 0 balance, so overlapping products can't
# falsely claim it) — which handles the LTR-jumpstart / TLE-(2) false positives
# automatically and self-correctingly. The registry is now redundant. Safe to
# DROP: brand-new in V20, not precious, not referenced by any FK.
SCHEMA_V21 = """
DROP TABLE IF EXISTS excluded_products;
"""


# V22: record a deck's AUTHOR — the original creator/owner as reported by the
# source it was imported from (Moxfield ``createdByUser.userName``, Archidekt
# ``owner.username``). NULL for hand-built decks, precons (the "author" is WotC,
# not meaningful here), and MTGGoldfish text imports (the download carries no
# author). Informational provenance; no FK, no behavior keys off it.
SCHEMA_V22 = """
ALTER TABLE decks ADD COLUMN author TEXT;
"""


# V23: EDHREC community-signal cache. EDHREC has no official API; its Next.js
# front-end fetches name-keyed JSON from json.edhrec.com/pages/… (no scryfall/
# oracle id anywhere on EDHREC — the join key is the sanitized card name). These
# tables are a REBUILDABLE CACHE over that source (re-fetchable any time), so they
# are NOT precious like inventory_events.
#
#   edhrec_pages           raw snapshot, one row per fetched page — the source of
#                          truth from which the normalized tables are re-derivable
#                          (so a later migration can normalize new metrics without
#                          re-hitting EDHREC). page_type ∈ commander|card|top|commanders.
#   edhrec_commander_cards workflow A: for a commander, the cards its decks run
#                          (one row per (commander, card, list_tag)). synergy is
#                          the commander-page relevance metric.
#   edhrec_card_commanders workflow B: for a card, the commanders that run it in
#                          the 99. lift is the card-page relevance metric.
#   edhrec_rankings        workflow C: general rankings — top commanders, top
#                          cards, saltiest cards. scope ∈ commanders|cards|salt.
#
# oracle_id columns are the join back to cards (V13 cards_oracle_idx); NULL when a
# name can't be resolved locally or via the lazy Scryfall by-name fill.
SCHEMA_V23 = """
CREATE TABLE IF NOT EXISTS edhrec_pages (
    slug        TEXT NOT NULL,
    page_type   TEXT NOT NULL CHECK (page_type IN ('commander','card','top','commanders')),
    timeframe   TEXT NOT NULL DEFAULT '',      -- rankings only; '' otherwise (part of PK)
    json        TEXT NOT NULL,                 -- full raw page body
    http_status INTEGER,
    fetched_at  TEXT NOT NULL,                 -- ISO UTC
    PRIMARY KEY (page_type, slug, timeframe)
);

CREATE TABLE IF NOT EXISTS edhrec_commander_cards (
    commander_oracle_id TEXT,                  -- resolved; NULL if unresolvable
    commander_slug      TEXT NOT NULL,
    commander_name      TEXT NOT NULL,
    card_oracle_id      TEXT,
    card_slug           TEXT NOT NULL,
    card_name           TEXT NOT NULL,
    list_tag            TEXT NOT NULL,         -- topcards|highsynergycards|creatures|lands|…
    num_decks           INTEGER,
    potential_decks     INTEGER,
    inclusion_pct       REAL,                  -- derived: num_decks/potential_decks
    synergy             REAL,
    trend_zscore        REAL,
    fetched_at          TEXT NOT NULL,
    PRIMARY KEY (commander_slug, card_slug, list_tag)
);

CREATE TABLE IF NOT EXISTS edhrec_card_commanders (
    card_oracle_id      TEXT,
    card_slug           TEXT NOT NULL,
    card_name           TEXT NOT NULL,
    commander_oracle_id TEXT,
    commander_slug      TEXT NOT NULL,
    commander_name      TEXT NOT NULL,
    list_tag            TEXT NOT NULL,         -- topcommanders|newcommanders
    num_decks           INTEGER,
    potential_decks     INTEGER,
    inclusion_pct       REAL,
    lift                REAL,                  -- card-page relevance metric
    fetched_at          TEXT NOT NULL,
    PRIMARY KEY (card_slug, commander_slug, list_tag)
);

CREATE TABLE IF NOT EXISTS edhrec_rankings (
    scope            TEXT NOT NULL CHECK (scope IN ('commanders','cards','salt')),
    timeframe        TEXT NOT NULL,            -- 'week' | 'all' | …
    entity_oracle_id TEXT,
    entity_slug      TEXT NOT NULL,
    entity_name      TEXT NOT NULL,
    rank             INTEGER,
    num_decks        INTEGER,
    salt             REAL,
    trend_zscore     REAL,
    fetched_at       TEXT NOT NULL,
    PRIMARY KEY (scope, timeframe, entity_slug)
);

CREATE INDEX IF NOT EXISTS edhrec_cmd_cards_cmd_idx  ON edhrec_commander_cards (commander_oracle_id);
CREATE INDEX IF NOT EXISTS edhrec_cmd_cards_card_idx ON edhrec_commander_cards (card_oracle_id);
CREATE INDEX IF NOT EXISTS edhrec_card_cmds_card_idx ON edhrec_card_commanders (card_oracle_id);
CREATE INDEX IF NOT EXISTS edhrec_rank_scope_idx     ON edhrec_rankings (scope, timeframe, rank);
"""


# V24: FILTERED commander rankings. EDHREC serves commander rankings narrowed by
# color identity (`commanders/<color-slug>`), tag/creature-type (`tags/<slug>`),
# and set (`sets/<code>`). The `filter` column keys each filtered ranking as a
# distinct row-set: '' (unfiltered, the V23 default), 'color:mono-red',
# 'tag:goblins', 'set:fin'. edhrec_rankings is a REBUILDABLE cache (re-fetchable),
# NOT precious — but a PK change still needs the copy-rebuild dance (SQLite can't
# alter a PK in place). Existing rows carry forward with filter=''.
SCHEMA_V24 = """
CREATE TABLE edhrec_rankings__new (
    scope            TEXT NOT NULL CHECK (scope IN ('commanders','cards','salt')),
    timeframe        TEXT NOT NULL,
    filter           TEXT NOT NULL DEFAULT '',   -- '' | 'color:…' | 'tag:…' | 'set:…'
    entity_oracle_id TEXT,
    entity_slug      TEXT NOT NULL,
    entity_name      TEXT NOT NULL,
    rank             INTEGER,
    num_decks        INTEGER,
    salt             REAL,
    trend_zscore     REAL,
    fetched_at       TEXT NOT NULL,
    PRIMARY KEY (scope, timeframe, filter, entity_slug)
);

INSERT INTO edhrec_rankings__new
    (scope, timeframe, filter, entity_oracle_id, entity_slug, entity_name,
     rank, num_decks, salt, trend_zscore, fetched_at)
SELECT
    scope, timeframe, '', entity_oracle_id, entity_slug, entity_name,
    rank, num_decks, salt, trend_zscore, fetched_at
FROM edhrec_rankings;

DROP TABLE edhrec_rankings;
ALTER TABLE edhrec_rankings__new RENAME TO edhrec_rankings;

CREATE INDEX IF NOT EXISTS edhrec_rank_scope_idx
    ON edhrec_rankings (scope, timeframe, filter, rank);
"""


# V25: deck import provenance + re-pull dedup. `source` is the external builder a
# deck was imported from (moxfield|archidekt|mtggoldfish|manabox|scryfall|mythichub|moxgate|mtgmaster; NULL for
# hand-built/precon decks); `source_deck_id` is that source's native deck id
# (Moxfield publicId, Archidekt/Scryfall id, ManaBox base64url). Together they key
# a deck to its upstream so a re-pull is DETECTED (refused without --force, which
# then replaces cards rather than double-counting) instead of silently summing.
# NULL for pre-V25 imports — dedup simply won't fire for them (the source id isn't
# recoverable for past pulls).
SCHEMA_V25 = """
ALTER TABLE decks ADD COLUMN source TEXT;
ALTER TABLE decks ADD COLUMN source_deck_id TEXT;
CREATE INDEX IF NOT EXISTS decks_source_idx ON decks (source, source_deck_id);
"""


# V26: widen the ingest_events.method CHECK to admit the two collection-sync
# provenance methods ('collection-import' / 'collection-export'), so a collection
# CSV import routes through the SAME V19 ledger seam as every other write path
# (open_ingest_event → inventory_add/inventory_set) with its own distinct method
# tag. SQLite cannot ALTER a CHECK in place, so this is the copy-rebuild dance on
# the PRECIOUS ingest_events table (db.py's own convention; cf. V14/V18/V24):
#   - recreate the table with the widened CHECK (all other columns verbatim),
#   - copy EVERY row forward preserving ingest_id (the AUTOINCREMENT PK that
#     inventory_events.ingest_id FKs to — the copy lists every column so the
#     rehearse-migration row-hash is byte-identical and the FK stays intact),
#   - drop + rename, then recreate the three indexes V19 defined.
# inventory_events is untouched: its FK targets ingest_events(ingest_id), and
# preserving the PK values keeps every delta bound to its event. Pure CHECK
# widening — no data shape change.
#
# Because ingest_events is an FK TARGET, the DROP+RENAME must run with FK
# enforcement OFF — _ensure_schema special-cases this via _FK_OFF_MIGRATIONS
# (toggles the PRAGMA around the executescript and runs foreign_key_check after).
SCHEMA_V26 = """
CREATE TABLE ingest_events__new (
    ingest_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    at            TEXT NOT NULL,
    method        TEXT NOT NULL CHECK (method IN (
                    'checklist','precon','intake','adhoc','import-block',
                    'deck-assign','deck-unassign','migration-backfill',
                    'unattributed-backfill','collection-import','collection-export')),
    label         TEXT,
    source_path   TEXT,
    archived_path TEXT,
    source_sha256 TEXT,
    mode          TEXT,
    rows_added    INTEGER NOT NULL DEFAULT 0,
    rows_updated  INTEGER NOT NULL DEFAULT 0,
    rows_zeroed   INTEGER NOT NULL DEFAULT 0,
    status        TEXT NOT NULL DEFAULT 'success'
                    CHECK (status IN ('success','failed','backfill')),
    error         TEXT,
    notes         TEXT
);

INSERT INTO ingest_events__new
    (ingest_id, at, method, label, source_path, archived_path, source_sha256,
     mode, rows_added, rows_updated, rows_zeroed, status, error, notes)
SELECT
    ingest_id, at, method, label, source_path, archived_path, source_sha256,
    mode, rows_added, rows_updated, rows_zeroed, status, error, notes
FROM ingest_events;

DROP TABLE ingest_events;
ALTER TABLE ingest_events__new RENAME TO ingest_events;

CREATE INDEX IF NOT EXISTS ingest_events_method_idx ON ingest_events (method);
CREATE INDEX IF NOT EXISTS ingest_events_at_idx     ON ingest_events (at);
CREATE INDEX IF NOT EXISTS ingest_events_sha_idx    ON ingest_events (source_sha256);
"""

# V27 — per-printing release date. Scryfall's card payload carries
# ``released_at`` (a printing's own date — promos can differ from their set), and
# chronology is needed offline to pick a card's "chronologically-first standard
# printing" (sets.standard_printing_by_oracle). Populated by the projection on
# every sync; pre-V27 rows are NULL until re-synced or filled from set-level dates
# via sets.backfill_released_at (one cached /sets call). Re-derivable column.
SCHEMA_V27 = """
ALTER TABLE cards ADD COLUMN released_at TEXT;
CREATE INDEX IF NOT EXISTS cards_oracle_released_idx ON cards (oracle_id, released_at);
"""


# V28 — Scryfall Tagger oracle (function) tags, from Scryfall's OFFICIAL
# ``oracle_tags`` bulk file (GET /bulk-data → data.scryfall.io; never the tagger
# site / GraphQL). A REBUILDABLE cache — `mm scryfall tags sync` re-downloads and
# fully re-derives both tables (scryfall_tags.sync). Keyed on the tag UUID, not
# the slug: Tagger slugs/labels can be renamed.
#   scryfall_tags      one row per tag; parent_ids/child_ids are JSON arrays of
#                      tag UUIDs (the hierarchy, e.g. mana-rock ⊂ ramp).
#   card_oracle_tags   one row per (oracle_id, tag) tagging + Tagger's weight
#                      (very_strong | strong | median | weak).
SCHEMA_V28 = """
CREATE TABLE IF NOT EXISTS scryfall_tags (
    id          TEXT PRIMARY KEY,
    slug        TEXT NOT NULL,
    label       TEXT,
    type        TEXT NOT NULL DEFAULT 'oracle',
    parent_ids  TEXT NOT NULL DEFAULT '[]',
    child_ids   TEXT NOT NULL DEFAULT '[]',
    updated_at  TEXT
);
CREATE INDEX IF NOT EXISTS scryfall_tags_slug_idx ON scryfall_tags (slug);

CREATE TABLE IF NOT EXISTS card_oracle_tags (
    oracle_id   TEXT NOT NULL,
    tag_id      TEXT NOT NULL,
    weight      TEXT,
    PRIMARY KEY (oracle_id, tag_id)
);
CREATE INDEX IF NOT EXISTS card_oracle_tags_tag_idx ON card_oracle_tags (tag_id);
"""

SCHEMA_V29 = """
ALTER TABLE decks ADD COLUMN kind TEXT NOT NULL DEFAULT 'deck' CHECK (kind IN ('deck','pool'));
ALTER TABLE decks ADD COLUMN kind_source TEXT;
CREATE INDEX IF NOT EXISTS decks_kind_idx ON decks (kind);
"""

# V30 — art tags + printing → illustration link. Scryfall's OFFICIAL ``art_tags``
# bulk file shares the oracle_tags format but its taggings key on
# ``illustration_id`` (one piece of artwork, shared by every printing that reuses
# it), so ``cards`` gains a nullable ``illustration_id`` (projected on sync,
# filled for old rows by scryfall_art.backfill_illustration_ids — re-derivable).
# Art tags share the ``scryfall_tags`` hierarchy table, discriminated by ``type``
# ('oracle' | 'illustration'); existing rows are explicitly marked 'oracle'.
#   illustration_art_tags   one row per (illustration_id, tag) + Tagger weight;
#                           rebuilt by `mm scryfall tags sync --kind art`.
SCHEMA_V30 = """
ALTER TABLE cards ADD COLUMN illustration_id TEXT;
CREATE INDEX IF NOT EXISTS cards_illustration_idx ON cards (illustration_id);
UPDATE scryfall_tags SET type = 'oracle';
CREATE TABLE IF NOT EXISTS illustration_art_tags (
    illustration_id TEXT NOT NULL,
    tag_id          TEXT NOT NULL,
    weight          TEXT,
    PRIMARY KEY (illustration_id, tag_id)
);
CREATE INDEX IF NOT EXISTS illustration_art_tags_tag_idx ON illustration_art_tags (tag_id);
"""

# V31 — single-card earmarks. ``earmarked_products`` gains a ``kind``
# discriminator ('sealed' | 'single') so one printing can be watched next to
# sealed product. Sealed rows keep UNIQUE(set_code, product_name); a single is
# keyed by (set_code, collector_number, finish) via a PARTIAL unique index, and
# carries its ``scryfall_id`` for exact-finish pricing. Existing rows become
# 'sealed' through the column DEFAULT, so there is no backfill. As before,
# market value is never stored — only the non-derivable asking-price snapshot.
SCHEMA_V31 = """
ALTER TABLE earmarked_products ADD COLUMN kind TEXT NOT NULL DEFAULT 'sealed' CHECK (kind IN ('sealed','single'));
ALTER TABLE earmarked_products ADD COLUMN scryfall_id TEXT;
ALTER TABLE earmarked_products ADD COLUMN collector_number TEXT;
ALTER TABLE earmarked_products ADD COLUMN finish TEXT CHECK (finish IS NULL OR finish IN ('nonfoil','foil'));
CREATE UNIQUE INDEX IF NOT EXISTS earmarked_products_single_uq
    ON earmarked_products (set_code, collector_number, finish) WHERE kind = 'single';
"""

# V32: a price history for every earmarked storefront link — one row per price
# observation (the earmark's asking-price snapshot, or a Deals read). Additive;
# seeded from each link's existing asking_price/captured_at so the history starts
# where the earmark did. Rows go away with their link (ON DELETE CASCADE).
SCHEMA_V32 = """
CREATE TABLE IF NOT EXISTS earmark_prices (
    price_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    link_id    INTEGER NOT NULL,
    price      REAL,
    currency   TEXT NOT NULL DEFAULT 'USD',
    available  INTEGER,
    read_at    TEXT NOT NULL,
    source     TEXT NOT NULL DEFAULT 'read' CHECK (source IN ('snapshot', 'read')),
    FOREIGN KEY (link_id) REFERENCES earmark_links (link_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS earmark_prices_link_idx ON earmark_prices (link_id, read_at);
-- Idempotent: concurrent first connections can each run this script before the
-- version bump lands, so seed only links that have no history yet.
INSERT INTO earmark_prices (link_id, price, currency, available, read_at, source)
    SELECT l.link_id, l.asking_price, l.currency, NULL, l.captured_at, 'snapshot'
    FROM earmark_links l
    WHERE l.asking_price IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM earmark_prices p WHERE p.link_id = l.link_id);
"""

# V33: a price target per watched (earmarked) product — either a price ('price',
# USD) or a percentage under its market price ('pct_under', 0–100). User data;
# "newly met" is derived by comparing reads, so nothing else is stored.
SCHEMA_V33 = """
CREATE TABLE IF NOT EXISTS earmark_targets (
    product_id INTEGER PRIMARY KEY REFERENCES earmarked_products (product_id) ON DELETE CASCADE,
    mode       TEXT NOT NULL CHECK (mode IN ('price', 'pct_under')),
    value      REAL NOT NULL CHECK (value > 0 AND (mode = 'price' OR value < 100)),
    set_at     TEXT NOT NULL
);
"""

# V34: purchases — store orders read by the browser companion (Mana Pool, TCGplayer,
# Card Kingdom), with what you paid. Two parts, in this order:
#   1. widen ingest_events.method with 'purchase' — the same copy-rebuild as V26
#      (FK-off migration: every column copied verbatim, ingest_id preserved, the
#      three indexes recreated). One 'purchase' event per applied order, dated at
#      the order date: adds are +deltas, matches to copies you already owned are
#      net-zero re-attribution (ingest.reattribute, the seam trueup uses).
#   2. the purchase tables (created AFTER the rebuild so their FK targets the
#      rebuilt ingest_events). `purchases` is one row per store order (deduped by
#      store + order id); `purchase_lines` one row per order line with the unit
#      price paid and how many copies were matched to owned copies / added new.
#      scryfall_id carries no FK (cards is a rebuildable cache; printings are
#      upserted lazily) — same as inventory_events. Both tables are PRECIOUS.
SCHEMA_V34 = """
CREATE TABLE ingest_events__new (
    ingest_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    at            TEXT NOT NULL,
    method        TEXT NOT NULL CHECK (method IN (
                    'checklist','precon','intake','adhoc','import-block',
                    'deck-assign','deck-unassign','migration-backfill',
                    'unattributed-backfill','collection-import','collection-export',
                    'purchase')),
    label         TEXT,
    source_path   TEXT,
    archived_path TEXT,
    source_sha256 TEXT,
    mode          TEXT,
    rows_added    INTEGER NOT NULL DEFAULT 0,
    rows_updated  INTEGER NOT NULL DEFAULT 0,
    rows_zeroed   INTEGER NOT NULL DEFAULT 0,
    status        TEXT NOT NULL DEFAULT 'success'
                    CHECK (status IN ('success','failed','backfill')),
    error         TEXT,
    notes         TEXT
);

INSERT INTO ingest_events__new
    (ingest_id, at, method, label, source_path, archived_path, source_sha256,
     mode, rows_added, rows_updated, rows_zeroed, status, error, notes)
SELECT
    ingest_id, at, method, label, source_path, archived_path, source_sha256,
    mode, rows_added, rows_updated, rows_zeroed, status, error, notes
FROM ingest_events;

DROP TABLE ingest_events;
ALTER TABLE ingest_events__new RENAME TO ingest_events;

CREATE INDEX IF NOT EXISTS ingest_events_method_idx ON ingest_events (method);
CREATE INDEX IF NOT EXISTS ingest_events_at_idx     ON ingest_events (at);
CREATE INDEX IF NOT EXISTS ingest_events_sha_idx    ON ingest_events (source_sha256);

CREATE TABLE IF NOT EXISTS purchases (
    purchase_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    store           TEXT NOT NULL CHECK (store IN ('manapool','tcgplayer','cardkingdom')),
    store_order_id  TEXT NOT NULL,
    ordered_at      TEXT NOT NULL,
    currency        TEXT NOT NULL DEFAULT 'USD',
    subtotal_cents  INTEGER,
    shipping_cents  INTEGER,
    tax_cents       INTEGER,
    fees_cents      INTEGER,
    credit_cents    INTEGER,
    total_cents     INTEGER,
    read_at         TEXT NOT NULL,
    ingest_id       INTEGER REFERENCES ingest_events (ingest_id),
    UNIQUE (store, store_order_id)
);
CREATE INDEX IF NOT EXISTS purchases_ingest_idx ON purchases (ingest_id);

CREATE TABLE IF NOT EXISTS purchase_lines (
    line_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    purchase_id      INTEGER NOT NULL REFERENCES purchases (purchase_id) ON DELETE CASCADE,
    line_no          INTEGER NOT NULL,
    kind             TEXT NOT NULL DEFAULT 'single' CHECK (kind IN ('single','sealed','other')),
    name             TEXT NOT NULL,
    set_name         TEXT,
    condition        TEXT,
    finish           TEXT NOT NULL CHECK (finish IN ('nonfoil','foil')),
    scryfall_id      TEXT,
    quantity         INTEGER NOT NULL CHECK (quantity > 0),
    unit_price_cents INTEGER,
    matched          INTEGER NOT NULL DEFAULT 0 CHECK (matched >= 0),
    added            INTEGER NOT NULL DEFAULT 0 CHECK (added >= 0),
    CHECK (matched + added <= quantity),
    UNIQUE (purchase_id, line_no)
);
CREATE INDEX IF NOT EXISTS purchase_lines_card_idx ON purchase_lines (scryfall_id, finish);
"""

# V35: revert one import. A revert never deletes history — it appends ONE
# compensating 'revert' event (ingest.revert_event) whose deltas are the exact
# negative of the reverted event's, and that points back at it:
#   1. ingest_events rebuilt (the V26/V34 copy-rebuild, FK-off: every column
#      copied verbatim, ingest_id preserved, the three indexes recreated) to
#      widen method with 'revert' and add ``reverts_ingest_id`` (NULL for every
#      existing row) + a partial UNIQUE index so an event is reverted at most once.
#   2. decks.created_by_ingest_id — the import event that created this deck in
#      the same add (the web "Also save the decklist" step). NULL for every
#      existing deck; no FK, because an ingest event with no deltas is deleted
#      (ingest.open_ingest_event) and the link is advisory, read only by revert.
SCHEMA_V35 = """
CREATE TABLE ingest_events__new (
    ingest_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    at            TEXT NOT NULL,
    method        TEXT NOT NULL CHECK (method IN (
                    'checklist','precon','intake','adhoc','import-block',
                    'deck-assign','deck-unassign','migration-backfill',
                    'unattributed-backfill','collection-import','collection-export',
                    'purchase','revert')),
    label         TEXT,
    source_path   TEXT,
    archived_path TEXT,
    source_sha256 TEXT,
    mode          TEXT,
    rows_added    INTEGER NOT NULL DEFAULT 0,
    rows_updated  INTEGER NOT NULL DEFAULT 0,
    rows_zeroed   INTEGER NOT NULL DEFAULT 0,
    status        TEXT NOT NULL DEFAULT 'success'
                    CHECK (status IN ('success','failed','backfill')),
    error         TEXT,
    notes         TEXT,
    reverts_ingest_id INTEGER REFERENCES ingest_events (ingest_id)
);

INSERT INTO ingest_events__new
    (ingest_id, at, method, label, source_path, archived_path, source_sha256,
     mode, rows_added, rows_updated, rows_zeroed, status, error, notes)
SELECT
    ingest_id, at, method, label, source_path, archived_path, source_sha256,
    mode, rows_added, rows_updated, rows_zeroed, status, error, notes
FROM ingest_events;

DROP TABLE ingest_events;
ALTER TABLE ingest_events__new RENAME TO ingest_events;

CREATE INDEX IF NOT EXISTS ingest_events_method_idx ON ingest_events (method);
CREATE INDEX IF NOT EXISTS ingest_events_at_idx     ON ingest_events (at);
CREATE INDEX IF NOT EXISTS ingest_events_sha_idx    ON ingest_events (source_sha256);
CREATE UNIQUE INDEX IF NOT EXISTS ingest_events_reverts_uq
    ON ingest_events (reverts_ingest_id) WHERE reverts_ingest_id IS NOT NULL;
"""
# (decks.created_by_ingest_id is added by _run_v35_python_migration — guarded, so
# a re-run of this script can't fail on a duplicate column.)


# V36: make the schema splittable (Phase 3 §25.4 step 2). (1) ``catalog_settings``
# holds the keys that DESCRIBE THE CARD CATALOG (which sets are only partly
# synced, which Tagger bulk files are loaded, each family's Jumpstart front-card
# set) — moved out of ``settings``, which keeps only the user's own keys. Read
# and write them only through :func:`catalog_setting` / :func:`set_catalog_setting`.
# (2) ``_run_v36_python_migration`` drops every user table's FOREIGN KEY into
# ``cards`` (SQLite can't enforce one across files); ``mm audit catalog-refs``
# is the orphan check that replaces it. Idempotent: the move deletes what it
# copied, and the rebuild skips tables with no ``cards`` FK left.
CATALOG_SETTING_KEYS: tuple[str, ...] = ("sets.partial", "scryfall_tags.source", "scryfall_tags.art_source")
CATALOG_SETTING_PREFIXES: tuple[str, ...] = ("front_set:",)

_V36_CATALOG_KEY_WHERE = (
    "key IN (" + ", ".join(f"'{k}'" for k in CATALOG_SETTING_KEYS) + ")"
    + "".join(f" OR substr(key, 1, {len(p)}) = '{p}'" for p in CATALOG_SETTING_PREFIXES)
)

SCHEMA_V36 = f"""
CREATE TABLE IF NOT EXISTS catalog_settings (
    key    TEXT PRIMARY KEY,
    value  TEXT
);

INSERT INTO catalog_settings (key, value)
    SELECT key, value FROM settings WHERE {_V36_CATALOG_KEY_WHERE}
    ON CONFLICT(key) DO UPDATE SET value = excluded.value;
DELETE FROM settings WHERE {_V36_CATALOG_KEY_WHERE};
"""

# V37 — earmarked cards: singles the user is interested in (to collect, or a deck
# idea), whether owned or not. Card-grain (``oracle_id``), with an optional
# preferred printing + finish, an optional reason, an optional pointer to a deck
# (shown in that deck's Earmarked tab; the decklist is never touched) and a note.
# Store-independent — distinct from the V12/V31 store-link watchlist. User table.
SCHEMA_V37 = """
CREATE TABLE IF NOT EXISTS card_earmarks (
    earmark_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    oracle_id     TEXT NOT NULL UNIQUE,
    name          TEXT NOT NULL,
    scryfall_id   TEXT,
    finish        TEXT CHECK (finish IS NULL OR finish IN ('nonfoil','foil')),
    reason        TEXT CHECK (reason IS NULL OR reason IN ('collect','deck')),
    deck_id       INTEGER REFERENCES decks (deck_id) ON DELETE SET NULL,
    note          TEXT,
    earmarked_at  TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS card_earmarks_deck_idx ON card_earmarks (deck_id);
"""

# V38 — card price history (catalog target). A card's price over time lives in
# compact table, ``card_price_history`` (series, day → cents; ``price_series``
# maps (printing, finish, source) → series_id),
# fed by two sources: ``tcgplayer`` (the tcgcsv.com daily archive, loaded by
# ``price_history.backfill``/``capture``, keyed by TCGplayer product id) and
# ``scryfall`` (the prices every ``sets.sync`` already fetches, recorded going
# forward). ``cards.tcgplayer_id`` / ``tcgplayer_etched_id`` are the join from an
# archive product to a printing (projected on sync, filled for old rows by
# ``sets.backfill_tcgplayer_ids`` — `mm set backfill-tcgplayer-ids`).
# ``price_history_days`` records which archive days were loaded / missing /
# failed (and for which printings), so a re-run resumes. Everything
# here is re-derivable from the archive/Scryfall — not precious. No FK into
# ``cards`` (V36: the catalog must be able to live alone).
SCHEMA_V38 = """
ALTER TABLE cards ADD COLUMN tcgplayer_id INTEGER;
ALTER TABLE cards ADD COLUMN tcgplayer_etched_id INTEGER;
CREATE INDEX IF NOT EXISTS cards_tcgplayer_idx ON cards (tcgplayer_id);
CREATE INDEX IF NOT EXISTS cards_tcgplayer_etched_idx ON cards (tcgplayer_etched_id);
CREATE TABLE IF NOT EXISTS price_series (
    series_id   INTEGER PRIMARY KEY,
    scryfall_id TEXT NOT NULL,
    finish      TEXT NOT NULL CHECK (finish IN ('nonfoil','foil','etched')),
    source      TEXT NOT NULL CHECK (source IN ('tcgplayer','scryfall')),
    UNIQUE (scryfall_id, finish, source)
);
CREATE TABLE IF NOT EXISTS card_price_history (
    series_id   INTEGER NOT NULL,      -- price_series.series_id (no FK, V36 style)
    day         INTEGER NOT NULL,      -- days since 1970-01-01
    cents       INTEGER NOT NULL,      -- round(price * 100)
    PRIMARY KEY (series_id, day)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS price_history_days (
    source        TEXT NOT NULL,
    day           TEXT NOT NULL,
    status        TEXT NOT NULL CHECK (status IN ('loaded','missing','failed')),
    rows          INTEGER NOT NULL DEFAULT 0,
    universe_hash TEXT,                -- what it was loaded for: 'all' (every printing), or a sha1 of family roots (before V42)
    detail        TEXT,
    loaded_at     TEXT NOT NULL,
    PRIMARY KEY (source, day)
);
"""

# V39 — card layout + back face (catalog target). ``cards.layout`` is Scryfall's
# ``layout``; ``cards.back_image_uri`` is face 2's image for two-image layouts
# (transform, modal_dfc, reversible…; NULL for split/adventure/flip, whose one
# image has top-level ``image_uris``). Projected on sync (COALESCE-kept); old
# rows are filled by ``sets.backfill_layouts`` (`mm set backfill-layouts`).
SCHEMA_V39 = """
ALTER TABLE cards ADD COLUMN layout TEXT;
ALTER TABLE cards ADD COLUMN back_image_uri TEXT;
"""

# V40 — stored card-function tags (catalog target): which functions of
# ``config/card_functions.toml`` a card's text performs, per oracle id. Parent
# and implied functions are rows too (``direct`` = 0). A rebuildable cache,
# filled by ``card_function_store.sync`` (`mm functions sync`).
SCHEMA_V40 = """
CREATE TABLE IF NOT EXISTS card_function_tags (
    function_id TEXT NOT NULL,
    oracle_id   TEXT NOT NULL,
    direct      INTEGER NOT NULL CHECK (direct IN (0, 1)),
    PRIMARY KEY (function_id, oracle_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS card_function_tags_oracle_idx ON card_function_tags (oracle_id);
"""

# V41 (user): which printing stands for a deck's cards (``printing_policy.py``).
# decks.printing_policy: NULL = the default (precons exact, every other deck
# cheapest); deck_cards.keep_exact = 1 pins one card to its stored printing.
SCHEMA_V41 = """
ALTER TABLE decks ADD COLUMN printing_policy TEXT
    CHECK (printing_policy IS NULL OR printing_policy IN ('exact', 'cheapest', 'generic'));
ALTER TABLE deck_cards ADD COLUMN keep_exact INTEGER NOT NULL DEFAULT 0 CHECK (keep_exact IN (0, 1));
"""

# V42 (catalog): every paper printing Scryfall lists, in your catalog or not: its card,
# its TCGplayer products (price history's join), its release, whether it can stand in
# for the card, and what the card viewer shows of it. Kept apart from ``cards`` so that covering
# every card doesn't add sets to Collection. A rebuildable cache:
# ``all_printings.refresh`` fills it from the ``default_cards`` bulk file.
SCHEMA_V42 = """
CREATE TABLE IF NOT EXISTS all_printings (
    scryfall_id         TEXT PRIMARY KEY,
    oracle_id           TEXT,
    set_code            TEXT NOT NULL,
    finishes            TEXT NOT NULL,         -- JSON list, as in cards
    released_at         TEXT,
    tcgplayer_id        INTEGER,
    tcgplayer_etched_id INTEGER,
    stands_in           INTEGER NOT NULL CHECK (stands_in IN (0, 1)),
    card                TEXT NOT NULL          -- JSON: what the card viewer shows of it (name, picture, price…)
);
CREATE INDEX IF NOT EXISTS all_printings_oracle_idx ON all_printings (oracle_id);
"""

# ---------- migration-authoring convention ----------
#
# Always-safe ops in a migration: CREATE TABLE, ALTER TABLE ADD COLUMN,
# CREATE INDEX, INSERT of seed data. These never lose data.
#
# Never-direct ops: DROP COLUMN, RENAME COLUMN, changing PK/FK, changing
# CHECK constraints. SQLite doesn't support these cleanly; use the
# copy-rebuild dance below if you really need them.
#
# Precious tables (data the user can't reconstruct):
#   - list_rows         the inventory the user typed in
#   - lists             labels + their kind/source
#   - ingest_events     universal ingest audit trail (V19; subsumed ingest_log —
#                         one row per ingest INSTANCE across every write path)
#   - inventory_events  append-only signed inventory deltas (V19); the LEDGER that
#                         is ground truth — inventory.quantity = SUM(delta). Cannot
#                         be reconstructed once written (adhoc/intake provenance is
#                         nowhere else), so it is precious.
#   - decks / deck_versions / deck_cards  compositions + version history. `decks`
#                         is the durable identity (slug, source_precon_file_name,
#                         precon_state — the last two make precon unit counts
#                         derivable, replacing the V7 precon_ledger dropped in V10;
#                         precon_state is the V11 widening of is_deconstructed).
#                         `deck_versions` (V17) is the SCD-2 version history;
#                         `deck_cards` (version-scoped as of V18) is one version's
#                         composition. The user typed these in — not re-derivable.
#   - earmarked_products / earmark_links / earmark_targets   watchlist + price
#                         targets (V12, V33) — typed in by the user
#   - earmark_prices    (V32) price history of watched links — past reads can't
#                         be re-fetched
#   - card_earmarks     (V37) cards the user earmarked + reasons/notes — typed in
#   - purchases / purchase_lines   store orders + price paid (V34) — read from
#                         the user's own order history; the price paid lives
#                         nowhere else
#   - precons / precon_cards    (when V2 ships them)
#
# Re-derivable tables (recovery = re-run a sync):
#   - cards             every column is rebuilt by `mm set sync <name>`
#   - schema_version    bookkeeping
#   - settings          the user's flags/choices; nothing irreplaceable
#   - catalog_settings  (V36) what the catalog holds (partial sets, Tagger bulk
#                       file loaded, front-card sets) — rebuilt with the catalog
#   - front_cards       rebuilt by `front_cards.sync_front_cards()` (a Scryfall fetch)
#   - edhrec_pages / edhrec_commander_cards / edhrec_card_commanders /
#                       edhrec_rankings   (V23) rebuilt by `mm edhrec sync` — a
#                       cache over json.edhrec.com, re-fetchable any time
#   - scryfall_tags / card_oracle_tags   (V28) rebuilt by `mm scryfall tags sync`
#                       — a cache over Scryfall's official oracle_tags bulk file
#   - illustration_art_tags   (V30) rebuilt by `mm scryfall tags sync --kind art`;
#                       cards.illustration_id by `mm set backfill-illustrations`
#   - card_price_history / price_history_days   (V38) re-loaded by `mm prices
#                       backfill` from db/price-archive — but KEPT FOREVER, never
#                       deleted (Connection refuses it); cards.tcgplayer_id by `mm set backfill-tcgplayer-ids`
#   - card_function_tags   (V40) rebuilt by `mm functions sync`
#   - all_printings        (V42) rebuilt by `mm prices backfill|capture`
#
# Copy-rebuild dance for destructive changes:
#   BEGIN;
#   CREATE TABLE list_rows__new (...new shape...);
#   INSERT INTO list_rows__new SELECT ...projection... FROM list_rows;
#   DROP TABLE list_rows;
#   ALTER TABLE list_rows__new RENAME TO list_rows;
#   -- recreate indexes
#   COMMIT;
#
# Auto-snapshot: when MIGRATIONS gets a new entry, every existing user's
# next `mm` invocation triggers `_ensure_schema()`, which calls
# `snapshot(label="pre-vN")` BEFORE applying anything. That backup lives
# in `db/bak/` and is the recovery path if anything goes wrong. Don't
# bypass it.

MIGRATIONS: list[str] = [
    SCHEMA_V1,
    SCHEMA_V2,
    SCHEMA_V3,
    SCHEMA_V4,
    SCHEMA_V5,
    SCHEMA_V6,
    SCHEMA_V7,
    SCHEMA_V8,
    SCHEMA_V9,
    SCHEMA_V10,
    SCHEMA_V11,
    SCHEMA_V12,
    SCHEMA_V13,
    SCHEMA_V14,
    SCHEMA_V15,
    SCHEMA_V16,
    SCHEMA_V17,
    SCHEMA_V18,
    SCHEMA_V19,
    SCHEMA_V20,
    SCHEMA_V21,
    SCHEMA_V22,
    SCHEMA_V23,
    SCHEMA_V24,
    SCHEMA_V25,
    SCHEMA_V26,
    SCHEMA_V27,
    SCHEMA_V28,
    SCHEMA_V29,
    SCHEMA_V30,
    SCHEMA_V31,
    SCHEMA_V32,
    SCHEMA_V33,
    SCHEMA_V34,
    SCHEMA_V35,
    SCHEMA_V36,
    SCHEMA_V37,
    SCHEMA_V38,
    SCHEMA_V39,
    SCHEMA_V40,
    SCHEMA_V41,
    SCHEMA_V42,
]
CURRENT_VERSION = len(MIGRATIONS)

# Migration targets (Phase 3 §25.3). V1–V36 built the one file the splitter
# starts from (target ``single``). Every later entry runs on ONE kind of file —
# ``catalog`` (once, on catalog.db) or ``user`` (on every users/<id>.db) — and
# touches only tables of that kind (``layout.classify``; a test enforces both).
# The single layout runs every entry. Add ``<version>: 'catalog'|'user'`` here
# with each new MIGRATIONS entry.
SPLIT_BASE_VERSION = 36
MIGRATION_TARGETS: dict[int, str] = {37: "user", 38: "catalog", 39: "catalog", 40: "catalog", 41: "user",
                                     42: "catalog"}
SPLIT_TARGETS = ("catalog", "user")


def migration_target(version: int) -> str:
    """``single`` (V1–V36) | ``catalog`` | ``user``; KeyError if a later entry has none."""
    if version <= SPLIT_BASE_VERSION:
        return "single"
    return MIGRATION_TARGETS[version]

# Migrations that rebuild a table which is an FK TARGET (something references its
# PK), so their DROP+RENAME must run with foreign_keys temporarily OFF. Unlike
# V14/V18/V24 (leaf-table rebuilds), V26 rebuilds ingest_events, which
# inventory_events.ingest_id references — _ensure_schema special-cases these.
# Maps version -> the CHILD table(s) to integrity-check after the rebuild. The
# risk when rebuilding an FK TARGET is orphaning a row in a table that REFERENCES
# it, so we check the REFERENCING (child) table — `PRAGMA foreign_key_check(T)`
# validates the FKs DECLARED IN T; ingest_events declared none until V35's self-reference (reverts_ingest_id), so V35 checks it too.
# Scoping to the child(ren) also avoids a DB-wide check flagging unrelated
# PRE-EXISTING dangling FKs (foreign_keys=ON only enforces NEW writes, so a
# legacy orphan can sit elsewhere) and aborting an otherwise-clean upgrade.
_FK_OFF_MIGRATIONS: dict[int, tuple[str, ...]] = {
    26: ("inventory_events",),
    34: ("inventory_events",),
    35: ("inventory_events", "purchases", "ingest_events"),
    # V36 rebuilds these to drop their FK into cards; checks their remaining
    # (user→user) FKs afterwards.
    36: ("inventory", "inventory_events", "deck_cards", "deck_assignments", "wishlist_entries"),
}


def layout() -> _layout.Layout:
    """The layout this process uses (``MM_LAYOUT``; see :mod:`magic_manager.layout`)."""
    return _layout.resolve(os.environ, single_path=db_path(), default_dir=db_dir())


def layout_kind() -> str:
    """``single`` | ``split`` for this process (no user resolution)."""
    return _layout.kind_of(os.environ)


def data_dir() -> Path:
    """Where this process's data lives, without resolving a user: the split data
    dir (``catalog.db``, ``users/``, ``auth.db``) or the single file's directory."""
    if layout_kind() == "split":
        return _layout.data_dir_of(os.environ, db_dir())
    return db_dir()


def user_scope() -> str:
    """Whose data :func:`connect` opens in this context (the user file in split,
    the one file in single). Key every process-wide cache of USER data on it, and
    register its forget function with :func:`user_cache`.

    Memoized on everything :func:`layout` reads (the bound user, strict mode and the
    layout env vars; ``db_path``/``db_dir`` read only ``MAGIC_MANAGER_DB``), because
    per-card gates call it. A raising resolution (``NoUserBound``, bad layout) is
    never stored."""
    key = (_layout.bound_user(), _layout.strict(), *(os.environ.get(k) for k in _SCOPE_ENV))
    hit = _scope_memo.get(key)
    if hit is not None:
        return hit
    scope = str(layout().path)
    if len(_scope_memo) >= 64:
        _scope_memo.clear()
    _scope_memo[key] = scope
    return scope


_SCOPE_ENV = ("MAGIC_MANAGER_DB", "MM_LAYOUT", "MM_DATA_DIR", "MM_USER")
_scope_memo: dict[tuple, str] = {}


_USER_CACHES: list[Callable[[str], None]] = []


def user_cache(forget: Callable[[str], None]) -> Callable[[str], None]:
    """Register a module's forget-one-user function for a process-wide cache keyed on
    user_scope(); account deletion calls every registered one. Decorate the module's
    forget_scope with it."""
    if forget not in _USER_CACHES:
        _USER_CACHES.append(forget)
    return forget


def forget_user_scope(scope: str) -> None:
    """Drop ``scope``'s entry from every registered per-user cache. Every function
    runs even if one raises; the first exception is re-raised afterwards."""
    first: Exception | None = None
    for forget in list(_USER_CACHES):
        try:
            forget(scope)
        except Exception as e:  # noqa: BLE001 - keep clearing the rest
            first = first or e
    if first is not None:
        raise first


@contextmanager
def catalog_first(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Catalog writes (card upserts, ``catalog_settings``) that a user write in the
    same connection depends on: run them in the body, which is COMMITTED on exit —
    before the user write (§25.3: a commit across the catalog and a user file isn't
    atomic under WAL, so a crash may leave a harmless cached card, never a user row
    pointing at a missing one). Refuses to start when ``conn`` already holds
    uncommitted writes (they would be committed early)."""
    if conn.in_transaction:
        raise RuntimeError("catalog writes must be committed before the transaction's first user write (§25.3)")
    yield conn
    conn.commit()


def _open_split(lay: _layout.Layout) -> sqlite3.Connection:
    """User file as ``main`` + the catalog ATTACHed as ``catalog``.

    Unqualified table names resolve across both (SQLite searches main, then
    attached files). Nothing is created or migrated here: the files must exist
    at :data:`CURRENT_VERSION` (per-target migrations are a later step).
    """
    def _missing() -> _layout.LayoutError | None:
        for f, what in ((lay.path, "user"), (lay.catalog, "catalog")):
            if not f.is_file():
                return _layout.LayoutError(f"split layout: {what} DB {f} does not exist")
        return None

    if (gone := _missing()) is not None:
        raise gone
    # mode=rw never creates: a file removed since the check above (an account being
    # deleted under a request already past the gate) is an error, not an empty file.
    try:
        conn = sqlite3.connect(lay.path.resolve().as_uri() + "?mode=rw", uri=True, factory=Connection)
    except sqlite3.OperationalError as e:
        gone = _missing()
        if gone is None:
            raise
        raise gone from e
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            conn.execute(f"ATTACH DATABASE ? AS {_layout.CATALOG_SCHEMA}",
                         (lay.catalog.resolve().as_uri() + "?mode=rw",))
        except sqlite3.OperationalError as e:
            gone = _missing()
            if gone is None:
                raise
            raise gone from e
        for schema in ("main", _layout.CATALOG_SCHEMA):
            row = conn.execute(f"SELECT version FROM {schema}.schema_version").fetchone()
            have = row[0] if row else 0
            if have != CURRENT_VERSION:
                raise _layout.LayoutError(
                    f"split layout: {schema} DB is at schema v{have}, this code needs v{CURRENT_VERSION}"
                )
        # A table in the wrong file would silently shadow (or be shadowed by) the right one.
        for schema, foreign in (
            ("main", _layout.CATALOG_TABLES | _layout.LEGACY_TABLES),
            (_layout.CATALOG_SCHEMA, set(_layout.USER_TABLES) | _layout.LEGACY_TABLES),
        ):
            stray = sorted(
                r[0] for r in conn.execute(f"SELECT name FROM {schema}.sqlite_master WHERE type='table'")
                if r[0] in foreign
            )
            if stray:
                raise _layout.LayoutError(f"split layout: {schema} DB holds tables of the other file: {stray}")
    except Exception:
        conn.close()
        raise
    return conn


@contextmanager
def connect(path: Path | None = None) -> Iterator[sqlite3.Connection]:
    """Open a connection with foreign keys + Row factory + ensured schema.

    An explicit ``path`` always opens that one file. Otherwise the layout
    decides: ``single`` opens :func:`db_path`; ``split`` opens the user file
    with the catalog attached (no schema changes are made in split).
    """
    lay = None if path is not None else layout()
    if lay is not None and lay.kind == "split":
        conn = _open_split(lay)
    else:
        p = path or db_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(p), factory=Connection)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
    try:
        if lay is None or lay.kind == "single":
            _ensure_schema(conn)
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def begin_user_write(conn: sqlite3.Connection) -> None:
    """Start a write transaction that holds the write lock on the USER data from
    the first statement, so a plan read and the write that follows see one state.

    Single layout: ``BEGIN IMMEDIATE``. Split layout: ``BEGIN IMMEDIATE`` would also
    lock the ATTACHed shared ``catalog`` (every attached database is locked), which
    blocks other users' catalog writes and fails this one while a catalog job writes.
    So there: a deferred ``BEGIN`` plus a no-op write to ``main.schema_version``,
    which takes the lock on the user file only. A connection already inside a
    transaction is the caller's and is left alone."""
    if conn.in_transaction:
        return
    attached = {r[1] for r in conn.execute("PRAGMA database_list").fetchall()}
    if _layout.CATALOG_SCHEMA in attached:
        conn.execute("BEGIN")
        conn.execute("UPDATE main.schema_version SET version = version")
    else:
        conn.execute("BEGIN IMMEDIATE")


@contextmanager
def transaction(conn: sqlite3.Connection | None = None) -> Iterator[sqlite3.Connection]:
    """Borrow-or-open: yield ``conn`` if the caller passed one (they own the
    surrounding ``connect()`` and its commit/rollback), else open a fresh
    ``connect()`` for a standalone call.

    This lets a CRUD function be either a self-contained operation
    (``conn=None`` → its own transaction) OR one step inside a larger atomic
    unit (``conn=<open connection>`` → no premature commit). Mirrors the
    ``conn=`` seam already used by ``inventory.free_quantity``; it is what
    lets ``import_precon`` run deck_create + N×deck_add_card + N×inventory_add
    inside a SINGLE transaction so a mid-import failure rolls the whole thing
    back (no orphan deck shell).
    """
    if conn is not None:
        yield conn
    else:
        with connect() as c:
            yield c


def _stored_version(conn: sqlite3.Connection) -> int:
    """The file's schema version; 0 when it has none yet."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_version'").fetchone():
        return 0
    row = conn.execute("SELECT version FROM schema_version").fetchone()
    return row[0] if row else 0


@contextmanager
def _migration_lock(conn: sqlite3.Connection) -> Iterator[None]:
    """Let one connection at a time (any process or thread) migrate the files in a directory.

    SQLite's own write lock can't cover a migration: every ``executescript`` commits.
    The lock is a kernel ``flock`` on the DB's DIRECTORY, so it leaves no file behind and
    is released if the process dies. Never on the DB file itself: closing a second handle
    to it drops SQLite's locks. An in-memory DB has nobody to wait for."""
    file = conn.execute("PRAGMA database_list").fetchone()[2]
    if not file:
        yield
        return
    fd = os.open(os.path.dirname(file), os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)  # releases the lock


def _ensure_schema(conn: sqlite3.Connection) -> None:
    if _stored_version(conn) < CURRENT_VERSION:
        with _migration_lock(conn):
            _migrate(conn)
    else:
        conn.executescript(MIGRATIONS[0])  # idempotent CREATE IF NOT EXISTS


def _migrate(conn: sqlite3.Connection) -> None:
    """Bring the file to :data:`CURRENT_VERSION`. Reads the version again: whoever held
    the lock before us may have done the work."""
    conn.executescript(MIGRATIONS[0])
    have = _stored_version(conn)
    if have > 0 and have < CURRENT_VERSION:
        # Take a pre-migration snapshot so a botched migration is recoverable.
        # Skipped on a fresh DB (have == 0) since there's nothing to lose.
        # The snapshot opens its own sqlite handle on the file we're about to
        # mutate; that's safe because we haven't started any transaction yet
        # on `conn` (the migrations run after this).
        try:
            backup = snapshot(label=f"pre-v{CURRENT_VERSION}")
            import sys
            print(f"info: pre-migration snapshot saved to {backup}", file=sys.stderr)
        except Exception as e:
            # If snapshot fails (disk full, permissions, etc.) we still want
            # to surface that loudly rather than apply migrations blindly.
            raise RuntimeError(
                f"refusing to apply migrations: pre-migration snapshot failed ({e}). "
                f"Fix the underlying issue or back up {db_path()} manually before retrying."
            ) from e
    for i in range(have + 1, CURRENT_VERSION + 1):
        if i != 1:  # MIGRATIONS[0] already ran above
            _apply_migration(conn, i)
        _run_python_hook(conn, i)
    if have < CURRENT_VERSION:
        _set_version(conn)
        # executescript already committed the tables: commit their version too, or a
        # caller that fails would roll it back and the next connect replay every migration.
        conn.commit()


def _set_version(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM schema_version")
    conn.execute("INSERT INTO schema_version (version) VALUES (?)", (CURRENT_VERSION,))


def _apply_migration(conn: sqlite3.Connection, i: int) -> None:
    """Run ``MIGRATIONS[i-1]``'s SQL (and, for an FK-off migration, its
    Python hook inside the same FK-off window)."""
    sql = MIGRATIONS[i - 1]
    if i == 35 and "reverts_ingest_id" in {r[1] for r in conn.execute("PRAGMA table_info(ingest_events)")}:
        return  # already rebuilt (a re-run would drop every reverts_ingest_id link)
    if i not in _FK_OFF_MIGRATIONS:
        conn.executescript(sql)
        return
    # This migration rebuilds a table that is an FK TARGET (another
    # table references its PK), so the DROP+RENAME would trip the
    # foreign_keys=ON enforcement connect() sets. SQLite's sanctioned
    # recipe is to disable FK enforcement around the rebuild; the
    # PRAGMA is a no-op inside a transaction, so we must be in
    # autocommit first (executescript issues its own COMMIT, but we
    # commit here to be certain no write txn is open). The rebuild
    # preserves every PK value, so no FK is actually orphaned — we
    # verify with foreign_key_check and re-enable before continuing.
    child_tables = _FK_OFF_MIGRATIONS[i]
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")

    def _violations() -> set[tuple]:
        out: set[tuple] = set()
        for child in child_tables:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (child,)).fetchone():
                # (table, rowid, parent) — not fkid, which shifts when a rebuild drops an FK
                out |= {tuple(r)[:3] for r in conn.execute(f"PRAGMA foreign_key_check({child})")}
        return out

    try:
        before = _violations()  # pre-existing dangling FKs aren't this migration's doing
        conn.executescript(sql)
        conn.commit()
        hook = _FK_OFF_HOOKS.get(i)
        if hook is not None:
            hook(conn)
            conn.commit()
        # Scope the check to the REFERENCING (child) table(s): a bare
        # foreign_key_check is DB-wide and would also flag unrelated
        # pre-existing dangling FKs (tolerated because foreign_keys=ON
        # only enforces new writes), aborting an upgrade whose own rebuild
        # is clean. `foreign_key_check(T)` checks the FKs declared in T, so
        # we pass the child that points at the rebuilt parent.
        violations = sorted(_violations() - before)
    finally:
        conn.execute("PRAGMA foreign_keys = ON")
    if violations:
        raise RuntimeError(
            f"migration v{i} left dangling foreign keys "
            f"(child tables {child_tables}): {violations}"
        )


def _run_python_hook(conn: sqlite3.Connection, i: int) -> None:
    # Per-version Python post-migration hooks. SQL alone can't handle
    # operations needing INSERT...RETURNING, JSON building, or external
    # API calls; we run those in Python after the SQL ran.
    hook = _PYTHON_HOOKS.get(i)
    if hook is not None:
        hook(conn)


def migrate_split_file(path: Path, target: str) -> list[int]:
    """Bring ONE split-layout file to :data:`CURRENT_VERSION`, running only the
    migrations whose target is ``target`` (``catalog`` | ``user``); the file's
    own ``schema_version`` then records ``CURRENT_VERSION`` (entries of the
    other target don't apply to it). Returns the versions applied.

    Never creates a file (split ``connect`` doesn't either): the step-3
    splitter makes the files at V36 and calls this, as does the upgrader for
    each user file. Snapshots the file to ``<dir>/bak/`` before changing it.
    """
    if target not in SPLIT_TARGETS:
        raise ValueError(f"target must be one of {SPLIT_TARGETS} (got {target!r})")
    path = Path(path)
    if not path.is_file():
        raise _layout.LayoutError(f"split layout: {target} DB {path} does not exist")
    probe = sqlite3.connect(str(path))
    try:
        row = probe.execute("SELECT version FROM schema_version").fetchone()
    finally:
        probe.close()
    have = row[0] if row else 0
    if have < SPLIT_BASE_VERSION or have > CURRENT_VERSION:
        raise _layout.LayoutError(
            f"split layout: {path} is at schema v{have}; split files start at "
            f"v{SPLIT_BASE_VERSION} and this code is at v{CURRENT_VERSION}"
        )
    if have == CURRENT_VERSION:
        return []
    snapshot(src=path, label=f"pre-v{CURRENT_VERSION}")  # no connection open: its errors surface as-is
    conn = sqlite3.connect(str(path), factory=Connection)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        applied = []
        for i in range(have + 1, CURRENT_VERSION + 1):
            if migration_target(i) == target:
                _apply_migration(conn, i)
                _run_python_hook(conn, i)
                applied.append(i)
        _set_version(conn)
        conn.commit()
        return applied
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


_V36_CARD_FK = re.compile(
    r",\s*FOREIGN\s+KEY\s*\(\s*scryfall_id\s*\)\s*REFERENCES\s+\"?cards\"?\s*\(\s*scryfall_id\s*\)",
    re.IGNORECASE,
)


def _run_v36_python_migration(conn: sqlite3.Connection) -> None:
    """V36: drop every user table's FOREIGN KEY into ``cards`` (runs with
    foreign_keys OFF, inside one transaction).

    Each table is rebuilt from its OWN stored ``CREATE TABLE`` text minus the
    ``cards`` clause, so columns, order, CHECKs, defaults, comments and the
    other FKs stay exactly as they were; rows are copied with their rowids,
    indexes are recreated from their stored text, and an AUTOINCREMENT
    sequence keeps its value. Idempotent: a table without a ``cards`` FK is
    left alone. Legacy ``list_rows`` is never touched.
    """
    todo = []
    for t in _layout.USER_TABLES:
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()
        if row is None:
            continue
        if not any(fk[2] == "cards" for fk in conn.execute(f'PRAGMA foreign_key_list("{t}")')):
            continue
        new_sql, n = _V36_CARD_FK.subn("", row[0])
        if n != 1:
            raise RuntimeError(f"v36: can't find {t}'s FOREIGN KEY into cards in its schema")
        todo.append((t, new_sql))
    if not todo:
        return
    has_seq = conn.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_sequence'").fetchone()
    conn.execute("BEGIN")
    for t, new_sql in todo:
        old = f"{t}__v36_old"
        seq = conn.execute("SELECT seq FROM sqlite_sequence WHERE name=?", (t,)).fetchone() if has_seq else None
        indexes = [r[0] for r in conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name=? AND sql IS NOT NULL ORDER BY rowid",
            (t,))]
        info = conn.execute(f'PRAGMA table_info("{t}")').fetchall()
        cols = ", ".join(f'"{r[1]}"' for r in info)
        pks = [r for r in info if r[5]]
        if not (len(pks) == 1 and pks[0][2].upper() == "INTEGER"):
            cols = f"rowid, {cols}"  # keep rowids too (no INTEGER PRIMARY KEY aliases them)
        n_rows = conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
        conn.execute(f'ALTER TABLE "{t}" RENAME TO "{old}"')
        conn.execute(new_sql)
        conn.execute(f'INSERT INTO "{t}" ({cols}) SELECT {cols} FROM "{old}"')
        conn.execute(f'DROP TABLE "{old}"')  # drops its indexes (recreated below)
        for sql in indexes:
            conn.execute(sql)
        if seq is not None:
            conn.execute("DELETE FROM sqlite_sequence WHERE name=?", (t,))
            conn.execute("INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)", (t, seq[0]))
        if conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] != n_rows:
            raise RuntimeError(f"v36: {t} row count changed during the rebuild")
        if any(fk[2] == "cards" for fk in conn.execute(f'PRAGMA foreign_key_list("{t}")')):
            raise RuntimeError(f"v36: {t} still references cards")


# ---------- card references (V36) ----------

_REQUIRE_CHUNK = 500


# Card price history is kept forever (owner decision, 2026-12-26). Every
# ``Connection`` refuses DELETE / DROP TABLE on these. It can't refuse UPDATE
# (upserts need it) or a rename, so don't use those to lose prices either. A
# migration that must rebuild one of them (copy → drop → rename) has to lift the
# guard itself with ``conn.set_authorizer(None)`` and prove every row was copied.
PRICE_HISTORY_TABLES = frozenset({"card_price_history", "price_series", "price_history_days"})


def _keep_price_history(action, arg1, _arg2, _dbname, _trigger) -> int:
    """Authorizer: refuse DELETE / DROP TABLE on the price history tables."""
    if action in (sqlite3.SQLITE_DELETE, sqlite3.SQLITE_DROP_TABLE) and arg1 in PRICE_HISTORY_TABLES:
        print(f"refused: {arg1} is kept forever — stored prices are never deleted (CLAUDE.md core rule 6)",
              file=sys.stderr)
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


class Connection(sqlite3.Connection):
    """``connect()``'s connection class. Carries ``known_cards``: printings
    already confirmed present, so a bulk write that pre-checks its batch costs
    one query per chunk and its per-row seams then hit memory. Safe because
    cards are never deleted and a connection that rolls back is closed by
    ``connect()`` (the memo goes with it). Also refuses to delete price history
    (``_keep_price_history``; the statement fails with "not authorized")."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.known_cards: set[str] = set()
        self.set_authorizer(_keep_price_history)


def require_cards(conn: sqlite3.Connection, scryfall_ids: Iterable[str]) -> None:
    """Refuse user rows that would point at a printing missing from ``cards``.

    V36 dropped the user tables' FOREIGN KEYs into ``cards`` (the catalog can
    live in another file); every user write seam that stores a ``scryfall_id``
    calls this instead, so the old behavior holds in both layouts. Raises
    ``sqlite3.IntegrityError`` — the exception the FK raised. Checks with one
    ``IN (…)`` query per ≤500 unseen ids; call it once per batch in bulk paths.
    """
    known = getattr(conn, "known_cards", None)
    if known is None:  # a raw sqlite3 connection: no memo
        known = set()
    todo = list(dict.fromkeys(i for i in scryfall_ids if i is not None and i not in known))
    missing: list[str] = []
    for n in range(0, len(todo), _REQUIRE_CHUNK):
        chunk = todo[n:n + _REQUIRE_CHUNK]
        found = {r[0] for r in conn.execute(
            f"SELECT scryfall_id FROM cards WHERE scryfall_id IN ({', '.join('?' * len(chunk))})", chunk)}
        known |= found
        missing += [i for i in chunk if i not in found]
    if missing:
        shown = ", ".join(missing[:5]) + (f" … +{len(missing) - 5} more" if len(missing) > 5 else "")
        raise sqlite3.IntegrityError(
            f"FOREIGN KEY constraint failed: {len(missing)} printing(s) not in the card catalog: {shown}")


# ---------- catalog settings (V36) ----------

def catalog_setting(conn: sqlite3.Connection, key: str) -> str | None:
    """A ``catalog_settings`` value (None if unset). The one reader of the keys
    that describe the card catalog (``CATALOG_SETTING_KEYS``/``_PREFIXES``)."""
    row = conn.execute("SELECT value FROM catalog_settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def set_catalog_setting(conn: sqlite3.Connection, key: str, value: str | None) -> None:
    """Upsert a ``catalog_settings`` value; ``None`` deletes the key."""
    if value is None:
        conn.execute("DELETE FROM catalog_settings WHERE key = ?", (key,))
    else:
        conn.execute("INSERT INTO catalog_settings (key, value) VALUES (?, ?) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))


def user_setting(conn: sqlite3.Connection, key: str) -> str | None:
    """A user ``settings`` value (None if unset): the user file in split, the single
    file otherwise. Takes the caller's connection, so it reads inside its transaction."""
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def user_setting_json(conn: sqlite3.Connection, key: str):
    """The parsed JSON under user setting ``key``; None when absent, empty or unparseable."""
    text = user_setting(conn, key)
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def set_user_setting(conn: sqlite3.Connection, key: str, value: str | None) -> None:
    """Upsert a user ``settings`` value; ``None`` deletes the key."""
    if value is None:
        conn.execute("DELETE FROM settings WHERE key = ?", (key,))
    else:
        conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                     "ON CONFLICT (key) DO UPDATE SET value = excluded.value", (key, value))


def _run_v35_python_migration(conn: sqlite3.Connection) -> None:
    """V35: ``decks.created_by_ingest_id`` (the import that created the deck).
    Idempotent: only adds the column when it is missing."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(decks)")}
    if "created_by_ingest_id" not in cols:
        conn.execute("ALTER TABLE decks ADD COLUMN created_by_ingest_id INTEGER")
    conn.execute("CREATE INDEX IF NOT EXISTS decks_created_by_ingest_idx ON decks (created_by_ingest_id)")


# ---------- V4 Python post-migration ----------

def _run_v4_python_migration(conn: sqlite3.Connection) -> None:
    """Translate V1 ``deck:*`` labels and ``set:*`` label intent into the
    new V4 schema. Idempotent: uses ``INSERT OR IGNORE`` so re-running is
    a no-op.

    Operations:
    1. Migrate ``deck:*`` labels into ``decks`` + ``deck_cards``.
       - Slug = label suffix (e.g. ``deck:atraxa-superfriends`` → slug
         ``atraxa-superfriends``).
       - Name = humanized slug ("Atraxa Superfriends").
       - All V1 deck rows land on ``board='main'`` since V1 didn't store
         per-row board info on ``list_rows``. Users can re-import the
         deck via ``mm deck import`` if they want sideboards/commanders
         broken out.
    2. Seed ``set_targets`` for any ``set:*`` label that exists in V1.
       - ``related_codes`` = JSON array containing just the anchor code
         (the family graph isn't recorded; next ``mm set master-list``
         will refresh it via Scryfall).
    """
    # 1. Decks
    deck_labels = conn.execute(
        "SELECT label, created_at, updated_at, notes FROM lists WHERE label LIKE 'deck:%'"
    ).fetchall()
    for row in deck_labels:
        label = row["label"]
        slug = label[len("deck:"):]
        if not slug:
            continue
        # Skip if a deck with this slug already exists (re-run safety).
        existing = conn.execute(
            "SELECT deck_id FROM decks WHERE slug = ?", (slug,)
        ).fetchone()
        if existing:
            deck_id = existing["deck_id"]
        else:
            name = " ".join(w.capitalize() for w in slug.replace("-", " ").split())
            cur = conn.execute(
                "INSERT INTO decks (slug, name, created_at, updated_at, notes) "
                "VALUES (?, ?, ?, ?, ?)",
                (slug, name, row["created_at"], row["updated_at"], row["notes"]),
            )
            deck_id = cur.lastrowid

        # All V1 deck rows → main board, count = quantity, finish preserved.
        conn.execute(
            """
            INSERT OR IGNORE INTO deck_cards
                (deck_id, scryfall_id, board, finish, count)
            SELECT ?, lr.scryfall_id, 'main', lr.finish, lr.quantity
            FROM list_rows lr
            WHERE lr.label = ? AND lr.quantity > 0
            """,
            (deck_id, label),
        )

    # 2. set_targets
    now = _utcnow_iso()
    set_labels = conn.execute(
        "SELECT label, created_at, updated_at FROM lists WHERE label LIKE 'set:%'"
    ).fetchall()
    for row in set_labels:
        label = row["label"]
        anchor = label[len("set:"):].lower()
        if not anchor:
            continue
        # related_codes will be re-derived on the next `mm set master-list`.
        # For now, the anchor itself is the only code we know.
        related_json = json.dumps([anchor])
        conn.execute(
            """
            INSERT OR IGNORE INTO set_targets
                (anchor_code, related_codes, include_variants, rarity_filter,
                 created_at, updated_at)
            VALUES (?, ?, 0, NULL, ?, ?)
            """,
            (anchor, related_json,
             row["created_at"] or now,
             row["updated_at"] or now),
        )


# ---------- V10 Python post-migration ----------

def _run_v10_python_migration(conn: sqlite3.Connection) -> None:
    """Reconcile precon tracking onto the ``decks`` table, then drop the ledger.

    Two operations SQL can't do alone:

    1. Back-derive ``decks.source_precon_file_name`` for existing decks. A deck
       imported from a precon has slug ``_slug(name)`` and ``source_set_code``,
       but never recorded the MTGJSON fileName. We rebuild the reverse map
       ``(slug, set_code) -> fileName`` from MTGJSON's DeckList (precon +
       jumpstart variants), scoped to the set codes actually present on deck
       rows, and stamp each deck. ``source_set_code`` disambiguates the handful
       of cross-set slug collisions.
    2. Fold any ``precon_ledger`` rows with ``deconstructed_qty > 0`` into
       ``is_deconstructed=1`` deck rows (the ledger was the only record of
       torn-down copies). ``constructed_qty`` needs no action — those decks
       already exist and get linked in step 1.

    Then ``DROP TABLE precon_ledger``.

    NETWORK-TOLERANT: the test suite monkeypatches the MTGJSON wrapper and runs
    offline; a real migration on a machine with no network must still succeed.
    Any MTGJSON failure makes step 1 a no-op (fileName left NULL, re-derivable
    later via a backfill command) — but the ledger is still dropped, since its
    data is either already represented as decks (constructed) or, for
    deconstructed>0, converted in step 2 from the ledger rows we hold in hand
    (no network needed for that).
    """
    import sys

    # Distinct set codes present on deck rows — the only sets we need to map.
    set_codes = [
        r["source_set_code"]
        for r in conn.execute(
            "SELECT DISTINCT source_set_code FROM decks "
            "WHERE source_set_code IS NOT NULL AND source_set_code != ''"
        ).fetchall()
    ]

    # A precon deck's set is its source_set_code, but a JUMPSTART pack's
    # fileName lives under the jumpstart set code (e.g. `pack:aang-tle` has
    # source_set_code='tla' but fileName `Aang_TLE` under code TLE). The pack
    # slug embeds the real code as its suffix, so we collect BOTH the deck
    # source-set codes AND every `-<code>` suffix on pack: slugs, and query
    # jumpstart/precon variants across that union.
    pack_suffix_codes = {
        (r["slug"].rsplit("-", 1)[1] if "-" in r["slug"] else "")
        for r in conn.execute(
            "SELECT slug FROM decks WHERE slug LIKE 'pack:%'"
        ).fetchall()
    }
    # A -2/-3 copy suffix would leave a numeric "code"; drop those.
    pack_suffix_codes = {c for c in pack_suffix_codes if c and not c.isdigit()}
    query_codes = sorted({c.lower() for c in set_codes} | pack_suffix_codes)

    # Build {(slug, set_code_lower): fileName} from MTGJSON, guarded so an
    # offline/unreachable MTGJSON degrades to "no mapping" rather than aborting.
    slug_map: dict[tuple[str, str], str] = {}
    if query_codes:
        try:
            from . import mtgjson as _mtg
            from .decks import _slug as _deck_slug

            def _record(entry: dict) -> None:
                name = entry.get("name") or ""
                fn = entry.get("fileName")
                code = (entry.get("code") or "").lower()
                if name and fn and code:
                    slug_map[(_deck_slug(name), code)] = fn

            for code in query_codes:
                try:
                    for entry in _mtg.precon_variants(code, types=None,
                                                      include_collector=True):
                        _record(entry)
                    for entry in _mtg.jumpstart_variants(code):
                        _record(entry)
                except Exception:
                    continue  # skip this set; others may still map
        except Exception as e:
            print(f"info: V10 precon backfill skipped (MTGJSON unavailable: {e}); "
                  f"fileName links left NULL", file=sys.stderr)

    # 1. Stamp source_precon_file_name on existing decks.
    if slug_map:
        import re
        decks = conn.execute(
            "SELECT deck_id, slug, source_set_code FROM decks "
            "WHERE source_set_code IS NOT NULL AND source_set_code != '' "
            "AND source_precon_file_name IS NULL"
        ).fetchall()
        for d in decks:
            slug = d["slug"]
            src_code = (d["source_set_code"] or "").lower()
            if slug.startswith("pack:"):
                # `pack:<name-slug>-<code>` — the code suffix is the jumpstart
                # set (TLE), not source_set_code (TLA). Split it off and match
                # _slug(name) against that code.
                core = slug[len("pack:"):]
                core = re.sub(r"-\d+$", "", core)  # drop -2/-3 copy suffix
                code = core.rsplit("-", 1)[1] if "-" in core else src_code
                theme = core.rsplit("-", 1)[0] if "-" in core else core
                candidates = [(theme, code)]
            else:
                # Precon: slug is _slug(name); set is source_set_code. Try the
                # bare slug and a -2/-3-stripped variant.
                candidates = [(slug, src_code),
                              (re.sub(r"-\d+$", "", slug), src_code)]
            for cand_slug, cand_code in candidates:
                fn = slug_map.get((cand_slug, cand_code))
                if fn:
                    conn.execute(
                        "UPDATE decks SET source_precon_file_name = ? WHERE deck_id = ?",
                        (fn, d["deck_id"]),
                    )
                    break

    # 2. Fold ledger deconstructed>0 rows into is_deconstructed=1 deck rows.
    # The ledger may not exist if a fresh DB jumped straight to V10 with no V7
    # data; guard the read.
    try:
        ledger_rows = conn.execute(
            "SELECT file_name, constructed_qty, deconstructed_qty FROM precon_ledger"
        ).fetchall()
    except sqlite3.OperationalError:
        ledger_rows = []
    for lr in ledger_rows:
        fn = lr["file_name"]
        decon = lr["deconstructed_qty"] or 0
        if decon <= 0:
            continue
        # How many deconstructed deck rows already exist for this fileName
        # (should be 0 pre-migration, but stay idempotent).
        have = conn.execute(
            "SELECT COUNT(*) AS n FROM decks "
            "WHERE source_precon_file_name = ? AND is_deconstructed = 1",
            (fn,),
        ).fetchone()["n"]
        need = decon - have
        if need <= 0:
            continue
        # Derive a base slug + set code from the fileName (Words_CODE). We can't
        # rebuild the recipe offline, so create marker deck rows carrying the
        # fileName + is_deconstructed=1 so the count is faithful; the recipe can
        # be repopulated by a later `mm deck import-precon` if desired.
        base = fn.rsplit("_", 1)[0]
        code = fn.rsplit("_", 1)[1].lower() if "_" in fn else None
        # Humanize the CamelCase base into a slug stub.
        import re
        stub = re.sub(r"(?<!^)(?=[A-Z])", "-", base).lower()
        now = _utcnow_iso()
        for k in range(need):
            slug = f"decon:{stub}-{code}" + (f"-{k + 2}" if (have + k) > 0 else "")
            # Ensure slug uniqueness (decon: namespace keeps it clear of real decks).
            if conn.execute("SELECT 1 FROM decks WHERE slug = ?", (slug,)).fetchone():
                continue
            conn.execute(
                "INSERT INTO decks (slug, name, source_set_code, "
                "source_precon_file_name, is_deconstructed, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 1, ?, ?)",
                (slug, base, code, fn, now, now),
            )

    # 3. Drop the ledger — decks is now the single source of truth.
    conn.execute("DROP TABLE IF EXISTS precon_ledger")


# ---------- V11 Python post-migration ----------

def _run_v11_python_migration(conn: sqlite3.Connection) -> None:
    """Backfill ``decks.precon_state`` from the old ``is_deconstructed`` boolean.

    0 → 'built', 1 → 'deconstructed'. No 'pool' rows exist pre-migration (that
    state is new in V11), so this is a pure 2→named remap. ``precon_state`` was
    added with DEFAULT 'built', so only the ``is_deconstructed=1`` rows need an
    UPDATE; do it explicitly for clarity + idempotency. Offline-safe (no
    network).
    """
    conn.execute(
        "UPDATE decks SET precon_state = 'deconstructed' WHERE is_deconstructed = 1"
    )


def _run_v15_python_migration(conn: sqlite3.Connection) -> None:
    """Two one-time data fixes for the V14 token-tracking rollout.

    1. Re-derive ``cards.is_token`` for the broadened classification
       (``util.TOKEN_LAYOUTS`` = token/double_faced_token/emblem). The V14 change
       only set the wider value at sync-time, so rows synced earlier keep the
       narrow value; missing-set's is_token guard would let stale emblems /
       double-faced tokens leak until a re-sync. Set it authoritatively from
       ``cards.layout`` here (both the =1 and =0 directions, so it's exact).
    2. Move any precon tokens still mis-filed on the ``'main'`` board (imported
       before V14 had a ``'token'`` board) to ``'token'`` via
       ``decks.backfill_token_board``. Idempotent; runs on the same connection.

    Offline-safe (no network). Runs after the (empty) V15 SQL.

    NOTE: ``cards`` does NOT store Scryfall ``layout`` (only ``type_line`` +
    the derived ``is_token``), so we re-derive from the stored ``type_line``:
    tokens carry "Token" in the type line (incl. double_faced_token) and emblems
    carry "Emblem" — the same set the layout-based projection produces. Only
    fixes rows that disagree (idempotent); a later ``mm set sync`` re-asserts the
    authoritative layout-based value.
    """
    conn.execute(
        "UPDATE cards SET is_token = 1 "
        "WHERE is_token != 1 AND (type_line LIKE '%Token%' OR type_line LIKE '%Emblem%')"
    )
    # Move pre-V14 precon tokens off the 'main' board (relies on is_token, which
    # the step above just corrected on this same connection).
    from . import decks as _decks
    _decks.backfill_token_board(conn=conn)


# ---------- V17 Python post-migration ----------

def _run_v17_python_migration(conn: sqlite3.Connection) -> None:
    """Give every existing deck an SCD-2 v1 version and point the deck at it.

    Runs AFTER the V17 SQL (which created ``deck_versions`` + added
    ``decks.current_version_id``) and BEFORE V18 (which re-homes ``deck_cards``
    onto ``deck_versions`` by joining on ``version_number = 1``). For each deck
    with no version yet, INSERT a v1 row and stamp ``current_version_id``:

      - status='tuned'  : existing decks are settled lists, not in-progress
        brews. (A user can flip one back to 'brew' with ``mm deck status``.)
      - is_current=1, effective_from = decks.created_at, effective_to = NULL.
      - legality_report / suggested_bracket / bracket_detail left NULL (they're
        written only when a version is explicitly finalized).

    Idempotent: skips any deck that already has a version row (guards a re-run).
    Offline-safe (no network).
    """
    decks = conn.execute(
        "SELECT deck_id, created_at FROM decks "
        "WHERE deck_id NOT IN (SELECT deck_id FROM deck_versions)"
    ).fetchall()
    for d in decks:
        created = d["created_at"] or _utcnow_iso()
        cur = conn.execute(
            "INSERT INTO deck_versions "
            "(deck_id, version_number, status, is_current, effective_from, "
            " effective_to, change_reason, created_at) "
            "VALUES (?, 1, 'tuned', 1, ?, NULL, ?, ?)",
            (d["deck_id"], created, "initial version (v17 backfill)", created),
        )
        conn.execute(
            "UPDATE decks SET current_version_id = ? WHERE deck_id = ?",
            (cur.lastrowid, d["deck_id"]),
        )


_PYTHON_HOOKS = {
    4: _run_v4_python_migration,
    10: _run_v10_python_migration,
    11: _run_v11_python_migration,
    15: _run_v15_python_migration,
    17: _run_v17_python_migration,
    35: _run_v35_python_migration,
}
# Hooks that must run inside their migration's foreign_keys=OFF window.
_FK_OFF_HOOKS = {
    36: _run_v36_python_migration,
}


def _utcnow_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------- snapshots, restore, integrity ----------

def _check_integrity(path: Path) -> str:
    """Run ``PRAGMA integrity_check`` against ``path``. Returns 'ok' or the
    first integrity-check message (which is what SQLite emits when a problem
    is found)."""
    conn = sqlite3.connect(str(path))
    try:
        row = conn.execute("PRAGMA integrity_check").fetchone()
        return row[0] if row else "(no result)"
    finally:
        conn.close()


def snapshot(*, label: str | None = None, dest: Path | None = None,
             src: Path | None = None) -> Path:
    """Copy the active DB (or ``src``) to a timestamped backup in ``db/bak/``
    (``<src dir>/bak/`` for an explicit ``src``).

    Default destination: ``db/bak/<live>.bak-<YYYY-MM-DD-HHMMSS>[-<label>]``.
    ``label`` is a short slug recorded in the filename so future-you can tell
    snapshots apart (e.g. ``"pre-v4"``).

    Verifies the copy with ``PRAGMA integrity_check`` before returning. If
    integrity fails, deletes the bad copy and raises.

    IMPORTANT: call this OUTSIDE any active ``connect()`` context. Taking a
    snapshot while a writer is mid-transaction can capture an inconsistent
    state.

    In the split layout (no ``src``) both files are copied as ONE pair — see
    :func:`_snapshot_split` — and the pair's directory is returned.
    """
    if src is None and (lay := layout()).kind == "split":
        return _snapshot_split(lay, label=label, dest=dest)
    bdir = bak_dir() if src is None else Path(src).parent / BAK_SUBDIR
    src = db_path() if src is None else Path(src)
    if not src.exists():
        raise FileNotFoundError(f"no DB to snapshot at {src}")
    if dest is None:
        ts = datetime.now().strftime("%Y-%m-%d-%H%M%S")
        suffix = f"-{label}" if label else ""
        dest = bdir / f"{src.name}.bak-{ts}{suffix}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if is_wal(src):
        backup_file(src, dest)  # a WAL file's latest commits may live only in its -wal
    else:
        shutil.copy2(src, dest)
    result = _check_integrity(dest)
    if result != "ok":
        try:
            dest.unlink()
        except OSError:
            pass
        raise RuntimeError(f"snapshot integrity check failed: {result}")
    return dest


def restore(backup_path: Path) -> Path:
    """Replace the active DB with ``backup_path``.

    The current live DB is moved to ``db/replaced/<live>.replaced-<timestamp>``
    rather than deleted, so a mistaken restore is itself recoverable. Returns
    the path the old live DB was moved to (or ``None`` if there was no live DB).

    Refuses to run if ``backup_path`` doesn't exist or fails integrity check.
    """
    backup_path = Path(backup_path)
    if not backup_path.exists():
        raise FileNotFoundError(f"backup not found: {backup_path}")
    if (lay := layout()).kind == "split":
        return _restore_split(lay, backup_path)
    result = _check_integrity(backup_path)
    if result != "ok":
        raise RuntimeError(f"refusing to restore: backup failed integrity check: {result}")

    live = db_path()
    replaced: Path | None = None
    if live.exists():
        ts = datetime.now().strftime("%Y-%m-%d-%H%M%S")
        rdir = replaced_dir()
        rdir.mkdir(parents=True, exist_ok=True)
        replaced = rdir / f"{live.name}.replaced-{ts}"
        live.rename(replaced)
    shutil.copy2(backup_path, live)
    return replaced  # type: ignore[return-value]


def list_snapshots() -> list[Path]:
    """Return snapshot files in ``db/bak/``, newest first (split layout: the
    pair directories holding this user's file)."""
    if (lay := layout()).kind == "split":
        bdir = _split_data_dir(lay) / BAK_SUBDIR
        rel = _split_rel(lay)
        pairs = [p for p in bdir.glob(f"{SPLIT_SNAPSHOT_PREFIX}*")
                 if p.is_dir() and not p.name.endswith(".partial") and (p / rel["user"]).is_file()]
        pairs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return pairs
    live = db_path()
    bdir = bak_dir()
    if not bdir.exists():
        return []
    candidates = list(bdir.glob(f"{live.name}.bak-*"))
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates


def prune_snapshots(*, keep: int = 3, apply: bool = False) -> tuple[list[Path], int]:
    """Old whole-DB backups beyond the newest ``keep`` (they're 0.5 GB+ each and
    older ones predate today's schema). Returns ``(paths, bytes)``; deletes them
    only with ``apply``."""
    if keep < 1:
        raise ValueError("keep at least one snapshot")
    doomed = list_snapshots()[keep:]
    freed = sum(snapshot_size(p) for p in doomed)
    if apply:
        for p in doomed:
            shutil.rmtree(p) if p.is_dir() else p.unlink()
    return doomed, freed


def backup_file(src: Path, dst: Path) -> None:
    """Copy one SQLite file with the backup API (consistent even with a pending -wal)."""
    s, d = sqlite3.connect(str(src)), sqlite3.connect(str(dst))
    try:
        s.backup(d)
    finally:
        s.close()
        d.close()


def is_wal(path: Path) -> bool:
    """The file is in WAL mode (header bytes 18–19 = 2, the persistent marker
    ``PRAGMA journal_mode=WAL`` writes) — read without opening a connection."""
    try:
        with open(path, "rb") as f:
            head = f.read(20)
    except OSError:
        return False
    return len(head) == 20 and head[:16] == b"SQLite format 3\x00" and head[18] == 2 and head[19] == 2


def snapshot_size(path: Path) -> int:
    """Bytes in a snapshot (a file, or a split pair directory)."""
    path = Path(path)
    if path.is_dir():
        return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
    return path.stat().st_size


# ---------- split-layout snapshots (Phase 3 §25.4 step 3) ----------

SPLIT_SNAPSHOT_PREFIX = "split.bak-"
_SIDECAR_SUFFIXES = ("-journal", "-wal", "-shm")


def sidecars(path: Path) -> list[Path]:
    """The journal/WAL sidecars of ``path`` that exist (present = possibly open)."""
    return [p for p in (path.with_name(path.name + s) for s in _SIDECAR_SUFFIXES) if p.exists()]


def _split_data_dir(lay: _layout.Layout) -> Path:
    return lay.catalog.parent


def _split_rel(lay: _layout.Layout) -> dict[str, str]:
    """Each file's path inside a pair directory (mirrors the data dir)."""
    return {"catalog": _layout.CATALOG_FILENAME, "user": f"{_layout.USERS_SUBDIR}/{lay.path.name}"}


def _snapshot_split(lay: _layout.Layout, *, label: str | None, dest: Path | None) -> Path:
    """Copy the catalog + this user's file into ONE timestamped pair directory,
    ``<data dir>/bak/split.bak-<ts>[-label]/{catalog.db, users/<user>.db}``.

    Both copies are taken while a write lock (``BEGIN IMMEDIATE`` across both
    files) keeps other writers out, so the pair is consistent; each copy uses
    SQLite's backup API (WAL-safe) and must pass ``integrity_check``. Built
    under ``<name>.partial`` and renamed when complete.
    """
    live = {"catalog": lay.catalog, "user": lay.path}
    for what, f in live.items():
        if not f.is_file():
            raise FileNotFoundError(f"no {what} DB to snapshot at {f}")
    if dest is None:
        ts = datetime.now().strftime("%Y-%m-%d-%H%M%S")
        dest = _split_data_dir(lay) / BAK_SUBDIR / f"{SPLIT_SNAPSHOT_PREFIX}{ts}{f'-{label}' if label else ''}"
    dest = Path(dest)
    if dest.exists():
        raise FileExistsError(f"snapshot already exists: {dest}")
    partial = dest.with_name(dest.name + ".partial")
    shutil.rmtree(partial, ignore_errors=True)
    rel = _split_rel(lay)
    # mode=rw never creates: a user file removed since the check above is an error, not a new empty file.
    hold = sqlite3.connect(lay.path.resolve().as_uri() + "?mode=rw", uri=True, isolation_level=None)
    try:
        hold.execute(f"ATTACH DATABASE ? AS {_layout.CATALOG_SCHEMA}", (lay.catalog.resolve().as_uri() + "?mode=rw",))
        hold.execute("BEGIN IMMEDIATE")  # writers wait; readers (the backups below) don't
        for what, f in live.items():
            out = partial / rel[what]
            out.parent.mkdir(parents=True, exist_ok=True)
            backup_file(f, out)
            if (result := _check_integrity(out)) != "ok":
                raise RuntimeError(f"snapshot integrity check failed ({what}): {result}")
        hold.execute("ROLLBACK")
        partial.rename(dest)
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise
    finally:
        hold.close()
    return dest


def _restore_split(lay: _layout.Layout, pair: Path) -> Path | None:
    """Replace the live catalog + user file with a pair snapshot.

    The live files (and any journal/WAL sidecars) move to
    ``<data dir>/replaced/split.replaced-<ts>/`` first, so a mistaken restore
    is itself recoverable. Returns that directory (``None`` if nothing was live).
    """
    if not pair.is_dir():
        raise ValueError(f"split layout: restore takes a pair snapshot directory "
                         f"(see `mm db snapshots`), not {pair}")
    rel = _split_rel(lay)
    for what, r in rel.items():
        f = pair / r
        if not f.is_file():
            raise FileNotFoundError(f"pair snapshot {pair} has no {what} DB at {r}")
        if (result := _check_integrity(f)) != "ok":
            raise RuntimeError(f"refusing to restore: {what} backup failed integrity check: {result}")
    live = {"catalog": lay.catalog, "user": lay.path}
    ts = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    replaced = _split_data_dir(lay) / REPLACED_SUBDIR / f"split.replaced-{ts}"
    moved = False
    for what, f in live.items():
        for p in (f, *(f.with_name(f.name + s) for s in _SIDECAR_SUFFIXES)):
            if p.exists():
                target = replaced / rel[what]
                target.parent.mkdir(parents=True, exist_ok=True)
                p.rename(target.with_name(p.name))
                moved = True
    for what, f in live.items():
        f.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(pair / rel[what], f)
    return replaced if moved else None


# ---------- card upserts ----------

def upsert_card(conn: sqlite3.Connection, card: dict,
                *, priced_at: str | None = None) -> None:
    """Insert or update a single Scryfall card row.

    ``priced_at`` stamps ``prices_updated_at`` with the moment the price was
    fetched (defaults to now). Callers syncing a whole set should compute ONE
    timestamp per run and pass it to every card, so a batch shares a coherent
    fetch time (see ``sets.sync``)."""
    conn.execute(
        """
        INSERT INTO cards (
            scryfall_id, oracle_id, name, set_code, collector_number,
            rarity, mana_cost, cmc, type_line, colors, color_identity,
            prices_usd, prices_usd_foil, prices_updated_at,
            image_uri, scryfall_uri, is_promo, is_token,
            frame_effects, finishes, oracle_text,
            flavor_name, promo_types, border_color, full_art,
            security_stamp, is_reskin,
            legalities, keywords, game_changer, released_at, illustration_id,
            tcgplayer_id, tcgplayer_etched_id, layout, back_image_uri
        ) VALUES (
            :scryfall_id, :oracle_id, :name, :set_code, :collector_number,
            :rarity, :mana_cost, :cmc, :type_line, :colors, :color_identity,
            :prices_usd, :prices_usd_foil, :prices_updated_at,
            :image_uri, :scryfall_uri, :is_promo, :is_token,
            :frame_effects, :finishes, :oracle_text,
            :flavor_name, :promo_types, :border_color, :full_art,
            :security_stamp, :is_reskin,
            :legalities, :keywords, :game_changer, :released_at, :illustration_id,
            :tcgplayer_id, :tcgplayer_etched_id, :layout, :back_image_uri
        )
        ON CONFLICT(scryfall_id) DO UPDATE SET
            oracle_id          = excluded.oracle_id,
            name               = excluded.name,
            set_code           = excluded.set_code,
            collector_number   = excluded.collector_number,
            rarity             = excluded.rarity,
            mana_cost          = excluded.mana_cost,
            cmc                = excluded.cmc,
            type_line          = excluded.type_line,
            colors             = excluded.colors,
            color_identity     = excluded.color_identity,
            prices_usd         = excluded.prices_usd,
            prices_usd_foil    = excluded.prices_usd_foil,
            prices_updated_at  = excluded.prices_updated_at,
            image_uri          = excluded.image_uri,
            scryfall_uri       = excluded.scryfall_uri,
            is_promo           = excluded.is_promo,
            is_token           = excluded.is_token,
            frame_effects      = excluded.frame_effects,
            finishes           = excluded.finishes,
            oracle_text        = excluded.oracle_text,
            flavor_name        = excluded.flavor_name,
            promo_types        = excluded.promo_types,
            border_color       = excluded.border_color,
            full_art           = excluded.full_art,
            security_stamp     = excluded.security_stamp,
            is_reskin          = excluded.is_reskin,
            legalities         = excluded.legalities,
            keywords           = excluded.keywords,
            game_changer       = excluded.game_changer,
            released_at        = COALESCE(excluded.released_at, cards.released_at),
            illustration_id    = COALESCE(excluded.illustration_id, cards.illustration_id),
            tcgplayer_id       = COALESCE(excluded.tcgplayer_id, cards.tcgplayer_id),
            tcgplayer_etched_id = COALESCE(excluded.tcgplayer_etched_id, cards.tcgplayer_etched_id),
            layout             = COALESCE(excluded.layout, cards.layout),
            -- a payload that names its layout knows its faces: take its back
            -- (even none), so a Scryfall change to face 2 never leaves a stale one
            back_image_uri     = CASE WHEN excluded.layout IS NOT NULL
                                      THEN excluded.back_image_uri
                                      ELSE cards.back_image_uri END
        """,
        _card_row(card, priced_at=priced_at),
    )
    known = getattr(conn, "known_cards", None)
    if known is not None:
        known.add(card["id"])  # this connection now holds it (see require_cards)


def upsert_cards(conn: sqlite3.Connection, cards: Iterable[dict],
                 *, priced_at: str | None = None) -> int:
    """Upsert many cards, sharing one ``priced_at`` fetch timestamp across the
    batch (defaults to a single now-stamp computed here)."""
    stamp = priced_at or _utcnow_iso()
    n = 0
    for c in cards:
        upsert_card(conn, c, priced_at=stamp)
        n += 1
    return n


def card_illustration_id(card: dict) -> str | None:
    """A Scryfall card's ``illustration_id``: top level, else ``card_faces[0]``
    (multi-face layouts). Shared by the upsert projection and the backfill."""
    return card.get("illustration_id") or ((card.get("card_faces") or [{}])[0] or {}).get("illustration_id")


def card_back_image(card: dict) -> str | None:
    """Face 2's image for two-image layouts (transform, modal_dfc, reversible…):
    only when the card has NO top-level ``image_uris`` and ``card_faces[1]``
    carries its own. Split/adventure/flip cards share one image → None."""
    if card.get("image_uris"):
        return None
    faces = card.get("card_faces") or []
    if len(faces) < 2:
        return None
    uris = (faces[1] or {}).get("image_uris") or {}
    return uris.get("normal") or uris.get("large")


def _card_row(c: dict, *, priced_at: str | None = None) -> dict:
    """Project a raw Scryfall card JSON into our row schema.

    ``prices_updated_at`` is stamped with ``priced_at`` (the fetch moment),
    defaulting to now — NOT the card's ``released_at`` (the old proxy, which made
    staleness undetectable)."""
    def f(key: str, default=None):
        return c.get(key, default)

    prices = f("prices") or {}
    image_uris = f("image_uris") or {}
    # for double-faced cards image_uris may live on card_faces[0]
    if not image_uris and f("card_faces"):
        image_uris = (c["card_faces"][0] or {}).get("image_uris") or {}

    def usd(v):
        try:
            return float(v) if v is not None else None
        except (TypeError, ValueError):
            return None

    promo_types = f("promo_types") or []
    # ``flavor_name`` lives on card_faces[0] for split / double-faced cards,
    # mirroring the image_uris pattern. Hoisted out of the dict body so
    # ``is_reskin`` can use the same merged value.
    flavor_name = (
        f("flavor_name")
        or ((c.get("card_faces") or [{}])[0] or {}).get("flavor_name")
    )
    return {
        "scryfall_id":      f("id"),
        "oracle_id":        f("oracle_id"),
        "name":             f("name"),
        "set_code":         (f("set") or "").lower(),
        "collector_number": f("collector_number"),
        "rarity":           f("rarity") or "common",
        "mana_cost":        f("mana_cost"),
        "cmc":              f("cmc"),
        "type_line":        f("type_line"),
        "colors":           json.dumps(f("colors") or []),
        "color_identity":   json.dumps(f("color_identity") or []),
        "prices_usd":       usd(prices.get("usd")),
        "prices_usd_foil":  usd(prices.get("usd_foil")),
        "prices_updated_at": priced_at or _utcnow_iso(),  # fetch time, not release date
        "image_uri":        image_uris.get("normal") or image_uris.get("large"),
        "scryfall_uri":     f("scryfall_uri"),
        "is_promo":         1 if f("promo") else 0,
        "is_token":         1 if _util.is_token_layout(f("layout")) else 0,
        "frame_effects":    json.dumps(f("frame_effects") or []),
        "finishes":         json.dumps(f("finishes") or []),
        "oracle_text":      f("oracle_text"),
        # V1.3 — UB awareness fields. ``flavor_name`` lives on card_faces[0]
        # for split / double-faced cards, mirroring the image_uris pattern
        # already used above.
        "flavor_name":      flavor_name,
        "promo_types":      json.dumps(promo_types),
        "border_color":     f("border_color"),
        "full_art":         1 if f("full_art") else 0,
        "security_stamp":   f("security_stamp"),
        # is_reskin: a printing where the visible name differs from the oracle
        # name OR the printing carries the formal masterpiece-sheet tag. Two
        # signals, unioned, because each catches cases the other misses:
        #   - `sourcematerial in promo_types` catches the FCA/MAR/PZA/TLE
        #     bonus sheets even when the card kept its oracle name (e.g.
        #     MAR Wedding Ring kept "Wedding Ring" but is still a reskin).
        #   - `flavor_name is not None` catches SLD UB drops and other
        #     printings that rename without using the masterpiece tag
        #     (e.g. SLD 1858 oracle "Day of Judgment" / flavor "Spira's
        #     Punishment", promo_types ["ffx","universesbeyond"]).
        # See docs/scryfall-set-families-and-bonus-sheets.md §4a.
        "is_reskin":        1 if ("sourcematerial" in promo_types or flavor_name) else 0,
        # V16 — deck-legality + Commander-bracket source fields. legalities and
        # keywords are stored as JSON TEXT (queried/decoded by legality.py /
        # brackets.py); game_changer mirrors Scryfall's boolean 1:1 (deliberate
        # exception to the is_/has_ convention — see docs/data-model.md).
        "legalities":       json.dumps(f("legalities") or {}),
        "keywords":         json.dumps(f("keywords") or []),
        "game_changer":     1 if f("game_changer") else 0,
        "released_at":      f("released_at"),
        # V30 — the artwork id; multi-face cards carry it per face.
        "illustration_id":  card_illustration_id(c),
        # V38 — TCGplayer product ids (the price-history archive join key).
        "tcgplayer_id":        f("tcgplayer_id"),
        "tcgplayer_etched_id": f("tcgplayer_etched_id"),
        # V39 — Scryfall layout + face 2's image (two-image layouts only).
        "layout":              f("layout"),
        "back_image_uri":      card_back_image(c),
    }


# ---------- list helpers ----------

def upsert_list(conn: sqlite3.Connection, label: str, *, kind: str = "other",
                source: str = "manual", notes: str | None = None) -> None:
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    conn.execute(
        """
        INSERT INTO lists (label, kind, source, created_at, updated_at, notes)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(label) DO UPDATE SET
            kind = excluded.kind,
            source = excluded.source,
            updated_at = excluded.updated_at,
            notes = COALESCE(excluded.notes, lists.notes)
        """,
        (label, kind, source, now, now, notes),
    )


def upsert_list_row(conn: sqlite3.Connection, label: str, scryfall_id: str,
                    finish: str, quantity: int, *,
                    priority: int | None = None, notes: str | None = None) -> None:
    if quantity == 0:
        conn.execute(
            "DELETE FROM list_rows WHERE label = ? AND scryfall_id = ? AND finish = ?",
            (label, scryfall_id, finish),
        )
        return
    conn.execute(
        """
        INSERT INTO list_rows (label, scryfall_id, finish, quantity, priority, notes)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(label, scryfall_id, finish) DO UPDATE SET
            quantity = excluded.quantity,
            priority = COALESCE(excluded.priority, list_rows.priority),
            notes    = COALESCE(excluded.notes, list_rows.notes)
        """,
        (label, scryfall_id, finish, quantity, priority, notes),
    )


def record_import(conn: sqlite3.Connection, command: str, source_path: str | None,
                  rows_changed: int) -> None:
    from datetime import datetime, timezone
    conn.execute(
        "INSERT INTO imports (command, source_path, rows_changed, at) VALUES (?, ?, ?, ?)",
        (command, source_path, rows_changed,
         datetime.now(timezone.utc).isoformat(timespec="seconds")),
    )


# NOTE: record_ingest_log / find_ingest_log_by_hash were removed in V19. The
# ingest_log table was subsumed by ingest_events + inventory_events (the
# provenance ledger); all write paths now route through the `ingest` module
# (ingest.open_ingest_event / create_event / record_delta / find_events_by_sha).

