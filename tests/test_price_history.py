"""Card price history: tcgcsv archive reader, universe mapping, resumable
backfill, which days it wants, and the sets.sync going-forward hook. Fully offline: the
archive is a tiny .7z built here and ``tcgcsv.archive_day`` is monkeypatched."""
from __future__ import annotations

import json
from datetime import date

import py7zr
import pytest

from magic_manager import config as config_mod, db, price_history as ph, scryfall, sets, tcgcsv

SETS = [{"code": "tst", "name": "Test", "set_type": "expansion"},
        {"code": "ttk", "name": "Test Tokens", "set_type": "token", "parent_set_code": "tst"},
        {"code": "oth", "name": "Other", "set_type": "expansion"}]


@pytest.fixture
def env(tmp_db, tmp_path, monkeypatch, make_card, seed_cards):
    monkeypatch.setattr(ph, "daily_from", lambda: date(2026, 8, 10))   # a later start: Mondays only before it
    monkeypatch.setenv("MM_PRICE_ARCHIVE", str(tmp_path / "arch"))
    monkeypatch.setattr(scryfall, "all_sets", lambda: list(SETS))
    seed_cards([
        make_card(id="n1", collector_number="1", tcgplayer_id=100, finishes=["nonfoil", "foil"]),
        make_card(id="n2", collector_number="2", tcgplayer_id=100, finishes=["nonfoil"]),  # shares productId
        make_card(id="e1", collector_number="3", tcgplayer_id=300, tcgplayer_etched_id=301,
                  finishes=["nonfoil", "etched"]),
        make_card(id="k1", set="ttk", collector_number="1", tcgplayer_id=400, finishes=["nonfoil"]),
        make_card(id="o1", set="oth", collector_number="1", tcgplayer_id=500, finishes=["nonfoil"]),
    ])
    # Scryfall's own list: one printing the local catalog has never seen, and a digital one.
    bulk = tmp_path / "default-cards-1.jsonl"
    bulk.write_text("\n".join(json.dumps(c) for c in (
        make_card(id="far", set="far", collector_number="1", tcgplayer_id=600, finishes=["nonfoil"]),
        make_card(id="arena", set="far", collector_number="2", tcgplayer_id=600, finishes=["nonfoil"], digital=True))))
    monkeypatch.setattr(scryfall, "bulk_file", lambda *a, **k: bulk)
    return tmp_path


def _make_archive(dest, day, rows, *, cat2=True):
    dest.mkdir(parents=True, exist_ok=True)
    path = dest / f"prices-{day}.ppmd.7z"
    work = dest / f"w-{day}"
    (work / day / "1" / "10").mkdir(parents=True)
    (work / day / "1" / "10" / "prices").write_text(json.dumps({"success": True, "results": rows}))
    if cat2:
        (work / day / "2" / "20").mkdir(parents=True)
        (work / day / "2" / "20" / "prices").write_text(json.dumps(
            {"results": [{"productId": 100, "subTypeName": "Normal", "marketPrice": 99.0}]}))
    with py7zr.SevenZipFile(path, "w") as z:
        z.writeall(work / day, arcname=day)
    return path


def _row(pid, sub, market=None, mid=None):
    return {"productId": pid, "subTypeName": sub, "marketPrice": market, "midPrice": mid}


@pytest.fixture
def archives(env, monkeypatch):
    """Fake archive_day: days in `have` exist; others raise NoArchive; `boom` fails."""
    state = {"have": {}, "boom": set(), "calls": []}

    def fake(day, dest):
        state["calls"].append(day)
        if day in state["boom"]:
            raise tcgcsv.TcgcsvError("curl failed")
        if day not in state["have"]:
            raise tcgcsv.NoArchive(day)
        return _make_archive(dest, day, state["have"][day])
    monkeypatch.setattr(tcgcsv, "archive_day", fake)
    return state


