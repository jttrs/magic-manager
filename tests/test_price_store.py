"""The daily price files' copy in GitHub releases: what is uploaded, fetched and
copied back, and that nothing is ever stored publicly, replaced or deleted. ``gh``
is a fake that keeps releases in a dict."""
from __future__ import annotations

import io
import json
import re
import subprocess
from datetime import date
from pathlib import Path

import py7zr
import pytest
from typer.testing import CliRunner

from magic_manager import config as config_mod, db, price_history as ph, price_store as ps, tcgcsv
from magic_manager.cli import app



def _seven_zip(text: str) -> bytes:
    buf = io.BytesIO()
    with py7zr.SevenZipFile(buf, "w") as z:
        z.writestr(text, "day/3/1/prices")
    return buf.getvalue()


class FakeGh:
    def __init__(self):
        self.private, self.visible, self.releases, self.broken, self.calls = True, True, {}, {}, []

    def __call__(self, argv, **kw):
        assert kw["timeout"] and kw["env"]["GH_REPO"] == "jttrs/magic-manager-prices"
        a = argv[1:]
        self.calls.append(a)
        done = lambda out="", rc=0, err="": subprocess.CompletedProcess(argv, rc, out, err)  # noqa: E731
        if not self.visible:
            return done(rc=1, err="gh: Not Found (HTTP 404)")
        if a[:3] == ["api", "-X", "DELETE"]:
            name = self.broken.pop(int(a[3].rsplit("/", 1)[1]))   # only an interrupted upload may go
            for files in self.releases.values():
                files.pop(name, None)
        elif a[:2] == ["release", "create"]:
            assert a[2] not in self.releases
            self.releases[a[2]] = {}
        elif a[:2] == ["release", "upload"]:
            assert "--clobber" not in a and Path(a[3]).name not in self.releases[a[2]]
            self.releases[a[2]][Path(a[3]).name] = ("uploaded", Path(a[3]).read_bytes())
        elif a[:2] == ["release", "download"]:
            (Path(a[a.index("--dir") + 1]) / a[4]).write_bytes(self.releases[a[2]][a[4]][1])
        elif a[-1] == ".private":
            return done(json.dumps(self.private))
        elif m := re.search(r"releases/tags/(\S+)$", a[1]):
            return done(m[1]) if m[1] in self.releases else done(rc=1, err="gh: Not Found (HTTP 404)")
        elif m := re.search(r"releases/(\S+)/assets", a[2]):
            return done("".join(json.dumps([n, s, next((i for i, b in self.broken.items() if b == n), 0)]) + "\n"
                                for n, (s, _b) in self.releases[m[1]].items()))
        else:
            raise AssertionError(a)
        return done()


@pytest.fixture
def gh(tmp_db, tmp_path, monkeypatch):
    fake = FakeGh()
    monkeypatch.setattr(ps.subprocess, "run", fake)
    monkeypatch.setenv("MM_PRICE_ARCHIVE", str(tmp_path / "files"))
    monkeypatch.setattr(ph, "_today", lambda: date(2026, 1, 4))
    monkeypatch.setattr(ph, "daily_from", lambda: date(2025, 12, 28))
    fake.missing, fake.asked = {"2026-01-04"}, []

    def archive_day(day, dest):
        fake.asked.append(day)
        if day in fake.missing:
            raise tcgcsv.NoArchive(day)
        return _file(day)
    monkeypatch.setattr(tcgcsv, "archive_day", archive_day)
    return fake


def _file(day):
    ph.archive_dir().mkdir(parents=True, exist_ok=True)
    p = ph._archive_path(day)
    p.write_bytes(_seven_zip(day))
    return p


def _held(gh):
    return {t: sorted(n[7:17] for n in f) for t, f in gh.releases.items()}


def test_store_uploads_local_files_then_fetches_the_newest_missing_days(gh):
    _file("2024-02-12")
    _file("2026-01-02")
    res = ps.store(max_downloads=3)
    assert res.uploaded == ["2024-02-12", "2026-01-02", "2026-01-03", "2026-01-01"]
    assert gh.asked == ["2026-01-04", "2026-01-03", "2026-01-01"]     # newest first, never one already here
    assert _held(gh) == {"price-files-2024": ["2024-02-12"], "price-files-2026": ["2026-01-01", "2026-01-02", "2026-01-03"]}
    rest = ps.store()
    assert rest.uploaded == ["2025-12-31", "2025-12-30", "2025-12-29", "2025-12-28"] and rest.late == []
    assert ps.store().uploaded == []                                   # nothing twice


def test_store_reports_an_overdue_day_and_the_command_fails(gh):
    gh.missing |= {"2026-01-03", "2026-01-01"}
    res = ps.store()
    assert res.late == ["2026-01-01"]                                  # 01-03 may still be published
    out = CliRunner().invoke(app, ["prices", "store"])
    assert out.exit_code == 1 and "still missing: 2026-01-01" in out.output


def test_store_stops_at_a_rate_limit_and_keeps_what_it_has(gh, monkeypatch):
    real = tcgcsv.archive_day

    def limited(day, dest):
        if day == "2026-01-01":
            raise tcgcsv.RateLimited("429")
        return real(day, dest)
    monkeypatch.setattr(tcgcsv, "archive_day", limited)
    res = ps.store()
    assert res.uploaded == ["2026-01-03", "2026-01-02"] and "stopped at 2026-01-01" in res.note


def test_nothing_is_stored_in_a_public_repo(gh):
    gh.private = False
    _file("2026-01-02")
    with pytest.raises(ps.StoreError, match="public"):
        ps.store()
    assert gh.releases == {} and gh.asked == []


