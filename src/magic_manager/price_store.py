"""The daily price files' second home: the releases of a separate PRIVATE GitHub
repository (``config/price_history.toml`` ``[github] repo``).

That repository's scheduled workflow (kept here as
``deploy/price-files/price-files.yml``) runs this repo's ``mm prices store``
every day, so files keep arriving when nobody runs ``mm prices capture`` at
home. ``mm prices capture --from-github`` copies the ones missing here into
:func:`price_history.archive_dir` and loads them.

One release per year (``price-files-2026``), one asset per day, named exactly
like the local file. Nothing here deletes or overwrites a stored file, on GitHub
or here (CLAUDE.md core rule 6); only an interrupted, empty upload is cleared.
Storing is refused unless that repo is private: the files are tcgcsv.com's data,
not ours to publish. Every GitHub call goes through the
``gh`` CLI (its own sign-in; ``GH_TOKEN`` in the workflow)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Callable

import py7zr

from . import config as config_mod, price_history as ph, tcgcsv

ROOT = Path(__file__).resolve().parents[2]
GH_TIMEOUT = 300
MAX_DOWNLOADS = 10   # per run: tcgcsv limits a client after ~15 in a row
# A day is late when it still isn't stored this many days on; older than the
# window it no longer fails the run (tcgcsv may simply never have published it).
LATE_AFTER_DAYS, LATE_WINDOW_DAYS = 2, 7
_NAME = re.compile(r"^prices-(\d{4}-\d\d-\d\d)\.ppmd\.7z$")
_MAX_IN_A_ROW = 3


class StoreError(RuntimeError):
    """GitHub couldn't be read or written (the message says why)."""


@dataclass
class StoreResult:
    uploaded: list[str] = field(default_factory=list)
    late: list[str] = field(default_factory=list)   # days that should be stored by now and aren't
    failed: list[str] = field(default_factory=list)   # fetched or uploaded with an error this run
    older_missing: list[str] = field(default_factory=list)   # still to come, or never published
    note: str | None = None

    def as_dict(self) -> dict:
        return asdict(self)


def repo() -> str:
    """``owner/name`` of the repository that keeps the files."""
    name = (config_mod.load_toml("price_history.toml").get("github") or {}).get("repo")
    if not isinstance(name, str) or not re.fullmatch(r"[\w.-]+/[\w.-]+", name):
        raise StoreError('config/price_history.toml needs [github] repo = "owner/name"')
    return name


def _gh(*args: str, missing_ok: bool = False) -> str | None:
    """``gh``'s stdout, always about :func:`repo`; None for a 404 when ``missing_ok``."""
    env = {**os.environ, "GH_REPO": repo()}   # fills {owner}/{repo} and names it for `gh release`
    try:
        res = subprocess.run(["gh", *args], cwd=ROOT, env=env, capture_output=True, text=True,
                             timeout=GH_TIMEOUT)
    except FileNotFoundError as e:
        raise StoreError("the GitHub CLI (gh) isn't installed") from e
    except subprocess.TimeoutExpired as e:
        raise StoreError(f"GitHub didn't answer within {GH_TIMEOUT} s") from e
    if res.returncode == 0:
        return res.stdout
    if missing_ok and "HTTP 404" in res.stderr:
        return None
    raise StoreError(f"gh {' '.join(args[:2])} failed: {res.stderr.strip() or res.stdout.strip()}")


def _tag(day: str) -> str:
    return f"price-files-{day[:4]}"


def _is_private() -> bool:
    """Also proves this sign-in can see the repo: GitHub answers 404 for a private
    one it can't, which would otherwise read as "nothing stored"."""
    out = _gh("api", "repos/{owner}/{repo}", "--jq", ".private", missing_ok=True)
    if out is None:
        raise StoreError(f"GitHub doesn't show {repo()} to the current gh sign-in (check `gh auth status`)")
    return out.strip() == "true"


def require_private() -> None:
    if not _is_private():
        raise StoreError(f"{repo()} is public — price files are only stored in a private one "
                         "(they are tcgcsv.com's data, not ours to publish)")


def _assets() -> tuple[set[str], dict[str, int]]:
    """(days with a finished upload, {day: asset id} of interrupted uploads, which hold no file)."""
    done: set[str] = set()
    broken: dict[str, int] = {}
    for y in range(int(ph.FIRST_ARCHIVE_DAY[:4]), ph._today().year + 1):
        rel = _gh("api", f"repos/{{owner}}/{{repo}}/releases/tags/price-files-{y}", "--jq", ".id", missing_ok=True)
        if rel is None:
            continue
        listing = _gh("api", "--paginate", f"repos/{{owner}}/{{repo}}/releases/{rel.strip()}/assets?per_page=100",
                      "--jq", ".[] | [.name, .state, .id] | @json") or ""
        for name, state, asset_id in map(json.loads, listing.splitlines()):
            if not (m := _NAME.match(name)):
                continue
            if state == "uploaded":
                done.add(m[1])
            else:
                broken[m[1]] = asset_id
    return done, broken