ROWS = [_row(100, "Normal", 1.5), _row(100, "Foil", None, 3.0), _row(301, "Foil", 7.0),
        _row(300, "Normal", 0.5), _row(400, "Normal", 0.25), _row(500, "Normal", 9.0), _row(600, "Normal", 4.0),
        _row(100, "Foil", 0)]


def _hist(day=None):
    with db.connect() as conn:
        q = ("SELECT s.scryfall_id, s.finish, s.source, h.day, h.cents FROM card_price_history h "
             "JOIN price_series s USING (series_id)")
        rows = [(sid, fin, src, ph.day_iso(d), cents / 100) for sid, fin, src, d, cents in conn.execute(q)]
    return {r for r in rows if day is None or r[3] == day}


def test_universe_mapping(env):
    uni = ph.universe(families=["tst"])
    assert sorted(uni[(100, "Normal")]) == [("n1", "nonfoil"), ("n2", "nonfoil")]
    assert uni[(100, "Foil")] == [("n1", "foil")]  # n2 has no foil finish
    assert uni[(301, "Foil")] == [("e1", "etched")] and uni[(301, "Normal")] == [("e1", "etched")]
    assert uni[(400, "Normal")] == [("k1", "nonfoil")]  # child set of the family
    assert (500, "Normal") not in uni  # other family
    ph.all_printings.refresh()
    everything = ph.universe()   # nothing is owned: every printing counts, local or not, each once
    assert everything[(500, "Normal")] == [("o1", "nonfoil")] and everything[(600, "Normal")] == [("far", "nonfoil")]
    assert everything[(100, "Normal")] == uni[(100, "Normal")]
    assert "far" not in {sid for targets in uni.values() for sid, _f in targets}


def test_a_corrected_tcgplayer_id_replaces_the_local_one(env, make_card):
    ph.all_printings.refresh()
    with db.connect() as conn:   # Scryfall moved it to another product; the local card hasn't been synced since
        conn.execute(ph.all_printings._UPSERT, ph.all_printings._row(make_card(id="o1", tcgplayer_id=999)))
    uni = ph.universe()
    assert uni[(999, "Normal")] == [("o1", "nonfoil")] and (500, "Normal") not in uni


def test_read_archive_ignores_other_categories(env):
    p = _make_archive(env / "arch", "2025-06-02", ROWS)
    got = list(ph.read_archive(p))
    assert len(got) == len(ROWS) and all(r["marketPrice"] != 99.0 for r in got)


def test_load_day_writes_rows_and_record(env, archives):
    archives["have"]["2025-06-02"] = ROWS
    uni = ph.universe(families=["tst"])
    r = ph.load_day(date(2025, 6, 2), uni=uni)
    assert (r.status, r.rows) == ("loaded", 6)
    got = {(s, f): p for s, f, _src, _d, p in _hist("2025-06-02")}
    assert got[("n1", "nonfoil")] == 1.5 and got[("n2", "nonfoil")] == 1.5
    assert got[("n1", "foil")] == 3.0          # midPrice fallback
    assert got[("e1", "etched")] == 7.0 and got[("e1", "nonfoil")] == 0.5 and got[("k1", "nonfoil")] == 0.25
    assert ("o1", "nonfoil") not in got
    with db.connect() as conn:
        rec = tuple(conn.execute("SELECT status, rows, universe_hash FROM price_history_days").fetchone())
    assert rec == ("loaded", len(got), ph.ALL_PRINTINGS)
    ph.load_day(date(2025, 6, 2), uni=uni)  # idempotent upsert
    assert len(_hist("2025-06-02")) == len(got)


