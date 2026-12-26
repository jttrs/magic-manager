"""One sync for Scryfall's card and art tags and the card functions."""
from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from magic_manager import card_function_store, card_functions, card_tag_sync, cli, scryfall_tags
from magic_manager.api import jobs
from magic_manager.scryfall import ScryfallError


@pytest.fixture
def halves(monkeypatch):
    """Both syncs stubbed; put an exception in ``fail`` to break one."""
    ran, fail = [], {}

    def half(name, result):
        def run(*, refresh=False, progress=None):
            if name in fail:
                raise fail[name]
            ran.append((name, refresh))
            progress(name)
            return result
        return run
    monkeypatch.setattr(scryfall_tags, "sync_kinds", half("tags", {
        "oracle": scryfall_tags.SyncResult("o", 4500, 9, updated_at=None),
        "art": scryfall_tags.SyncResult("a", 11000, 9, skipped=True, updated_at=None)}))
    monkeypatch.setattr(card_function_store, "sync", half("functions", card_function_store.SyncResult("f", 1200, 5000)))
    return ran, fail


def test_the_job_syncs_both(halves):
    spec, events = jobs.get("cards.sync_tags"), []
    res = spec.run(spec.input_model(), events.append)
    assert spec.scope == "catalog" and halves[0] == [("tags", False), ("functions", False)]
    assert [(e.done, e.message) for e in events] == [(1, "tags"), (2, "functions")]
    assert res.summary == ("1,200 cards with functions (synced) · 4,500 card tags (synced) · "
                           "11,000 art tags (already current)")


@pytest.mark.parametrize("broken, other, named", [
    ("tags", "functions", "Scryfall's card and art tags couldn't be synced: offline"),
    ("functions", "tags", "Card functions couldn't be synced: offline"),
])
@pytest.mark.parametrize("error", [ScryfallError, OSError])
def test_one_failing_half_still_syncs_the_other_and_is_named(halves, broken, other, named, error):
    ran, fail = halves
    fail[broken] = error("offline")
    with pytest.raises(ScryfallError) as e:
        card_tag_sync.sync(refresh=True, progress=lambda _m: None)
    assert ran == [(other, True)]
    assert named in str(e.value) and "run it again for this part" in str(e.value)


def test_both_failing_names_both(halves):
    halves[1].update(tags=ScryfallError("no tags"), functions=ScryfallError("no cards"))
    with pytest.raises(ScryfallError, match="no tags; Card functions couldn't be synced: no cards$"):
        card_tag_sync.sync(progress=lambda _m: None)


def test_a_cancelled_job_stops_at_once(halves):
    class Cancelled(Exception):
        pass
    halves[1]["tags"] = Cancelled()
    with pytest.raises(Cancelled):
        card_tag_sync.sync(progress=lambda _m: None)
    assert halves[0] == []


def test_cli(tmp_db, halves):
    run = CliRunner().invoke
    out = run(cli.app, ["functions", "sync"]).output
    assert "Card functions stored: 1200 cards" in out and "Scryfall art tags already current: 11000 tags" in out
    data = json.loads(run(cli.app, ["functions", "sync", "--json"]).stdout.splitlines()[-1])
    assert data["functions"]["tags"] == 5000 and data["tags"]["oracle"]["skipped"] is False
    halves[1]["tags"] = ScryfallError("offline")
    failed = run(cli.app, ["functions", "sync"])
    assert failed.exit_code == card_functions.EXIT_SOURCE and "offline" in failed.output
