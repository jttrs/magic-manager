"""One sync for Scryfall's card and art tags and the card functions."""
from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from magic_manager import card_function_store, card_functions, card_tag_sync, cli, scryfall_tags
from magic_manager.api import jobs
from magic_manager.scryfall import ScryfallError


@pytest.fixture
def parts(monkeypatch):
    """Every part stubbed; put an exception in ``fail`` to break one."""
    ran, fail = [], {}
    results = {"oracle": scryfall_tags.SyncResult("o", 4500, 9),
               "art": scryfall_tags.SyncResult("a", 11000, 9, skipped=True),
               "functions": card_function_store.SyncResult("f", 1200, 5000)}

    def run(name, refresh, progress):
        if name in fail:
            raise fail[name]
        ran.append((name, refresh))
        progress(name)
        return results[name]
    monkeypatch.setattr(scryfall_tags, "sync", lambda *, refresh, kind, progress: run(kind, refresh, progress))
    monkeypatch.setattr(card_function_store, "sync", lambda *, refresh, progress: run("functions", refresh, progress))
    return ran, fail


def test_the_job_syncs_everything(parts):
    spec, events = jobs.get("cards.sync_tags"), []
    res = spec.run(spec.input_model(), events.append)
    assert spec.scope == "catalog" and parts[0] == [("oracle", False), ("art", False), ("functions", False)]
    assert [(e.done, e.message) for e in events] == [(1, "oracle"), (2, "art"), (3, "functions")]
    assert res.summary == ("1,200 cards with functions (synced) · 4,500 card tags (synced) · "
                           "11,000 art tags (already current)")


@pytest.mark.parametrize("broken, named", [
    ("oracle", "Scryfall's card tags couldn't be synced"),
    ("art", "Scryfall's art tags couldn't be synced"),
    ("functions", "Card functions couldn't be synced"),
])
@pytest.mark.parametrize("error", [ScryfallError, OSError])
def test_one_failing_part_still_syncs_the_others_and_is_named(parts, broken, named, error):
    ran, fail = parts
    fail[broken] = error("offline")
    said = []
    with pytest.raises(ScryfallError) as e:
        card_tag_sync.sync(refresh=True, progress=said.append)
    assert ran == [(p, True) for p in ("oracle", "art", "functions") if p != broken]
    assert str(e.value) == f"{named}: offline (the rest is up to date; run it again for what failed)"
    assert f"{named}." in said          # the job log says which, without the raw error


def test_everything_failing_names_everything(parts):
    parts[1].update(oracle=ScryfallError("x"), art=ScryfallError("y"), functions=ScryfallError("z"))
    with pytest.raises(ScryfallError, match="tags couldn't be synced: x; .*: y; Card functions couldn't be synced: z$"):
        card_tag_sync.sync()


def test_an_earlier_failure_is_said_even_when_the_catalog_is_broken(parts):
    parts[1].update(art=ScryfallError("offline"), functions=card_functions.CatalogError("bad rule"))
    said = []
    with pytest.raises(card_functions.CatalogError):
        card_tag_sync.sync(progress=said.append)
    assert "Scryfall's art tags couldn't be synced." in said


def test_a_cancelled_job_stops_at_once(parts):
    class Cancelled(Exception):
        pass
    parts[1]["oracle"] = Cancelled()
    with pytest.raises(Cancelled):
        card_tag_sync.sync()
    assert parts[0] == []


def test_cli(tmp_db, parts):
    run = CliRunner().invoke
    out = run(cli.app, ["functions", "sync"]).output
    assert "Card functions stored: 1200 cards" in out and "Scryfall art tags already current: 11000 tags" in out
    data = json.loads(run(cli.app, ["functions", "sync", "--json"]).stdout.splitlines()[-1])
    assert data["functions"]["tags"] == 5000 and data["tags"]["oracle"]["skipped"] is False
    parts[1]["art"] = ScryfallError("offline")
    failed = run(cli.app, ["functions", "sync"])
    assert failed.exit_code == card_functions.EXIT_SOURCE and "offline" in failed.output
