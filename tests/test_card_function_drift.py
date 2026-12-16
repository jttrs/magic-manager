"""Card-function drift: baseline snapshot / read / write and the drift report,
plus scripts/function_drift.py — offline over the real-oracle-row fixture."""
from __future__ import annotations

import copy
import dataclasses
import gzip
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from magic_manager import card_functions as cf
from magic_manager import util

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = Path(__file__).parent / "fixtures" / "card_functions" / "corpus_sample.jsonl"


@pytest.fixture(scope="module")
def t() -> cf.Tagged:
    return cf.load_tagged(FIXTURE)


@pytest.fixture(scope="module")
def snap(t) -> dict:
    return cf.snapshot(t, source="fixture")


def _card(name: str, text: str = "", type_line: str = "Creature") -> cf.Card:
    return cf.Card(oracle_id=f"oid-{name}", name=name, faces=((name, text),), type_line=type_line,
                   keywords=(), color_identity=(), mv=2.0, commander_legal=True,
                   edhrec_rank=None, usd=None)


def _tiny(*cards: cf.Card) -> cf.Tagged:
    cat = cf.parse_catalog({"family": [{"id": "sacrifice", "probe": "sacrific"}], "function": [{
        "id": "sacrifice.x", "label": "X", "scryfall": ["o:x"],
        "match": [{"scope": "sentence", "pattern": "you sacrifice"}]}]})
    tags = {c.oracle_id: cf.tag(c, cat) for c in cards}
    return cf.Tagged(cat, list(cards), {c.oracle_id: c for c in cards}, tags)


def test_text_hash_stable_and_sensitive(t):
    c = t.cards[0]
    assert cf.text_hash(c) == cf.text_hash(c)
    other = dataclasses.replace(c, faces=tuple((n, x + " Extra.") for n, x in c.faces))
    assert cf.text_hash(other) != cf.text_hash(c)


def test_catalog_fingerprint_changes_with_a_rule():
    def cat(pattern: str):
        return cf.parse_catalog({"family": [{"id": "sacrifice", "probe": "sacrific"}], "function": [{
            "id": "sacrifice.x", "label": "X", "scryfall": ["o:x"],
            "match": [{"scope": "sentence", "pattern": pattern}]}]})
    assert cf.catalog_fingerprint(cat("a")) == cf.catalog_fingerprint(cat("a"))
    assert cf.catalog_fingerprint(cat("a")) != cf.catalog_fingerprint(cat("b"))


def test_baseline_round_trip_and_reproducible(snap, tmp_path):
    p1, p2 = tmp_path / "a.json.gz", tmp_path / "b.json.gz"
    cf.write_baseline(snap, p1)
    cf.write_baseline(snap, p2)
    assert cf.read_baseline(p1) == snap
    assert p1.read_bytes() == p2.read_bytes()


def test_read_baseline_missing_and_wrong_version(snap, tmp_path):
    with pytest.raises(LookupError, match="no card-function baseline"):
        cf.read_baseline(tmp_path / "nope.json.gz")
    bad = tmp_path / "old.json.gz"
    with gzip.open(bad, "wt") as fh:
        json.dump({**snap, "version": cf.BASELINE_VERSION + 1}, fh)
    with pytest.raises(LookupError, match="version"):
        cf.read_baseline(bad)


def test_no_drift_against_own_snapshot(t, snap):
    d = cf.drift(snap, t, source="fixture")
    assert not d.needs_review and not d.catalog_changed


def _tracked(snap):
    return sorted(snap["cards"])


def test_changed_hash_is_errata(t, snap):
    b = copy.deepcopy(snap)
    oid = _tracked(b)[0]
    b["cards"][oid][1] = "00000000"
    d = cf.drift(b, t)
    assert [c.card.oracle_id for c in d.errata] == [oid] and d.needs_review


def test_removed_baseline_card_is_new(t, snap):
    b = copy.deepcopy(snap)
    oid = _tracked(b)[0]
    del b["cards"][oid]
    d = cf.drift(b, t)
    assert [c.card.oracle_id for c in d.new_cards] == [oid]
    assert d.new_cards[0].before == ()


def test_fake_baseline_card_is_gone(t, snap):
    b = copy.deepcopy(snap)
    b["cards"]["fake-oid"] = ["Vanished Card", "deadbeef", []]
    assert cf.drift(b, t).gone == ["Vanished Card"]


def test_changed_functions_is_retagged(t, snap):
    b = copy.deepcopy(snap)
    oid = next(o for o, v in b["cards"].items() if v[2])
    b["cards"][oid][2] = []
    d = cf.drift(b, t)
    assert [c.card.oracle_id for c in d.retagged] == [oid]
    assert d.retagged[0].before == () and d.retagged[0].after


def test_untracked_now_is_errata_with_empty_after():
    old = _card("Zorb", "Whenever you sacrifice a creature, draw.")
    b = cf.snapshot(_tiny(old))
    assert b["cards"][old.oracle_id][2] == ["sacrifice.x"]
    new = _card("Zorb", "Flying.")
    d = cf.drift(b, _tiny(new))
    assert [(c.card.name, c.after) for c in d.errata] == [("Zorb", ())]


