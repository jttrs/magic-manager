"""Scryfall Tagger oracle tags (V28): migration, offline sync, roll-up, compare
enrichment, CLI relay + job spec.

The fixture ``fixtures/scryfall_tags/oracle_tags_sample.jsonl`` is a RECORDED
excerpt of Scryfall's real ``oracle_tags`` bulk file (2026-10-04): 12 real tags
(real UUIDs + hierarchy) with taggings trimmed to three cards — Sol Ring, Wrath
of God, Swords to Plowshares. ``scryfall.bulk_file`` is monkeypatched to return
a gzip copy of it, so no wrapper/HTTP is touched.
"""
from __future__ import annotations

import gzip
import json
import shutil
from pathlib import Path

import pytest

from magic_manager import config, db, scryfall, scryfall_tags

FIXTURE = Path(__file__).parent / "fixtures" / "scryfall_tags" / "oracle_tags_sample.jsonl"

SOL_RING = "6ad8011d-3471-4369-9d68-b264cc027487"
WRATH = "34515b16-c9a4-4f98-8c77-416a7a523407"
SWORDS = "b1544f21-7e98-461b-aed5-e748b0168c52"
RAMP = "2f3e4ad7-5e60-41b4-bdbc-653f16869cf6"
MANA_ROCK = "523a4f29-25ee-483c-8123-a8e62b62af5a"
MANA_PRODUCER = "5f1260dd-e1dc-435a-a9ff-ce7172b7a5cd"


@pytest.fixture
def bulk(tmp_path, monkeypatch):
    """Serve the fixture as the daily bulk file; returns a setter to swap files."""
    calls = {"n": 0, "refresh": []}
    state = {}

    def _write(name: str, rows: list[dict] | None = None) -> Path:
        p = tmp_path / f"oracle_tags--oracle-tags-{name}.jsonl.gz"
        with gzip.open(p, "wt", encoding="utf-8") as f:
            if rows is None:
                shutil.copyfileobj(open(FIXTURE, encoding="utf-8"), f)
            else:
                f.write("\n".join(json.dumps(r) for r in rows))
        state["path"] = p
        return p

    def fake_bulk_file(bulk_type, *, refresh=False):
        if bulk_type == "art_tags":  # `tags sync` / the job sync both kinds
            p = tmp_path / "art_tags--art-tags-20261004090119.jsonl.gz"
            with gzip.open(p, "wt", encoding="utf-8") as f:
                f.write("")
            return p
        assert bulk_type == "oracle_tags"
        calls["n"] += 1
        calls["refresh"].append(refresh)
        return state["path"]

    monkeypatch.setattr(scryfall, "bulk_file", fake_bulk_file)
    _write("20261004090034")
    return {"write": _write, "calls": calls}


def _fixture_rows() -> list[dict]:
    return [json.loads(line) for line in FIXTURE.read_text().splitlines() if line.strip()]


# ---------- V28 ----------

def test_v28_tables_exist(tmp_db):
    with db.connect() as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        idx = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        v = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
    assert {"scryfall_tags", "card_oracle_tags"} <= tables
    assert "card_oracle_tags_tag_idx" in idx
    assert v == db.CURRENT_VERSION == 40


# ---------- sync ----------

def test_sync_ingests_fixture_and_is_idempotent(tmp_db, bulk):
    res = scryfall_tags.sync()
    assert (res.tags, res.taggings, res.skipped) == (12, 9, False)
    assert res.updated_at == "2026-10-04T09:00:34+00:00"
    # Same daily file again → skipped, nothing rewritten.
    again = scryfall_tags.sync()
    assert again.skipped and (again.tags, again.taggings) == (12, 9)
    # refresh forces a rewrite (same counts — full re-derive, no dupes).
    forced = scryfall_tags.sync(refresh=True)
    assert not forced.skipped and (forced.tags, forced.taggings) == (12, 9)
    assert bulk["calls"]["refresh"] == [False, False, True]
    with db.connect() as conn:
        parents = json.loads(conn.execute(
            "SELECT parent_ids FROM scryfall_tags WHERE id = ?", (MANA_ROCK,)).fetchone()[0])
    assert MANA_PRODUCER in parents  # mana-rock ⊂ mana-producer ⊂ ramp