def test_load_day_missing_failed_and_local_only(env, archives):
    uni = ph.universe(families=["tst"])
    assert ph.load_day(date(2025, 6, 3), uni=uni).status == "missing"
    archives["boom"].add("2025-06-04")
    r = ph.load_day(date(2025, 6, 4), uni=uni)
    assert r.status == "failed" and "curl" in r.detail
    (env / "arch" / "prices-2025-06-05.ppmd.7z").write_bytes(b"not a 7z")
    assert ph.load_day(date(2025, 6, 5), uni=uni).status == "failed"
    n = len(archives["calls"])
    assert ph.load_day(date(2025, 6, 6), uni=uni, download=False).status == "missing"
    assert len(archives["calls"]) == n
    with db.connect() as conn:
        assert dict(conn.execute("SELECT day, status FROM price_history_days")) == {
            "2025-06-03": "missing", "2025-06-04": "failed", "2025-06-05": "failed"}


def test_backfill_skips_resumes_and_force(env, archives):
    archives["have"].update({"2025-06-02": ROWS, "2025-06-09": ROWS})  # both Mondays
    kw = dict(start="2025-06-02", end="2025-06-09")
    r = ph.backfill(**kw)
    assert (r.days_loaded, r.days_missing, r.days_failed) == (2, 0, 0)  # old days: Mondays only
    calls = len(archives["calls"])
    r = ph.backfill(**kw)
    assert (r.days_loaded, r.days_skipped) == (0, 2) and len(archives["calls"]) == calls
    r = ph.backfill(**kw, force=True)
    assert r.days_loaded == 2
    # a day from when only owned families were kept -> loaded again for every printing, once
    with db.connect() as conn:
        conn.execute("UPDATE price_history_days SET universe_hash = 'owned' WHERE day = '2025-06-02'")
    assert ph.status()["days_partial"] == 1
    r = ph.backfill(**kw)
    assert (r.days_loaded, r.days_skipped) == (1, 1) and len(archives["calls"]) == calls   # from the kept file
    assert ("far", "nonfoil", "tcgplayer", "2025-06-02", 4.0) in _hist("2025-06-02")
    assert ph.backfill(**kw).days_skipped == 2


def test_a_long_load_writes_days_together_and_keeps_them_when_stopped(env, archives, monkeypatch):
    monkeypatch.setattr(ph, "daily_from", lambda: date(2025, 6, 1))
    monkeypatch.setattr(ph, "_DAYS_PER_WRITE", 2)
    archives["have"].update({f"2025-06-0{d}": ROWS for d in range(1, 7)})
    real, writes = ph._write_days, []
    monkeypatch.setattr(ph, "_write_days", lambda batch, **k: writes.append([d for d, _p in batch]) or real(batch, **k))

    def stop(line):
        if "2025-06-05" in line:
            raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        ph.backfill(start="2025-06-01", end="2025-06-06", progress=stop)
    assert writes == [["2025-06-01", "2025-06-02"], ["2025-06-03", "2025-06-04"], ["2025-06-05"]]
    r = ph.backfill(start="2025-06-01", end="2025-06-06")
    assert (r.days_loaded, r.days_skipped) == (1, 5)


def test_nothing_loads_without_scryfalls_list(env, archives, monkeypatch):
    """A day loaded without the newest printings would leave them out of it for good."""
    archives["have"]["2025-06-02"] = ROWS

    def down(*a, **k):
        raise scryfall.ScryfallError("offline")
    monkeypatch.setattr(scryfall, "bulk_file", down)
    r = ph.backfill(start="2025-06-02", end="2025-06-02")
    assert "Scryfall's list of cards" in r.note and r.days_loaded == 0 and archives["calls"] == []


def test_backfill_missing_failed_and_topup(env, archives):
    archives["have"]["2025-06-02"] = ROWS
    archives["boom"].add("2025-06-09")
    r = ph.backfill(start="2025-06-02", end="2025-06-16")
    assert (r.days_loaded, r.days_failed, r.days_missing) == (1, 1, 1)
    assert r.failures == [("2025-06-09", "curl failed")]
    archives["boom"].clear()
    archives["have"]["2025-06-09"] = ROWS
    r = ph.backfill(start="2025-06-02", end="2025-06-16")  # failed retried, missing stays skipped
    assert (r.days_loaded, r.days_skipped) == (1, 2)
    # top-up for given families leaves the day record untouched
    with db.connect() as conn:
        before = [tuple(r) for r in conn.execute("SELECT * FROM price_history_days ORDER BY day")]
    ph.backfill(start="2025-06-02", end="2025-06-02", families=["oth"])
    with db.connect() as conn:
        assert [tuple(r) for r in conn.execute("SELECT * FROM price_history_days ORDER BY day")] == before
    assert ("o1", "nonfoil", "tcgplayer", "2025-06-02", 9.0) in _hist("2025-06-02")