def test_only_unexplained_new_shapes_count():
    ok = _card("Zorb", "Whenever you sacrifice a creature, draw.")
    b = cf.snapshot(_tiny(ok))
    odd = _card("Zorb2", "Sacrificial lambs are tasty.")
    d = cf.drift(b, _tiny(ok, odd))
    shapes = d.new_shapes["sacrifice"]
    assert shapes and all(s.status.get("unexplained") for s in shapes)
    assert d.needs_review
    # the same shape is not new once the baseline has seen it
    assert not cf.drift(cf.snapshot(_tiny(ok, odd)), _tiny(ok, odd)).new_shapes["sacrifice"]


def test_catalog_fingerprint_changes_with_an_ignore_scope():
    def cat(scope: str):
        return cf.parse_catalog({"family": [{"id": "sacrifice", "probe": "sacrific",
                                             "ignore": [{"scope": scope, "pattern": "zzz",
                                                         "reason": "r", "example": "X"}]}],
                                 "function": [{"id": "sacrifice.x", "label": "X",
                                               "scryfall": ["o:x"], "match": [
                                                   {"scope": "sentence", "pattern": "a"}]}]})
    assert cf.catalog_fingerprint(cat("clause")) != cf.catalog_fingerprint(cat("sentence"))


def test_snapshot_keeps_only_unexplained_shapes(snap):
    assert set(snap) >= {"cards", "unexplained"} and "shapes" not in snap
    assert all(isinstance(v, list) for v in snap["unexplained"].values())


def test_probe_is_checked_per_line():
    # a probe anchored to a line start must not match across a face's line break
    cat = cf.parse_catalog({"family": [{"id": "sacrifice", "probe": "^sacrific"}], "function": [{
        "id": "sacrifice.x", "label": "X", "scryfall": ["o:x"],
        "match": [{"scope": "sentence", "pattern": "zzz"}]}]})
    assert cf._probe_hit(_card("A", "Flying\nSacrifice a creature."), cat)
    assert not cf._probe_hit(_card("B", "Flying, then sacrifice it."), cat)


def test_read_baseline_corrupt_is_lookup_error(tmp_path):
    p = tmp_path / "bad.json.gz"
    p.write_bytes(b"not gzip")
    with pytest.raises(LookupError, match="unreadable"):
        cf.read_baseline(p)
    with gzip.open(p, "wt") as fh:
        fh.write("[1, 2]")
    with pytest.raises(LookupError):
        cf.read_baseline(p)


def test_write_baseline_skips_identical_content(snap, tmp_path):
    p = tmp_path / "b.json.gz"
    cf.write_baseline(snap, p)
    before = p.stat().st_mtime_ns
    import os
    os.utime(p, ns=(before - 10**9, before - 10**9))
    cf.write_baseline(snap, p)
    assert p.stat().st_mtime_ns == before - 10**9


# ------------------------------------------------------------------ script