def test_new_daily_file_replaces_stale_taggings(tmp_db, bulk):
    scryfall_tags.sync()
    rows = _fixture_rows()
    for t in rows:  # upstream untagged Sol Ring from mana-rock
        if t["id"] == MANA_ROCK:
            t["taggings"] = []
    bulk["write"]("20261005090000", rows)
    res = scryfall_tags.sync()
    assert not res.skipped and res.taggings == 8
    assert "ramp" not in scryfall_tags.roll_up([SOL_RING]).get(SOL_RING, [])


def test_load_bulk_accepts_json_array(tmp_path):
    p = tmp_path / "tags.json"
    p.write_text(json.dumps(_fixture_rows()))
    assert len(scryfall_tags.load_bulk(p)) == 12


# ---------- hierarchy + roll-up ----------

def test_descendants_and_roll_up_through_hierarchy(tmp_db, bulk):
    scryfall_tags.sync()
    assert {MANA_PRODUCER, MANA_ROCK} <= scryfall_tags.descendants(RAMP)
    assert RAMP not in scryfall_tags.descendants(RAMP)
    up = scryfall_tags.roll_up([SOL_RING, WRATH, SWORDS, "no-such-oracle"])
    # Sol Ring is tagged only `mana-rock` (+ meta) → the Ramp umbrella AND the
    # narrower Mana rocks root, config order.
    assert up[SOL_RING] == ["ramp", "mana-rock"]
    # Wrath is a `sweeper` (child of removal) → Removal AND Board wipe, config order.
    assert up[WRATH] == ["removal", "board-wipe"]
    assert up[SWORDS] == ["removal", "lifegain"]
    assert "no-such-oracle" not in up


def _store(*rows: tuple[str, str], full: bool = True) -> None:
    """Store function rows; ``full`` gives every id the roots name a card, as a sync does."""
    if full:
        rows += tuple((f, "filler") for r in config.function_tags()["roots"] for f in r["functions"])
    with db.connect() as conn:
        conn.executemany("INSERT OR IGNORE INTO card_function_tags (function_id, oracle_id, direct) VALUES (?, ?, 1)", rows)


def test_card_functions_define_the_roots_once_synced(tmp_db, bulk):
    """Card functions win over a root's tags; a card with no Tagger tag still gets its roots."""
    scryfall_tags.sync()
    # As stored: a card's function rows include their parents.
    _store(("ramp.mana", SOL_RING), ("ramp.mana.rock", SOL_RING),
           ("removal.target", SWORDS), ("removal.target.exile", SWORDS),
           ("ramp.ritual", "untagged"), ("land.landfall", "no-root"))
    ids = [SOL_RING, WRATH, SWORDS, "untagged", "no-root", SOL_RING]
    up = scryfall_tags.roll_up(ids)
    assert up[SOL_RING] == ["ramp", "mana-rock"]
    assert up[SWORDS] == ["removal"]                # Tagger's `lifegain` no longer counts
    assert up[WRATH] == ["removal", "board-wipe"]   # no function stored: the kept `sweeper` tag
    assert up["untagged"] == ["ramp"] and "no-root" not in up
    summ = scryfall_tags.card_summaries(ids)
    assert {o: s.functions for o, s in summ.items()} == up
    assert summ["untagged"].tags == []
    # The preview tags stay Scryfall's.
    assert summ[SOL_RING].tags[0].slug == "mana-rock"


def test_a_root_the_stored_functions_dont_cover_stays_on_its_tags(tmp_db, bulk):
    """A table built before the catalog had a function must not drop that root's cards."""
    scryfall_tags.sync()
    _store(("ramp.mana.rock", WRATH), ("removal.target", SWORDS), full=False)
    up = scryfall_tags.roll_up([SOL_RING, WRATH, SWORDS])
    assert up[SOL_RING] == ["ramp"]                       # `ramp` lacks ids → tags
    assert up[WRATH] == ["mana-rock", "removal", "board-wipe"]
    assert up[SWORDS] == ["removal", "lifegain"]