def test_the_repository_comes_from_the_config(tmp_path, monkeypatch):
    assert ps.repo() == "jttrs/magic-manager-prices"
    monkeypatch.setenv("MAGIC_MANAGER_CONFIG_DIR", str(tmp_path))
    config_mod._cached_toml.cache_clear()
    with pytest.raises(ps.StoreError, match="owner/name"):
        ps.repo()
    config_mod._cached_toml.cache_clear()


def test_an_unfinished_upload_does_not_count_as_stored(gh):
    gh.releases["price-files-2026"] = {"prices-2026-01-02.ppmd.7z": ("starter", b""), "notes.txt": ("uploaded", b"")}
    gh.broken = {7: "prices-2026-01-02.ppmd.7z"}
    assert ps.stored() == set()
    assert "2026-01-02" in ps.store().uploaded and gh.broken == {}      # cleared and uploaded again


def test_one_bad_day_does_not_stop_the_others_but_fails_the_run(gh, monkeypatch):
    real = tcgcsv.archive_day

    def flaky(day, dest):
        if day == "2026-01-02":
            raise tcgcsv.TcgcsvError("HTTP 500")
        return real(day, dest)
    monkeypatch.setattr(tcgcsv, "archive_day", flaky)
    _file("2025-12-30").write_bytes(b"7z truncated")
    res = ps.store()
    assert res.failed == ["2025-12-30", "2026-01-02"] and "2025-12-28" in res.uploaded
    assert CliRunner().invoke(app, ["prices", "store"]).exit_code == 1


def test_three_failures_in_a_row_stop_the_downloads(gh, monkeypatch):
    def refuse(day, dest):
        raise tcgcsv.TcgcsvError("HTTP 503")
    monkeypatch.setattr(tcgcsv, "archive_day", refuse)
    res = ps.store()
    assert len(res.failed) == 3 and "in a row" in res.note


def test_pull_copies_only_what_is_missing_and_skips_unusable_files(gh):
    _file("2026-01-01")
    mine = _file("2026-01-02")
    ps.store(max_downloads=0)
    ph._archive_path("2026-01-01").unlink()
    mine.write_bytes(b"mine")
    held = gh.releases["price-files-2026"]
    held["prices-2025-12-31.ppmd.7z"] = ("uploaded", b"7z broken")
    held["prices-2026-01-03.ppmd.7z"] = ("uploaded", _seven_zip("x"))
    (ph.archive_dir() / "prices-2026-01-03.ppmd.7z.2026.bad").write_bytes(b"")   # already failed here: left to tcgcsv
    gh.releases["price-files-2025"] = {"prices-2025-12-31.ppmd.7z": held.pop("prices-2025-12-31.ppmd.7z")}
    assert ps.pull() == (["2026-01-01"], ["2025-12-31"])
    assert ps._readable(ph._archive_path("2026-01-01")) and mine.read_bytes() == b"mine"   # never overwritten
    assert not [p for p in ph.archive_dir().iterdir() if p.name.startswith(".pull")]


def test_a_repo_this_sign_in_cannot_see_is_an_error_not_nothing_to_copy(gh):
    gh.visible = False
    with pytest.raises(ps.StoreError, match="gh auth status"):
        ps.pull()


def test_capture_from_github_loads_a_day_already_written_off_as_missing(gh, monkeypatch):
    """The real capture: 2026-01-01 was recorded missing long after the day, then its file came from GitHub."""
    _file("2026-01-01")
    ps.store(max_downloads=0)
    ph._archive_path("2026-01-01").unlink()
    with db.connect() as conn:
        conn.execute("INSERT INTO price_history_days (source, day, status, rows, universe_hash, loaded_at) "
                     "VALUES ('tcgplayer', '2026-01-01', 'missing', 0, 'x', '2026-01-04T00:00:00+00:00')")
    monkeypatch.setattr(ph, "daily_from", lambda: date(2026, 1, 1))
    monkeypatch.setattr(ph, "_today", lambda: date(2026, 1, 1))
    monkeypatch.setattr(ph, "_RECENT_RETRY_DAYS", 0)
    monkeypatch.setattr(ph.sets, "owned_family_roots", lambda **k: {"tst"})
    monkeypatch.setattr(ph, "universe", lambda **k: {(1, "Normal"): [("n1", "nonfoil")]})
    monkeypatch.setattr(ph, "read_archive", lambda p: [{"productId": 1, "subTypeName": "Normal", "marketPrice": 2.0}])
    out = CliRunner().invoke(app, ["prices", "capture", "--from-github"])
    assert out.exit_code == 0 and "1 files copied" in out.output and "days loaded 1" in out.output, out.output


def test_gh_missing_or_slow_is_a_plain_error(gh, monkeypatch):
    for exc, text in ((FileNotFoundError(), "isn't installed"), (subprocess.TimeoutExpired("gh", 1), "didn't answer")):
        def boom(*a, _e=exc, **k):
            raise _e
        monkeypatch.setattr(ps.subprocess, "run", boom)
        with pytest.raises(ps.StoreError, match=text):
            ps.stored()


def test_nothing_deletes_or_replaces_stored_files():
    root = Path(__file__).resolve().parents[1]
    code = (root / "src/magic_manager/price_store.py").read_text() + (root / "deploy/price-files/price-files.yml").read_text()
    assert not re.search(r"release[\"', ]+delete|delete-asset|\"--clobber\"|unlink|rmtree", code)
    assert code.count("DELETE") == 1   # the interrupted-upload cleanup, pinned above