def _script():
    sys.path.insert(0, str(ROOT / "scripts"))
    spec = importlib.util.spec_from_file_location("function_drift", ROOT / "scripts" / "function_drift.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(autouse=True)
def _reports(tmp_path, monkeypatch):
    def out(type_, category):
        d = tmp_path / type_ / category
        d.mkdir(parents=True, exist_ok=True)
        return d
    monkeypatch.setattr(util, "output_dir", out)


def test_script_update_then_compare(tmp_path, capsys):
    base = tmp_path / "base.json.gz"
    s = _script()
    assert s.main(["--bulk", str(FIXTURE), "--baseline", str(base), "--update-baseline", "--accept-overlaps"]) == 0
    assert base.exists() and "Baseline written:" in capsys.readouterr().out
    assert s.main(["--bulk", str(FIXTURE), "--baseline", str(base)]) == 0
    assert "No drift" in capsys.readouterr().out


def test_script_tampered_baseline_exits_1(tmp_path, capsys):
    base = tmp_path / "base.json.gz"
    s = _script()
    s.main(["--bulk", str(FIXTURE), "--baseline", str(base), "--update-baseline", "--accept-overlaps"])
    snap = cf.read_baseline(base)
    oid = sorted(snap["cards"])[0]
    snap["cards"][oid][1] = "00000000"
    cf.write_baseline(snap, base)
    capsys.readouterr()
    assert s.main(["--bulk", str(FIXTURE), "--baseline", str(base), "--json"]) == 1
    d = json.loads(capsys.readouterr().out)
    assert d["needs_review"] is True and [e["oracle_id"] for e in d["errata"]] == [oid]


def test_script_refuses_to_absorb_drift_without_accept(tmp_path, capsys):
    base = tmp_path / "base.json.gz"
    s = _script()
    s.main(["--bulk", str(FIXTURE), "--baseline", str(base), "--update-baseline", "--accept-overlaps"])
    snap = cf.read_baseline(base)
    oid = sorted(snap["cards"])[0]
    snap["cards"][oid][1] = "00000000"
    cf.write_baseline(snap, base)
    capsys.readouterr()
    args = ["--bulk", str(FIXTURE), "--baseline", str(base), "--update-baseline", "--accept-overlaps"]
    assert s.main(args) == 1
    assert "--accept-drift" in capsys.readouterr().err
    assert cf.read_baseline(base)["cards"][oid][1] == "00000000"   # untouched
    assert s.main([*args, "--accept-drift"]) == 0
    assert s.main(["--bulk", str(FIXTURE), "--baseline", str(base)]) == 0


@pytest.mark.parametrize("flag", ["--accept-drift", "--accept-overlaps"])
def test_script_accept_flags_need_update(flag, tmp_path):
    s = _script()
    import function_common as fc
    assert fc.run(lambda: s.main(["--bulk", str(FIXTURE), flag,
                                  "--baseline", str(tmp_path / "b.json.gz")])) == 2


def test_an_unsigned_overlap_is_drift(t, snap):
    b = copy.deepcopy(snap)
    oid, fns = next(iter(sorted(b["overlaps"].items())))
    del b["overlaps"][oid]
    d = cf.drift(b, t)
    assert [(c.oracle_id, o.function) for c, o in d.new_overlaps] == [(oid, f) for f in fns]
    assert d.needs_review and not d.unreviewed


def test_errata_end_an_overlap_sign_off(t, snap):
    """The sign-off was for the text as it read then."""
    b = copy.deepcopy(snap)
    oid, fns = next(iter(sorted(b["overlaps"].items())))
    b["cards"][oid][1] = "00000000"
    d = cf.drift(b, t)
    assert [(c.oracle_id, o.function) for c, o in d.new_overlaps] == [(oid, f) for f in fns]


def test_script_update_names_the_tags_a_catalog_edit_moved(tmp_path, capsys):
    base = tmp_path / "base.json.gz"
    s = _script()
    args = ["--bulk", str(FIXTURE), "--baseline", str(base), "--update-baseline"]
    s.main([*args, "--accept-overlaps"])
    assert "No readable baseline to compare with" in capsys.readouterr().out
    snap = cf.read_baseline(base)
    oid = next(o for o, (_, _, fns) in sorted(snap["cards"].items())
               if fns and o not in snap["overlaps"])
    name, _, fns = snap["cards"][oid]
    snap["cards"][oid][2] = sorted({*fns[1:], "draw.gone"})
    cf.write_baseline(snap, base)
    capsys.readouterr()
    assert s.main(args) == 0
    out = capsys.readouterr().out
    assert f"draw.gone: lost 1 — {name}" in out and f"{fns[0]}: gained 1 — {name}" in out


def test_script_refuses_to_sign_off_overlaps_unread(tmp_path, capsys):
    base = tmp_path / "base.json.gz"
    s = _script()
    args = ["--bulk", str(FIXTURE), "--baseline", str(base), "--update-baseline"]
    assert s.main(args) == 1 and not base.exists()           # a first baseline too
    assert "--accept-overlaps" in capsys.readouterr().err
    assert s.main([*args, "--accept-overlaps"]) == 0
    snap = cf.read_baseline(base)
    oid = sorted(snap["overlaps"])[0]
    del snap["overlaps"][oid]
    cf.write_baseline(snap, base)
    capsys.readouterr()
    assert s.main(["--bulk", str(FIXTURE), "--baseline", str(base), "--limit", "0"]) == 1
    assert "Tagged on ignored wording, not signed off" in capsys.readouterr().out
    assert s.main(args) == 1
    assert oid not in cf.read_baseline(base)["overlaps"]     # untouched
    assert s.main([*args, "--accept-overlaps"]) == 0
    assert s.main(args) == 0                                 # nothing new to sign


def test_script_corrupt_baseline_exits_2_and_update_rewrites(tmp_path):
    base = tmp_path / "bad.json.gz"
    base.write_bytes(b"junk")
    s = _script()
    import function_common as fc
    assert fc.run(lambda: s.main(["--bulk", str(FIXTURE), "--baseline", str(base)])) == 2
    assert s.main(["--bulk", str(FIXTURE), "--baseline", str(base), "--update-baseline", "--accept-overlaps"]) == 0
    assert cf.read_baseline(base)["version"] == cf.BASELINE_VERSION


def test_script_missing_baseline_exits_2(tmp_path):
    s = _script()
    import function_common as fc
    assert fc.run(lambda: s.main(["--bulk", str(FIXTURE),
                                  "--baseline", str(tmp_path / "none.json.gz")])) == 2


def test_committed_baseline_matches_the_catalog():
    # a catalog edit must refresh the baseline in the same PR
    # (uv run mm functions drift --update-baseline, after reviewing the drift)
    snap = cf.read_baseline()
    assert snap["catalog"] == cf.catalog_fingerprint(cf.load_catalog()), (
        "config/card_functions.toml changed but reference/card-functions/baseline.json.gz "
        "wasn't refreshed — run `uv run mm functions drift`, review, then --update-baseline")