def test_a_root_without_functions_stays_on_its_tags(tmp_db, bulk, monkeypatch):
    scryfall_tags.sync()
    _store(("ramp.mana", WRATH))
    tag = {"id": MANA_ROCK, "slug": "mana-rock"}
    cfg = {**config.function_tags(), "roots": [
        {"key": "tags", "label": "T", "functions": [], "tags": [tag]},
        {"key": "both", "label": "B", "functions": ["ramp.mana"], "tags": [{**tag, "keep": True}]},
        {"key": "fns", "label": "F", "functions": ["ramp.mana"], "tags": [tag]}]}
    monkeypatch.setattr(config, "function_tags", lambda **k: cfg)
    assert scryfall_tags.roll_up([SOL_RING, WRATH]) == {SOL_RING: ["tags", "both"], WRATH: ["both", "fns"]}


def test_groups_span_query_chunks(tmp_db, bulk):
    scryfall_tags.sync()
    ids = [f"o{i}" for i in range(2000)]
    _store(*(("draw.you", o) for o in ids))
    up = scryfall_tags.roll_up(ids)
    assert len(up) == 2000 and set(map(tuple, up.values())) == {("draw",)}


def test_function_root_falls_back_to_slug_when_uuid_renamed(tmp_db, bulk, monkeypatch):
    scryfall_tags.sync()
    cfg = config.function_tags()
    cfg = {**cfg, "roots": [{"key": "ramp", "label": "Ramp",
                             "tags": [{"id": "stale-uuid", "slug": "ramp"}]}]}
    monkeypatch.setattr(config, "function_tags", lambda **k: cfg)
    roots = scryfall_tags.function_roots()
    assert roots[0].key == "ramp" and MANA_ROCK in roots[0].tag_ids


def test_card_summaries_rank_and_exclude_meta(tmp_db, bulk):
    scryfall_tags.sync()
    summ = scryfall_tags.card_summaries([SOL_RING, WRATH])
    sol = [t.slug for t in summ[SOL_RING].tags]
    assert sol[0] == "mana-rock"                    # very_strong first
    assert "activated-ability" not in sol            # preview_exclude subtree
    wrath = [t.slug for t in summ[WRATH].tags]
    assert wrath[0] == "sweeper"
    # functional tag outranks a same-weight non-functional one
    assert wrath.index("removal-creature") < wrath.index("symmetrical")
    assert summ[WRATH].functions == ["removal", "board-wipe"]


def test_lookups_empty_before_sync(tmp_db):
    assert scryfall_tags.card_summaries([SOL_RING]) == {}
    assert scryfall_tags.roll_up([SOL_RING]) == {}
    assert scryfall_tags.status()["source"] is None


# ---------- config ----------

def test_function_tags_toml_matches_baked_default(tmp_path):
    from_file = config.function_tags()
    baked = config.function_tags(override=tmp_path)  # empty dir → defaults
    assert from_file == baked
    keys = [r["key"] for r in baked["roots"]]
    assert keys == ["ramp", "mana-rock", "mana-creature", "land-ramp", "draw",
                    "cantrip", "removal", "board-wipe", "burn", "counterspell",
                    "discard", "tutor", "recursion", "reanimation", "mill",
                    "graveyard-hate", "protection", "blink", "token-maker",
                    "counters", "anthem", "combat-trick", "evasion", "haste",
                    "extra-combat", "sac-outlet", "death-trigger", "lifegain",
                    "cost-reduction", "mana-sink", "utility-land"]
    assert len(set(keys)) == len(keys)


