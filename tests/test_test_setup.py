"""The test setup itself: conftest's shortcuts (template DB, card-function cache) give what
the real code gives, and CI runs every pytest shard and every Playwright project."""
from __future__ import annotations

import re
import sqlite3
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from conftest import shard_items

from magic_manager import card_functions as cf
from magic_manager import db

ROOT = Path(__file__).resolve().parent.parent


def _first_connect(path, ensure) -> tuple:
    conn = sqlite3.connect(path, factory=db.Connection)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    ensure(conn)
    state = (conn.in_transaction, conn.execute("PRAGMA foreign_keys").fetchone()[0],
             conn.execute("SELECT version FROM schema_version").fetchone()[0])
    dump = list(conn.iterdump())
    conn.rollback()
    return state, dump, conn.execute("SELECT count(*) FROM schema_version").fetchone()[0]


def test_template_db_equals_a_migrated_one(_schema_template, tmp_path):
    """Same schema, rows and transaction state, before and after a rollback."""
    assert db._ensure_schema is not _schema_template
    fast = _first_connect(tmp_path / "fast.db", db._ensure_schema)
    assert fast == _first_connect(tmp_path / "real.db", _schema_template)


def test_cached_card_functions_answer_like_the_real_ones(_card_function_cache):
    """Same answers as the real functions, asked twice, and never a stale one: a catalog
    with any one thing changed that they read is worked out afresh."""
    real = _card_function_cache
    cards = [c for c in cf.corpus(ROOT / "tests/fixtures/card_functions/corpus_sample.jsonl")
             if "acrific" in str(c.faces)][:40]
    base = cf.load_catalog()
    fid = "sacrifice.outlet.activated"
    fam = base.families["sacrifice"]
    never = re.compile("(?!)")

    def with_fn(fid=fid, **kw):
        return replace(base, functions={**base.functions, fid: replace(base.functions[fid], **kw)})

    def with_family(**kw):
        return replace(base, families={**base.families, "sacrifice": replace(fam, **kw)})

    everything = cf.Rule("sentence", re.compile("."), "any")
    catalogs = [base, with_fn(match=(everything,)), with_fn(match=()), with_fn(exclude=(everything,)),
                with_fn(implies=(next(f for f in base.functions if f != fid),)),
                with_fn("sacrifice.forces.opponent", role="payoff"), with_fn(family="dies"),
                with_family(ignore=()), with_family(ignore=(everything,)), with_family(probe=never)]
    seen = []
    for catalog in catalogs * 2:
        answers = []
        for c in cards:
            tags = cf.tag(c, catalog)
            assert tags == real["tag"](c, catalog)
            hits, over = cf.explain(c, catalog, "sacrifice"), cf.overlaps(c, catalog, tags=tags)
            assert hits == real["explain"](c, catalog, "sacrifice")
            assert cf.explain(c, catalog, "dies") == real["explain"](c, catalog, "dies")
            assert over == real["overlaps"](c, catalog, tags=tags) == cf.overlaps(c, catalog)
            assert cf.overlaps(c, catalog, tags={}) == []
            answers.append((dict(tags), list(hits), list(over)))
            tags.clear(), hits.clear(), over.clear()    # a caller's edit must not reach the cache
        seen.append(answers)
    assert seen[:len(catalogs)] == seen[len(catalogs):]
    assert all(a != seen[0] for a in seen[1:len(catalogs)])     # every change changes an answer


def _ci_jobs() -> dict:
    return yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())["jobs"]


def _assert_every_shard(runs: list[str]) -> None:
    """``runs`` name shards 1..N of one N, each once (or one run is the whole suite)."""
    shards = [re.search(r"--shard[= ](\d+)/(\d+)", run) for run in runs]
    if shards == [None]:
        return
    assert len({s[2] for s in shards}) == 1
    assert sorted(int(s[1]) for s in shards) == list(range(1, int(shards[0][2]) + 1))


def test_ci_runs_every_playwright_project():
    """The e2e matrix names its projects and shards, so one it doesn't name would never run."""
    config = (ROOT / "web" / "playwright.config.ts").read_text()
    projects = set(re.findall(r"\bname: '([^']+)'", config))
    runs = [m["args"] for m in _ci_jobs()["e2e-shard"]["strategy"]["matrix"]["include"]]
    assert projects == {re.search(r"--project=(\S+)", a)[1] for a in runs}
    for project in projects:
        _assert_every_shard([a for a in runs if f"--project={project}" in a.split()])


def test_ci_runs_every_pytest_shard():
    job = _ci_jobs()["pytest-shard"]
    command = next(s["run"] for s in job["steps"] if "pytest" in s.get("run", ""))
    _assert_every_shard([command.replace("${{ matrix.shard }}", str(n))
                         for n in job["strategy"]["matrix"]["shard"]])


@pytest.mark.parametrize("job", ["pytest", "e2e"])
def test_required_check_fails_unless_every_shard_passed(job):
    """The required check runs even after a failed shard (a skipped check would count as passed)."""
    gate = _ci_jobs()[job]
    assert gate["needs"] == f"{job}-shard" and gate["if"] == "always()"
    assert gate["steps"][0]["run"] == f'test "${{{{ needs.{job}-shard.result }}}}" = success'


def test_shards_cover_every_test_once_and_keep_files_whole():
    items = [SimpleNamespace(path=Path(f"test_{f}.py"), n=n) for f in "dacbe" for n in range(3)]
    parts = [shard_items(items, f"{i}/3") for i in (1, 2, 3)]
    assert sorted(id(x) for kept, _ in parts for x in kept) == sorted(map(id, items))
    assert all(len(kept) + len(dropped) == len(items) for kept, dropped in parts)
    files = [{x.path for x in kept} for kept, _ in parts]
    assert all(files) and sum(map(len, files)) == 5


@pytest.mark.parametrize("bad", ["0/2", "3/2", "1", "a/b", "1/0"])
def test_a_bad_shard_is_refused(bad):
    with pytest.raises(pytest.UsageError):
        shard_items([], bad)