def stored() -> set[str]:
    """The days GitHub holds a finished upload for."""
    return _assets()[0]


def _readable(path: Path) -> bool:
    """The file opens as a price archive (a truncated one doesn't)."""
    try:
        with py7zr.SevenZipFile(path) as z:
            return bool(z.getnames())
    except Exception:  # noqa: BLE001 — py7zr raises many types for a bad file
        return False


def _local_days() -> dict[str, Path]:
    d = ph.archive_dir()
    return {m[1]: p for p in sorted(d.glob("prices-*.7z")) if (m := _NAME.match(p.name))} if d.is_dir() else {}


def store(*, max_downloads: int = MAX_DOWNLOADS, progress: Callable[[str], None] | None = None) -> StoreResult:
    """Upload every price file GitHub lacks: the ones already here, then — newest
    first, at most ``max_downloads`` — the wanted days it has to fetch from tcgcsv.
    One day's problem never stops the others; a rate limit or
    ``_MAX_IN_A_ROW`` failures in a row does."""
    say = progress or (lambda _m: None)
    require_private()
    today = ph._today()
    (have, broken), local, res = _assets(), _local_days(), StoreResult()
    releases: set[str] = set()

    def upload(day: str, path: Path) -> bool:
        try:
            if not _readable(path):
                raise StoreError(f"{path.name} can't be read as a price file; not uploaded")
            tag = _tag(day)
            if tag not in releases:
                if _gh("api", f"repos/{{owner}}/{{repo}}/releases/tags/{tag}", "--jq", ".id", missing_ok=True) is None:
                    _gh("release", "create", tag, "--title", f"Price files {day[:4]}", "--latest=false",
                        "--notes", "TCGplayer daily price files (tcgcsv.com). Kept forever: do not delete.")
                releases.add(tag)
            if day in broken:   # an interrupted upload: no file in it, but it holds the name
                _gh("api", "-X", "DELETE", f"repos/{{owner}}/{{repo}}/releases/assets/{broken.pop(day)}")
            _gh("release", "upload", tag, str(path))   # refuses an existing name: a stored file is never replaced
        except StoreError as e:
            res.failed.append(day)
            say(f"{day}: {e}")
            return False
        have.add(day)
        res.uploaded.append(day)
        say(f"stored {day}")
        return True

    in_a_row = 0
    for day, path in local.items():
        if day not in have:
            in_a_row = 0 if upload(day, path) else in_a_row + 1
            if in_a_row >= _MAX_IN_A_ROW:
                raise StoreError(f"{in_a_row} uploads failed in a row — stopped")
    wanted = [d.isoformat() for d in ph.wanted_days(ph.daily_from(), today, daily=ph.daily_from())]
    ph.archive_dir().mkdir(parents=True, exist_ok=True)
    in_a_row = 0
    for day in [d for d in reversed(wanted) if d not in have and d not in local][:max_downloads]:
        try:
            ok = upload(day, tcgcsv.archive_day(day, ph.archive_dir()))
        except tcgcsv.NoArchive:
            say(f"{day}: not published")
            continue
        except tcgcsv.RateLimited as e:   # the rest waits for the next run
            res.note = f"stopped at {day}: {e}"
            break
        except tcgcsv.TcgcsvError as e:
            say(f"{day}: {e}")
            res.failed.append(day)
            ok = False
        in_a_row = 0 if ok else in_a_row + 1
        if in_a_row >= _MAX_IN_A_ROW:
            res.note = f"stopped at {day}: {in_a_row} days failed in a row"
            break
    first, last = today - timedelta(days=LATE_WINDOW_DAYS), today - timedelta(days=LATE_AFTER_DAYS)
    res.late = [d for d in wanted if first <= date.fromisoformat(d) <= last and d not in have]
    res.older_missing = [d for d in wanted if date.fromisoformat(d) < first and d not in have]
    return res


def pull(*, progress: Callable[[str], None] | None = None) -> tuple[list[str], list[str]]:
    """Copy the price files GitHub has and this computer doesn't into the local
    archive folder. Returns (days copied, days whose GitHub copy is unusable) —
    those, and days already set aside here as ``.bad``, are left to tcgcsv."""
    say = progress or (lambda _m: None)
    _is_private()   # raises when this sign-in can't see the repo
    dest = ph.archive_dir()
    dest.mkdir(parents=True, exist_ok=True)
    set_aside = {p.name[7:17] for p in dest.glob("prices-*.bad")}
    copied: list[str] = []
    bad: list[str] = []
    for day in sorted(stored() - _local_days().keys() - set_aside):
        name = ph._archive_path(day).name
        with tempfile.TemporaryDirectory(dir=dest, prefix=".pull-") as tmp:   # same disk, so the move is atomic
            _gh("release", "download", _tag(day), "--pattern", name, "--dir", tmp)
            got = Path(tmp) / name
            if not _readable(got):
                bad.append(day)
                say(f"{day}: GitHub's copy can't be read; left out")
                continue
            got.replace(dest / name)
        copied.append(day)
        say(f"copied {day} from GitHub")
    return copied, bad