def test_function_roots_name_real_card_functions():
    """Every id exists, only the five roots the catalog can't define lack one,
    every root keeps tags for an unsynced database, and a narrower root sits
    inside its umbrella."""
    from magic_manager import card_functions

    known = card_functions.load_catalog().functions
    roots = {r["key"]: r for r in config.function_tags()["roots"]}
    assert [f for r in roots.values() for f in r["functions"] if f not in known] == []
    assert {k for k, r in roots.items() if not r["functions"]} == {
        "cantrip", "combat-trick", "extra-combat", "mana-sink", "utility-land"}
    assert all(r["tags"] for r in roots.values())

    def inside(f: str, group: list[str]) -> bool:
        return any(f == g or f.startswith(g + ".") for g in group)

    kept = {k: {t["slug"] for t in r["tags"] if t["keep"]} for k, r in roots.items()}
    assert "cantrip" in kept["draw"]
    for narrow, wide in (("mana-rock", "ramp"), ("mana-creature", "ramp"), ("land-ramp", "ramp"),
                         ("board-wipe", "removal"), ("reanimation", "recursion")):
        assert all(inside(f, roots[wide]["functions"]) for f in roots[narrow]["functions"]), narrow
        if narrow != "reanimation":  # Tagger's `reanimate` sits under recursion's tags
            assert kept[narrow] <= kept[wide], narrow


def test_real_cards_land_in_the_right_function_roots():
    """What each root's card functions catch, on real card text (tags left out)."""
    from magic_manager import card_functions

    corpus = Path(__file__).parent / "fixtures" / "card_functions" / "corpus_sample.jsonl"
    cards = card_functions.by_name(card_functions.corpus(corpus))
    catalog = card_functions.load_catalog()
    roots = [r for r in config.function_tags()["roots"] if r["functions"]]

    def groups(name: str) -> set[str]:
        got = {".".join(p[:n]) for f in card_functions.tag(cards[name.lower()], catalog)
               for p in [f.split(".")] for n in range(1, len(p) + 1)}
        return {r["key"] for r in roots if got & set(r["functions"])}

    assert {n: groups(n) for n in EXPECTED_ROOTS} == EXPECTED_ROOTS


EXPECTED_ROOTS: dict[str, set[str]] = {
    "Sol Ring": {"ramp", "mana-rock"},
    "Llanowar Elves": {"ramp", "mana-creature"},
    "Cultivate": {"ramp", "land-ramp", "tutor"},
    "Evolving Wilds": {"tutor"},       # trades itself for the land: not ramp
    "Cabaretti Courtyard": {"tutor", "lifegain"},
    "Field of Ruin": {"tutor", "removal"},
    "Demolition Field": {"tutor", "removal"},
    "Path to Exile": {"removal"},
    "Wrath of God": {"removal", "board-wipe"},
    "Diabolic Edict": {"removal"},
    "Lightning Bolt": {"removal", "burn"},
    "Lava Spike": {"burn"},
    "Counterspell": {"counterspell"},
    "Demonic Tutor": {"tutor"},
    "Divination": {"draw"},
    "Duress": {"discard"},
    "Raise Dead": {"recursion"},
    "Surgical Extraction": set(),      # graveyard hate, by its kept tag — not recursion
    "Tragic Slip": {"removal"},        # morbid is not a death trigger
    "Fog Bank": set(),                 # protects only itself
    "Fog": {"protection"},
    "Heroic Intervention": {"protection"},
    "Cloudshift": {"blink"},
    "Glorious Anthem": {"anthem"},
    "Zulaport Cutthroat": {"death-trigger", "lifegain"},
    "Hardened Scales": {"counters"},
    "Glimpse the Unthinkable": {"mill"},
    "Bojuka Bog": {"graveyard-hate"},
    "Lightning Greaves": {"haste", "protection"},
    "Goblin Electromancer": {"cost-reduction"},
}


# ---------- compare enrichment (one batched lookup) ----------