def test_wanted_days_every_day_from_the_daily_start_mondays_before():
    days = ph.wanted_days(date(2025, 12, 1), date(2026, 1, 31), daily=date(2026, 1, 22))
    assert days[-10:] == [date(2026, 1, 22 + i) for i in range(10)]
    assert days[:-10] == [date(2025, 12, d) for d in (1, 8, 15, 22, 29)] + [date(2026, 1, d) for d in (5, 12, 19)]
    assert ph.wanted_days(date(2026, 1, 2), date(2026, 1, 1), daily=date(2024, 1, 1)) == []


def test_daily_from_config(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGIC_MANAGER_CONFIG_DIR", str(tmp_path))
    default = date.fromisoformat(ph.DAILY_FROM)
    assert ph.daily_from() == default  # no file
    for text, want in (('"2025-01-06"', date(2025, 1, 6)), ("2025-01-06", date(2025, 1, 6)), ('"x"', default)):
        config_mod._cached_toml.cache_clear()  # load_toml caches per dir
        (tmp_path / "price_history.toml").write_text(f"[archive]\ndaily_from = {text}\n")
        assert ph.daily_from() == want
    config_mod._cached_toml.cache_clear()


def test_capture_goes_back_for_a_day_that_failed_earlier(env, archives, monkeypatch):
    monkeypatch.setattr(ph, "daily_from", lambda: date(2025, 6, 2))
    monkeypatch.setattr(ph, "_today", lambda: date(2025, 6, 5))
    archives["have"].update({f"2025-06-0{d}": ROWS for d in range(2, 6)})
    archives["boom"] = {"2025-06-03"}
    first = ph.capture()
    assert (first.days_loaded, first.days_failed) == (3, 1)
    archives["boom"] = set()
    again = ph.capture()
    assert (again.days_loaded, again.days_skipped) == (1, 1)
    assert {r[3] for r in _hist()} == {f"2025-06-0{d}" for d in range(2, 6)}


def test_capture_leaves_days_loaded_under_the_old_rule_alone(env, archives, monkeypatch):
    """One old gap must not make a routine top-up reload every day after it."""
    monkeypatch.setattr(ph, "_today", lambda: date(2025, 6, 6))
    monkeypatch.setattr(ph, "daily_from", lambda: date(2025, 6, 2))
    archives["have"].update({f"2025-06-0{d}": ROWS for d in (3, 4, 5, 6)})
    archives["boom"].add("2025-06-02")
    ph.backfill(start="2025-06-02")
    archives["boom"].clear()
    archives["have"]["2025-06-02"] = ROWS
    with db.connect() as conn:
        conn.execute("UPDATE price_history_days SET universe_hash = 'owned' WHERE status = 'loaded'")
    seen: list[str] = []
    ph.capture(progress=seen.append)
    assert [line.split()[1].rstrip(":") for line in seen] == ["2025-06-02", "2025-06-06"]


def test_backfill_never_deletes_older_prices(env, archives, monkeypatch):
    old = [f"2024-03-0{d}" for d in range(1, 8)]   # a whole week, years back
    with db.connect() as conn:
        ph.write_prices(conn, [("n1", "nonfoil", src, d, 1.0) for src in ("tcgplayer", "scryfall") for d in old])
    archives["have"]["2025-06-02"] = ROWS
    ph.backfill(start="2025-06-02", end="2025-06-02")
    assert {r[3] for r in _hist()} == {*old, "2025-06-02"}


def test_record_sync_prices_every_card(env, make_card):
    cards = [make_card(id="n1", prices={"usd": "1.10", "usd_foil": "2.20", "usd_etched": None}),
             make_card(id="k1", set="ttk", prices={"usd": "0", "usd_foil": None}),
             make_card(id="o1", set="oth", prices={"usd": "5.00"}),
             make_card(id="e1", collector_number="3", prices={"usd_etched": "4.00"})]
    with db.connect() as conn:
        assert ph.record_sync_prices(conn, cards, day="2026-02-01") == 4
    assert _hist() == {("n1", "nonfoil", "scryfall", "2026-02-01", 1.1),
                       ("n1", "foil", "scryfall", "2026-02-01", 2.2),
                       ("o1", "nonfoil", "scryfall", "2026-02-01", 5.0),
                       ("e1", "etched", "scryfall", "2026-02-01", 4.0)}


def test_sync_hook_records_and_never_breaks_sync(env, fake_scryfall, make_card, monkeypatch):
    fake_scryfall(search=[make_card(id="n1", prices={"usd": "1.10", "usd_foil": "2.20"})], all_sets=SETS)
    assert sets.sync(["tst"]) == 1
    assert {(s, f) for s, f, src, *_ in _hist() if src == "scryfall"} == {("n1", "nonfoil"), ("n1", "foil")}
    def boom(*a, **k):
        raise RuntimeError("history down")
    monkeypatch.setattr(ph, "record_sync_prices", boom)
    assert sets.sync(["tst"]) == 1


def test_status(env, archives):
    archives["have"]["2025-06-02"] = ROWS
    ph.backfill(start="2025-06-02", end="2025-06-09")
    st = ph.status()
    assert (st["days_loaded"], st["days_missing"]) == (1, 1)
    assert st["first_day"] == st["last_day"] == "2025-06-02"
    assert st["rows"]["tcgplayer"] == 8 and st["rows"]["scryfall"] == 0 and st["printings"] == 6
    assert st["archive_files"] == 1 and st["archive_bytes"] > 0
    assert "2025-06-02" not in st["gaps"] + st["no_file"]
    assert st["no_file"] == ["2025-06-09"] and "2025-06-16" in st["gaps"]   # the site has none / never asked


def test_day_and_cents_encoding():
    assert ph.day_num("1970-01-01") == 0 and ph.day_num(date(1970, 1, 2)) == 1
    for d in ("2024-02-08", "2026-02-28", "1999-12-31"):
        assert ph.day_iso(ph.day_num(d)) == d
        assert ph.day_num(date.fromisoformat(d)) == ph.day_num(d)
    assert ph.to_cents(0.1 + 0.2) == 30 and ph.to_cents(1.005) in (100, 101) and ph.to_cents(12.0) == 1200


def test_series_reused_across_days_and_sources(env):
    with db.connect() as conn:
        ph.write_prices(conn, [("n1", "nonfoil", "tcgplayer", "2025-06-02", 1.0),
                               ("n1", "nonfoil", "tcgplayer", "2025-06-03", 2.0),
                               ("n1", "nonfoil", "scryfall", "2025-06-02", 1.1)])
        ph.write_prices(conn, [("n1", "nonfoil", "tcgplayer", "2025-06-04", 3.0)])
        assert conn.execute("SELECT COUNT(*) FROM price_series").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM card_price_history").fetchone()[0] == 4
        ids = ph.series_ids(conn, [("n1", "nonfoil", "tcgplayer"), ("n1", "foil", "tcgplayer")], create=False)
        assert list(ids) == [("n1", "nonfoil", "tcgplayer")]   # no creation without create=True
        assert conn.execute("SELECT COUNT(*) FROM price_series").fetchone()[0] == 2


def test_corrupt_cached_archive_is_redownloaded(env, archives):
    archives["have"]["2025-06-05"] = ROWS
    uni = ph.universe(families=["tst"])
    bad = env / "arch" / "prices-2025-06-05.ppmd.7z"
    bad.parent.mkdir(parents=True, exist_ok=True)
    bad.write_bytes(b"garbage")
    assert ph.load_day(date(2025, 6, 5), uni=uni).status == "failed"
    assert not bad.exists() and archives["calls"] == []
    assert ph.load_day(date(2025, 6, 5), uni=uni).status == "loaded"
    assert archives["calls"] == ["2025-06-05"]


def test_empty_universe_records_nothing_and_notes(env, archives, monkeypatch):
    monkeypatch.setattr(ph.all_printings, "refresh", lambda **k: 0)
    with db.connect() as conn:
        conn.execute("UPDATE cards SET tcgplayer_id = NULL, tcgplayer_etched_id = NULL")
    r = ph.backfill(start="2025-06-02", end="2025-06-09")
    assert r.note and "no printing has a TCGplayer id" in r.note and r.days_loaded == 0
    assert archives["calls"] == []
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM price_history_days").fetchone()[0] == 0


def test_cli_backfill_exits_1_with_note(env, archives, monkeypatch):
    monkeypatch.setattr(ph.all_printings, "refresh", lambda **k: 0)
    from typer.testing import CliRunner
    from magic_manager.cli import app
    with db.connect() as conn:
        conn.execute("UPDATE cards SET tcgplayer_id = NULL, tcgplayer_etched_id = NULL")
    res = CliRunner().invoke(app, ["prices", "backfill", "--from", "2025-06-02", "--to", "2025-06-09"])
    assert res.exit_code == 1 and "no printing has a TCGplayer id" in res.output


def test_recent_missing_day_retried_only_if_checked_early(env, archives, monkeypatch):
    d = date(2025, 6, 9)  # a Monday
    now = {"v": "2025-06-09T12:00:00Z"}
    monkeypatch.setattr(db, "_utcnow_iso", lambda: now["v"])
    monkeypatch.setattr(ph, "_today", lambda: d)
    monkeypatch.setattr(ph, "daily_from", lambda: date(2025, 6, 1))
    r = ph.capture()
    assert r.days_missing >= 1
    with db.connect() as conn:
        assert conn.execute("SELECT status FROM price_history_days WHERE day = '2025-06-09'").fetchone()[0] == "missing"
    # a week later the archive exists: the day was checked on D itself -> retried
    archives["have"]["2025-06-09"] = ROWS
    monkeypatch.setattr(ph, "_today", lambda: date(2025, 6, 16))
    now["v"] = "2025-06-16T12:00:00Z"
    r = ph.backfill(start="2025-06-09", end="2025-06-09")
    assert r.days_loaded == 1
    # first checked when already 5 days old -> trusted as missing, never retried
    monkeypatch.setattr(ph, "_today", lambda: date(2025, 6, 30))
    now["v"] = "2025-06-20T12:00:00Z"
    r = ph.backfill(start="2025-06-16", end="2025-06-16")
    assert r.days_missing == 1
    archives["have"]["2025-06-16"] = ROWS
    now["v"] = "2025-06-30T12:00:00Z"
    r = ph.backfill(start="2025-06-16", end="2025-06-16")
    assert (r.days_loaded, r.days_skipped) == (0, 1)


def test_backfill_stops_on_rate_limit(env, archives, monkeypatch):
    """A 429 stops the run at once (no further requests), the limited day stays
    unrecorded, earlier days are kept, and the CLI exits 1 naming the stop."""
    monkeypatch.setattr(ph, "_today", lambda: date(2025, 6, 6))
    monkeypatch.setattr(ph, "daily_from", lambda: date(2025, 6, 1))
    archives["have"]["2025-06-02"] = ROWS
    real = tcgcsv.archive_day

    def limited(day, dest):
        if day == "2025-06-03":
            archives["calls"].append(day)
            raise tcgcsv.RateLimited("429")
        return real(day, dest)
    monkeypatch.setattr(tcgcsv, "archive_day", limited)
    res = ph.backfill(start="2025-06-02", end="2025-06-06")
    assert res.rate_limited and res.days_loaded == 1 and "rate limiting" in res.note
    assert archives["calls"] == ["2025-06-02", "2025-06-03"]   # nothing asked after the 429
    with db.connect() as conn:
        days = dict(conn.execute("SELECT day, status FROM price_history_days"))
    assert days == {"2025-06-02": "loaded"}                     # 06-03 left for the next run

    from typer.testing import CliRunner
    from magic_manager.cli import app
    out = CliRunner().invoke(app, ["prices", "backfill", "--from", "2025-06-02", "--to", "2025-06-06"])
    assert out.exit_code == 1 and "rate limiting" in out.output


@pytest.mark.parametrize("rc,exc", [(5, tcgcsv.NoArchive), (7, tcgcsv.RateLimited), (3, tcgcsv.RateLimited),
                                    (6, tcgcsv.TcgcsvError)])
def test_archive_day_exit_codes(tmp_path, monkeypatch, rc, exc):
    import subprocess

    from magic_manager import util
    monkeypatch.setattr(util, "run_wrapper",
                        lambda *a, **k: subprocess.CompletedProcess(a, rc, "", "msg"))
    with pytest.raises(exc) as e:
        tcgcsv.archive_day("2025-06-02", tmp_path)
    if exc is tcgcsv.TcgcsvError:
        assert not isinstance(e.value, (tcgcsv.NoArchive, tcgcsv.RateLimited))


def test_backfill_stops_after_failed_streak(env, archives, monkeypatch):
    """A wall of failed downloads (403/503, error pages) stops the run after
    _MAX_FAILED_STREAK days instead of asking for every remaining day."""
    monkeypatch.setattr(ph, "_today", lambda: date(2025, 6, 10))
    monkeypatch.setattr(ph, "daily_from", lambda: date(2025, 6, 1))
    archives["boom"] = {f"2025-06-0{d}" for d in range(2, 10)}
    res = ph.backfill(start="2025-06-02", end="2025-06-09")
    assert res.days_failed == ph._MAX_FAILED_STREAK and "in a row" in res.note
    assert len(archives["calls"]) == ph._MAX_FAILED_STREAK


WRAPPER_CURL = """#!/bin/bash
while [ $# -gt 0 ]; do case "$1" in -o) out="$2"; shift;; esac; shift; done
printf '%s' "$FAKE_BODY" > "$out"; printf '%s' "$FAKE_CODE"
"""


@pytest.mark.skipif(not __import__("shutil").which("bash"), reason="needs bash")
def test_archive_wrapper_429_backoff_and_7z_check(tmp_path):
    """The wrapper itself, with a stub curl on PATH: a non-7z 200 is never cached
    (exit 6), a 429 records the archive backoff (exit 7), the next call is refused
    inside it (exit 3), and the sealed-price backoff file is left alone."""
    import os
    import subprocess

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "curl").write_text(WRAPPER_CURL)
    (bin_dir / "curl").chmod(0o755)
    state, dest = tmp_path / "state", tmp_path / "arch"

    def run(day, code, body):
        env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "TCGCSV_STATE_DIR": str(state),
               "TCGCSV_CACHE_DIR": str(tmp_path / "cache"), "TCGCSV_ARCHIVE_GAP_MS": "0",
               "FAKE_CODE": code, "FAKE_BODY": body}
        return subprocess.run(["bash", str(tcgcsv.WRAPPER), "archive", day, str(dest)],
                              env=env, capture_output=True, text=True, timeout=60).returncode

    assert run("2025-01-01", "200", "<html>") == 6 and not list(dest.glob("*"))
    assert run("2025-01-02", "200", "7z..") == 0 and (dest / "prices-2025-01-02.ppmd.7z").exists()
    assert run("2025-01-03", "429", "") == 7
    assert (state / "archive_backoff_until").exists() and not (state / "backoff_until").exists()
    assert run("2025-01-04", "200", "7z..") == 3