def test_compare_commanders_carries_functions_and_tags(tmp_db, bulk, fake_scryfall,
                                                       seed_cards, make_card, monkeypatch):
    from magic_manager import edhrec
    from test_edhrec import _cardview, _page

    scryfall_tags.sync()
    seed_cards([
        make_card(id="00000000-0000-0000-0000-0000000000a1", oracle_id=SOL_RING,
                  name="Sol Ring", type_line="Artifact"),
        make_card(id="00000000-0000-0000-0000-0000000000a2", oracle_id=WRATH,
                  name="Wrath of God", type_line="Sorcery", collector_number="2"),
    ])
    monkeypatch.setattr(edhrec, "resolve_oracle_card",
                        lambda ref: (ref, {"type_line": "Legendary Creature — Elf", "oracle_text": ""}))
    fake_scryfall(collection_found=[])
    pages = {
        "alpha": _page({"topcards": [_cardview("Sol Ring", "sol-ring", num_decks=9, potential_decks=10)]}),
        "beta": _page({"topcards": [_cardview("Wrath of God", "wrath-of-god", num_decks=5, potential_decks=10)]}),
    }
    monkeypatch.setattr(edhrec, "commander_page", lambda slug: dict(pages[slug]))
    calls = {"n": 0}
    real = scryfall_tags.card_summaries

    def counting(oids, **k):
        calls["n"] += 1
        return real(oids, **k)

    monkeypatch.setattr(scryfall_tags, "card_summaries", counting)
    res = edhrec.compare_commanders("Alpha", "Beta")
    by = {c.name: c for c in res.cards}
    assert calls["n"] == 1
    assert by["Sol Ring"].functions == ["ramp", "mana-rock"]
    assert by["Wrath of God"].functions == ["removal", "board-wipe"]
    assert by["Sol Ring"].oracle_tags[0] == {"id": MANA_ROCK, "slug": "mana-rock", "label": "mana rock"}

    from magic_manager.api import edhrec as edhrec_api
    out = edhrec_api.compare("Alpha", "Beta")
    assert [f.key for f in out.functions][:5] == ["ramp", "mana-rock", "mana-creature",
                                                  "land-ramp", "draw"]
    sol = next(c for c in out.cards if c.name == "Sol Ring")
    assert sol.functions == ["ramp", "mana-rock"] and sol.oracle_tags[0].slug == "mana-rock"


# ---------- CLI + job ----------

def test_cli_tags_sync_and_show(tmp_db, bulk, seed_cards, make_card):
    from typer.testing import CliRunner
    from magic_manager.cli import app

    seed_cards([make_card(oracle_id=SOL_RING, name="Sol Ring")])
    r = CliRunner().invoke(app, ["scryfall", "tags", "sync"])
    assert r.exit_code == 0, r.output
    assert "12 tags" in r.output
    r = CliRunner().invoke(app, ["scryfall", "tags", "show", "Sol Ring"])
    assert r.exit_code == 0, r.output
    assert "functions: ramp" in r.output


def test_sync_tags_job_spec(tmp_db, bulk):
    from magic_manager.api import jobs

    spec = jobs.get("scryfall.sync_tags")
    events = []
    res = spec.run(spec.input_model(), events.append)
    assert "12 tags" in res.summary and events
    assert res.artifacts[0].data["taggings"] == 9


def test_preview_keeps_functional_tag_even_under_meta_root(tmp_db, monkeypatch):
    rows = [
        {"id": "fn", "slug": "fn", "label": "fn", "child_ids": ["x"], "taggings": []},
        {"id": "meta", "slug": "meta", "label": "meta", "child_ids": ["x", "y"], "taggings": []},
        {"id": "x", "slug": "x", "label": "x", "parent_ids": ["fn", "meta"],
         "taggings": [{"oracle_id": "o1", "weight": "median"}]},
        {"id": "y", "slug": "y", "label": "y", "parent_ids": ["meta"],
         "taggings": [{"oracle_id": "o1", "weight": "median"}]},
    ]
    scryfall_tags.ingest(rows, source="t", updated_at=None)
    cfg = {"roots": [{"key": "f", "label": "F", "tags": [{"id": "fn", "slug": "fn"}]}],
           "preview_limit": 5, "preview_exclude": ["meta"]}
    monkeypatch.setattr(config, "function_tags", lambda **k: cfg)
    summ = scryfall_tags.card_summaries(["o1"])["o1"]
    assert summ.functions == ["f"]
    assert [t.slug for t in summ.tags] == ["x"]
