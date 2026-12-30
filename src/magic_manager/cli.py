"""``mm`` CLI: orchestrates set syncing, master-list generation, list import,
and exports.

Run via ``uv run mm …`` from the repo root.
"""

from __future__ import annotations

import json
import os
import shlex
import sys
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import typer

from . import (
    audit as audit_mod,
    db,
    decks as decks_mod,
    earmarks as earmarks_mod,
    exports,
    front_cards as front_cards_mod,
    ingest as ingest_mod,
    intake as intake_mod,
    interactive,
    inventory as inv_mod,
    mtgjson as mtgjson_mod,
    scryfall_urls as scryfall_urls_mod,
    sealed as sealed_mod,
    selectors as sel_mod,
    sets as sets_mod,
    sld as sld_mod,
    util,
    wishlist as wishlist_mod,
)

CHECKLISTS_DIR = Path("checklists")
PROCESSED_DIR = CHECKLISTS_DIR / "processed"
# Backwards-compat alias — older code paths and migration helpers reference
# INPUT_DIR. Both names point at the same Path; the directory itself was
# renamed from ``input/`` → ``checklists/`` in V1.6.
INPUT_DIR = CHECKLISTS_DIR

# Exit codes used by master-list collision detection. The `generate-set-checklist`
# skill reads these to decide whether to prompt for ingest-or-force.
EXIT_UNPROCESSED_INTAKE = 3
# Ingest collision: file SHA matches a prior successful ingest_log row.
EXIT_DUPLICATE_INGEST = 4
# Modify checklist refused: rows it would change moved since it was generated.
EXIT_STALE_CHECKLIST = 5

VALID_RARITIES = ("mythic", "rare", "uncommon", "common", "bonus", "special")

app = typer.Typer(no_args_is_help=True, add_completion=False,
                  help="Local-first MTG collection / set / wishlist manager.")
set_app = typer.Typer(no_args_is_help=True, help="Set sync and master-list generation.")
inventory_app = typer.Typer(no_args_is_help=True, help="Cards I physically own (V2 fact table).")
wishlist_app = typer.Typer(no_args_is_help=True, help="Cards I want, organized by free-text category.")
deck_app = typer.Typer(no_args_is_help=True, help="Decks: compositions independent of ownership.")
query_app = typer.Typer(no_args_is_help=True,
                        help="Run V2 selector queries against the local DB (show/value/xlsx/url/top/total/multiples/stats).")

checklists_app = typer.Typer(no_args_is_help=True,
                             help="Inspect inventory checklists in checklists/.")
mtgjson_app = typer.Typer(no_args_is_help=True,
                          help="Read MTGJSON.com data (precon decks, set files, etc.).")
db_app = typer.Typer(no_args_is_help=True,
                     help="Manage the local SQLite DB: snapshots, restore, integrity.")
audit_app = typer.Typer(no_args_is_help=True,
                        help="Consistency checks + repair for the local DB.")
earmark_app = typer.Typer(no_args_is_help=True,
                          help="Watchlist of sealed products across storefronts.")
edhrec_app = typer.Typer(no_args_is_help=True,
                         help="EDHREC community signal: commander/card inclusion + rankings.")
functions_app = typer.Typer(
    no_args_is_help=True,
    help="Card-function catalog: tag cards by what their text does, find cards by function, "
         "similar cards, a commander's cards of interest (docs/card-functions.md).")
collection_app = typer.Typer(no_args_is_help=True,
                             help="Import/export the collection (inventory) to/from external "
                                  "services via CSV, with a diff-review-and-approve step.")

app.add_typer(set_app, name="set")
app.add_typer(inventory_app, name="inventory")
app.add_typer(wishlist_app, name="wishlist")
app.add_typer(deck_app, name="deck")
app.add_typer(query_app, name="query")
app.add_typer(checklists_app, name="checklists")
# Back-compat alias for muscle memory: ``mm input list`` still works.
app.add_typer(checklists_app, name="input")
app.add_typer(mtgjson_app, name="mtgjson")
app.add_typer(db_app, name="db")
app.add_typer(audit_app, name="audit")
app.add_typer(earmark_app, name="earmark")
earmark_card_app = typer.Typer(no_args_is_help=True,
                               help="Earmarked cards: singles you're interested in (to collect, or a deck idea).")
earmark_app.add_typer(earmark_card_app, name="card")
app.add_typer(edhrec_app, name="edhrec")
app.add_typer(functions_app, name="functions")
app.add_typer(collection_app, name="collection")


secret_app = typer.Typer(no_args_is_help=True,
                         help="Where secrets come from: your personal Mana Pool login (for reading your cart) and the hosted sign-in OAuth apps. They live in the gitignored .env at the repo root.")
app.add_typer(secret_app, name="secret")


@secret_app.command("status")
def secret_status():
    """Where each personal secret comes from: environment, .env or not set (names only — values are never shown)."""
    from . import secrets as secrets_mod
    from . import auth
    from . import offsite
    for name in (*secrets_mod.PERSONAL, *auth.SECRETS, offsite.ENV_URL, offsite.ENV_KEY_ID, offsite.ENV_SECRET):
        typer.echo(f"{name}: {secrets_mod.source(name) or 'not set'}")


auth_app = typer.Typer(no_args_is_help=True,
                       help="Hosted sign-in (MM_MODE=hosted): invites, users, sign-outs, disable/enable, per-user flags. Writes auth.db (the Admin page's CLI twin).")
app.add_typer(auth_app, name="auth")


def _parse_duration(text: str):
    from datetime import timedelta
    import re as _re
    m = _re.fullmatch(r"\s*(\d+)\s*([dhm])\s*", text.lower())
    if not m or int(m.group(1)) <= 0:
        raise typer.BadParameter("use a number and d, h or m — e.g. 7d, 12h, 30m")
    n, unit = int(m.group(1)), m.group(2)
    return {"d": timedelta(days=n), "h": timedelta(hours=n), "m": timedelta(minutes=n)}[unit]


@auth_app.command("invite")
def auth_invite(
    admin: bool = typer.Option(False, "--admin", help="The invited person becomes an admin."),
    expires: str = typer.Option("7d", "--expires", help="How long the invite stays usable (e.g. 7d, 12h, 30m)."),
    as_json: bool = typer.Option(False, "--json", help="Print JSON."),
):
    """Mint a single-use invite code. It is printed ONCE (only its hash is stored).
    The Admin page's *Invite someone* does the same."""
    from .auth import admin as auth_admin
    try:
        inv = auth_admin.mint_invite(is_admin=admin, expires_in=_parse_duration(expires))
    except PermissionError as e:  # profiles closed (the kill switch): admins only
        typer.echo(f"error: {e} Pass --admin to invite an admin.", err=True)
        raise typer.Exit(2)
    if as_json:
        typer.echo(json.dumps({"code": inv.code, "admin": inv.is_admin, "expires_at": inv.expires_at, "url": inv.url}))
        return
    typer.echo(f"invite ({'admin' if inv.is_admin else 'member'}, single use, expires {inv.expires_at}):")
    typer.echo(f"  {inv.url or inv.code}")
    if not inv.url:
        typer.echo("  (set MM_PUBLIC_ORIGIN to print a sign-in link; the person opens /?invite=<code>)")


@auth_app.command("users")
def auth_users(as_json: bool = typer.Option(False, "--json", help="Print JSON.")):
    """Everyone who can sign in: id, name, email, admin, linked providers, last seen,
    live sessions, disabled, and their flag overrides."""
    from .auth import admin as auth_admin
    rows = [{"id": u.id, "display_name": u.display_name, "email": u.email, "admin": u.is_admin,
             "providers": u.providers, "created_at": u.created_at, "last_seen_at": u.last_seen_at,
             "sessions": u.sessions, "disabled_at": u.disabled_at,
             "overrides": {f.name: f.override for f in u.flags if f.override is not None}}
            for u in auth_admin.users()]
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
        return
    if not rows:
        typer.echo("no users yet — mint an invite: mm auth invite --admin")
        return
    for r in rows:
        flags = ", ".join(x for x in ("admin" if r["admin"] else "", "DISABLED" if r["disabled_at"] else "") if x)
        over = " ".join(f"{k}={'on' if v else 'off'}" for k, v in r["overrides"].items())
        typer.echo(f"{r['id']}  {r['display_name']}  {r['email'] or '-'}  [{', '.join(r['providers'])}]"
                   f"  seen {r['last_seen_at'] or 'never'}" + (f"  ({flags})" if flags else "")
                   + (f"  flags: {over}" if over else ""))


@auth_app.command("revoke")
def auth_revoke(
    user: str = typer.Option(..., "--user", help="The user id (see mm auth users)."),
    disable: bool = typer.Option(False, "--disable", help="Also disable the user: they can't sign in again."),
):
    """Sign a user out everywhere (ends every session); --disable also blocks future sign-ins."""
    from .auth import admin as auth_admin
    try:
        n = auth_admin.disable(user) if disable else auth_admin.sign_out(user)
    except LookupError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    typer.echo(f"ended {n} session(s)" + ("; user disabled" if disable else ""))


@auth_app.command("enable")
def auth_enable(user: str = typer.Option(..., "--user", help="The user id (see mm auth users).")):
    """Let a disabled user sign in again."""
    from .auth import admin as auth_admin
    try:
        auth_admin.enable(user)
    except LookupError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    typer.echo("user enabled — they can sign in again")


@auth_app.command("flag")
def auth_flag(
    user: str = typer.Option(..., "--user", help="The user id (see mm auth users)."),
    flag: str = typer.Option(..., "--flag", help="A flag declared in config/features.toml."),
    value: str = typer.Option(..., "--set", help="on | off | default (removes the override)."),
):
    """Override one feature flag for one user (hosted). Paths that run on the owner's
    machine or logins stay admin-only whatever the flag says."""
    from .auth import admin as auth_admin
    choice = {"on": True, "off": False, "default": None}.get(value.strip().lower(), "bad")
    if choice == "bad":
        typer.echo("error: --set must be on, off or default", err=True)
        raise typer.Exit(2)
    try:
        auth_admin.set_flag(user, flag, choice)
    except (LookupError, ValueError) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    typer.echo(f"{flag} for {user}: {value.strip().lower()}")


flags_app = typer.Typer(no_args_is_help=True,
                        help="Feature flags for everyone on this instance (the flag picker's CLI twin). Writes auth.db; MM_FEATURES still pins.")
app.add_typer(flags_app, name="flags")


@flags_app.command("ls")
def flags_ls(json_out: bool = typer.Option(False, "--json", help="Machine-readable output.")):
    """Every flag: effective value, the layer that set it, the 'everyone' value and whether the env pins it."""
    from . import features
    defs = features.declared()
    rows = [{"name": k, "title": defs[k].title, "kind": defs[k].kind, "effective": r.value, "source": r.source,
             "everyone": r.everyone, "pinned_by_env": r.pinned_by_env}
            for k, r in features.resolve(None).items()]
    if json_out:
        typer.echo(json.dumps(rows, indent=2))
        return
    for r in rows:
        every = "-" if r["everyone"] is None else ("on" if r["everyone"] else "off")
        typer.echo(f"{r['name']:<16} {'on' if r['effective'] else 'off':<4} source={r['source']:<10} "
                   f"everyone={every}" + ("  (pinned by MM_FEATURES)" if r["pinned_by_env"] else ""))


@flags_app.command("set")
def flags_set(
    flag: str = typer.Argument(..., help="A flag declared in config/features.toml."),
    value: str = typer.Argument(..., help="on | off | default (clears the everyone value)."),
    json_out: bool = typer.Option(False, "--json", help="Machine-readable output."),
):
    """Set a flag for everyone on this instance."""
    from . import features
    choice = {"on": True, "off": False, "default": None}.get(value.strip().lower(), "bad")
    if choice == "bad":
        typer.echo("error: value must be on, off or default", err=True)
        raise typer.Exit(2)
    try:
        features.set_instance(flag, choice)
    except ValueError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    r = features.resolve(None)[flag]
    if json_out:
        typer.echo(json.dumps({"name": flag, "effective": r.value, "source": r.source, "everyone": r.everyone,
                               "pinned_by_env": r.pinned_by_env}))
        return
    typer.echo(f"{flag} for everyone: {value.strip().lower()}"
               + ("  (MM_FEATURES still pins it)" if r.pinned_by_env else ""))


prefs_app = typer.Typer(no_args_is_help=True,
                        help="'What counts' preferences (Settings → What counts): which sets, prints and rarities count in Collection, checklists and missing lists.")
app.add_typer(prefs_app, name="prefs")


@prefs_app.command("ls")
def prefs_ls(json_out: bool = typer.Option(False, "--json", help="Machine-readable output.")):
    """Every preference: current value, default (* = changed from the default)."""
    from . import collection_prefs
    rows = collection_prefs.describe()
    if json_out:
        typer.echo(json.dumps(rows, indent=2))
        return
    for r in rows:
        val = ",".join(r["value"]) if r["kind"] == "multi" else r["value"]
        dflt = ",".join(r["default"]) if r["kind"] == "multi" else r["default"]
        typer.echo(f"{r['key']:<18} {val}" + (f"   (default: {dflt}) *" if r["changed"] else ""))


@prefs_app.command("set")
def prefs_set(
    key: str = typer.Argument(..., help="A preference key (see mm prefs ls)."),
    values: list[str] = typer.Argument(..., help="One value (choice keys) or several (multi keys)."),
):
    """Set a preference. Multi keys take several values (set_types, missing_rarities); choice keys exactly one."""
    from . import collection_prefs
    d = next((x for x in collection_prefs.DEFINITIONS if x.key == key), None)
    if d is not None and d.kind == "choice" and len(values) != 1:
        typer.echo(f"error: {key} takes exactly one value", err=True)
        raise typer.Exit(2)
    try:
        collection_prefs.update(key, values if (d is not None and d.kind == "multi") else values[0])
    except (LookupError, ValueError) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    typer.echo(f"{key}: {', '.join(values)}")


@prefs_app.command("reset")
def prefs_reset(key: str = typer.Argument(..., help="A preference key (see mm prefs ls).")):
    """Reset a preference to its default."""
    from . import collection_prefs
    try:
        collection_prefs.update(key, None)
    except (LookupError, ValueError) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    typer.echo(f"{key}: reset to default")


@prefs_app.command("rules")
def prefs_rules(
    family: str = typer.Argument(..., help="A family code (e.g. xln)."),
    json_out: bool = typer.Option(False, "--json", help="Machine-readable output."),
):
    """A family's print rules: your switch (group = none; * = set), what applies now, prints, owned."""
    from . import collection_prefs, selectors
    try:
        rows = selectors.family_rule_catalog(family)
    except LookupError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    all_rules = selectors.family_rule_all(family)
    if json_out:
        typer.echo(json.dumps({"code": family.lower(), "all_rules": all_rules,
                               "by_family": collection_prefs.get().by_family == "on", "rules": rows}, indent=2))
        return
    typer.echo(f"All rules: {all_rules or 'shipped'}"
               + ("" if collection_prefs.get().by_family == "on"
                  else "   (not applied: mm prefs set by_family on)"))
    for r in rows:
        prints = "-" if r["prints"] is None else r["prints"]
        owned = "-" if r["owned"] is None else r["owned"]
        typer.echo(f"{r['id']}  {r['state'] or 'group':<5}{'*' if r['changed'] else ' '}  "
                   f"now {r['effective']:<5} ({r['source']})  "
                   f"{prints!s:>5} prints  {owned!s:>4} owned  {r['description']}")


def _note_by_family_off() -> None:
    from . import collection_prefs
    if collection_prefs.get().by_family != "on":
        typer.echo("(not applied: mm prefs set by_family on)", err=True)


@prefs_app.command("rule")
def prefs_rule(
    family: str = typer.Argument(..., help="A family code (see mm prefs rules)."),
    rule_id: str = typer.Argument(..., help="A rule id (see mm prefs rules <family>)."),
    state: str = typer.Argument(..., help="count | chase | hide | group (follow All rules, else the shipped state)."),
):
    """Set one family rule for you: count (does nothing), chase (premium print) or hide (left out)."""
    from . import collection_prefs
    try:
        collection_prefs.set_family_rule(family, rule_id, None if state == "group" else state)
    except (LookupError, ValueError) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    typer.echo(f"{family.lower()} {rule_id}: {state}")
    _note_by_family_off()


@prefs_app.command("rule-reset")
def prefs_rule_reset(
    family: str = typer.Argument(..., help="A family code (see mm prefs rules)."),
    rule_id: str = typer.Argument(..., help="A rule id (see mm prefs rules <family>)."),
):
    """Take one family rule's own switch off (it follows All rules, else the shipped state)."""
    from . import collection_prefs
    try:
        collection_prefs.set_family_rule(family, rule_id, None)
    except (LookupError, ValueError) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    typer.echo(f"{family.lower()} {rule_id}: group")


@prefs_app.command("family-all")
def prefs_family_all(
    family: str = typer.Argument(..., help="A family code (see mm prefs rules)."),
    state: str = typer.Argument(..., help="count | chase | hide | shipped (the shipped rules)."),
):
    """Set what ALL of a family's rules do unless one is set on its own (needs by_family on to apply)."""
    from . import collection_prefs
    try:
        collection_prefs.set_family_all(family, None if state == "shipped" else state)
    except (LookupError, ValueError) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    typer.echo(f"{family.lower()} all rules: {state}")
    _note_by_family_off()


@prefs_app.command("kinds")
def prefs_kinds(json_out: bool = typer.Option(False, "--json", help="Machine-readable output.")):
    """The variant kinds: your switch (group = follows variant_prints) and what applies now."""
    from . import selectors
    rows = selectors.variant_kind_catalog()
    if json_out:
        typer.echo(json.dumps(rows, indent=2))
        return
    for r in rows:
        typer.echo(f"{r['key']:<16} {r['state'] or 'group':<6} now {r['effective']:<5} {r['label']}")


@prefs_app.command("kind")
def prefs_kind(
    kind: str = typer.Argument(..., help="A variant kind (see mm prefs kinds)."),
    state: str = typer.Argument(..., help="hide | show | group (follow variant_prints)."),
):
    """Leave one kind of variant print out of, or include it in, your collection."""
    from . import collection_prefs
    try:
        collection_prefs.set_variant_kind(kind, None if state == "group" else state)
    except (LookupError, ValueError) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    typer.echo(f"{kind}: {state}")


@auth_app.command("flags")
def auth_flags(
    user: str = typer.Option(..., "--user", help="The user id (see mm auth users)."),
    as_json: bool = typer.Option(False, "--json", help="Print JSON."),
):
    """Every flag for one user: the default, their override and the effective value."""
    from .auth import admin as auth_admin
    try:
        row = auth_admin.user(user)
    except LookupError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    if as_json:
        typer.echo(json.dumps([vars(f) for f in row.flags], indent=2))
        return
    for f in row.flags:
        over = "default" if f.override is None else ("on" if f.override else "off")
        pinned = f"  (owner-only here: {', '.join(f.owner_paths)})" if f.owner_paths else ""
        typer.echo(f"{f.name}: {'on' if f.effective else 'off'}  [override: {over}; default {'on' if f.default else 'off'}]{pinned}")


@auth_app.command("bind")
def auth_bind(
    user: str = typer.Option(..., "--user", help="The auth user id (see mm auth users) — usually the owner, after their first sign-in."),
    file: str = typer.Option("owner", "--file", help="The split user file to hand over: users/<file>.db (mm db split writes users/owner.db)."),
    as_json: bool = typer.Option(False, "--json", help="Print the result as JSON."),
):
    """Make an existing split collection file (default users/owner.db) that user's
    collection: it becomes users/<user>.db. The user's own file from their first
    sign-in must still be empty; it is moved to <data dir>/replaced/. Stop the server first.
    Afterwards split-layout CLI commands need MM_USER=<user> (users/owner.db is gone)."""
    import json
    from . import layout as layout_mod, userfiles
    from .auth import store as auth_store
    if db.layout_kind() != "split":
        typer.echo("error: needs the split layout (MM_LAYOUT=split, MM_DATA_DIR=<dir>)", err=True)
        raise typer.Exit(2)
    if auth_store.get_user(user) is None:
        typer.echo(f"error: no user {user!r} (see `mm auth users`)", err=True)
        raise typer.Exit(2)
    try:
        r = userfiles.bind_file(db.data_dir(), user, file)
    except (userfiles.UserFileError, layout_mod.LayoutError) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    if as_json:
        typer.echo(json.dumps(vars(r)))
        return
    typer.echo(f"bound {r.source} → {r.target}" + (f"; the empty profile moved to {r.replaced}" if r.replaced else ""))


@auth_app.command("delete-user")
def auth_delete_user(
    user: str = typer.Argument(..., help="The user id (see mm auth users)."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Confirm: delete this account and every file of their collection."),
    force: bool = typer.Option(False, "--force", help="Delete even if their collection file looks open (a job may be running; e.g. after a crash)."),
    as_json: bool = typer.Option(False, "--json", help="Print the result as JSON."),
):
    """Delete an account (hosted, split layout): sign-in off and sessions ended, then
    their collection file, its restore point and snapshots, their analytics, and their
    auth rows (unused invites they made are deleted; used ones are unlinked). Refused
    for the last admin. Re-running finishes a half-done delete. Admins can delete an
    account but never read it."""
    import json as _json
    from . import account, layout as layout_mod, userfiles
    if db.layout_kind() != "split":
        typer.echo("error: needs the split layout (MM_LAYOUT=split, MM_DATA_DIR=<dir>)", err=True)
        raise typer.Exit(2)
    if not layout_mod.AUTH_ID_RE.fullmatch(user):
        typer.echo(f"error: {user!r} is not a user id (see `mm auth users`)", err=True)
        raise typer.Exit(2)
    if not force:
        f = userfiles.path_for(db.data_dir(), user)
        if f.exists() and (side := db.sidecars(f)):
            typer.echo(f"error: {f.name} looks open ({', '.join(p.name for p in side)}) — a job may be running. "
                       "Stop the server (or wait), or pass --force after a crash.", err=True)
            raise typer.Exit(2)
    try:
        account.check_not_last_admin(user)
    except account.LastAdmin as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    if not yes and not interactive.confirm(f"Delete account {user} and every file of their collection?", flag="--yes"):
        typer.echo("nothing deleted")
        raise typer.Exit(1)
    try:
        out = account.delete_account(user)
    except account.LastAdmin as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    if as_json:
        typer.echo(_json.dumps(vars(out)))
        return
    ended = "already signed out" if out.sessions_ended is None else f"ended {out.sessions_ended} session(s)"
    typer.echo(f"deleted {user}: {ended}; removed {len(out.files)} file(s), {out.analytics_events} analytics event(s)"
               f"; auth row {'removed' if out.user_row else 'already gone'}"
               f"; invites deleted {out.invites_deleted}, unlinked {out.invites_unlinked}")


account_app = typer.Typer(no_args_is_help=True,
                          help="Your account's data: download a copy (the web's Settings → Account → Download my data).")
app.add_typer(account_app, name="account")


@account_app.command("export")
def account_export(
    to: Path = typer.Option(..., "--to", help="Zip file to write (a directory gets magic-manager-export-<date>.zip)."),
    force: bool = typer.Option(False, "--force", help="Replace an existing file."),
    as_json: bool = typer.Option(False, "--json", help="Print what was written as JSON."),
):
    """Write your data as one zip: my-collection.db (your tables only — never the card
    catalog), readable CSVs and a README. Single layout: this DB's user tables; split:
    the users/<MM_USER>.db file."""
    import json as _json
    from . import account
    from . import layout as layout_mod
    try:
        out = account.write_export(to, force=force)
    except FileExistsError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    except (account.ExportFailed, layout_mod.LayoutError) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(1)
    dest = to / out.filename if to.is_dir() else to
    if as_json:
        typer.echo(_json.dumps({"path": str(dest), "bytes": len(out.data), "layout": out.layout,
                                "tables": out.tables, "csv_rows": out.sheets}))
        return
    typer.echo(f"wrote {dest} ({len(out.data) / 1024:,.0f} KB, {out.layout} layout)")
    for t, n in out.tables.items():
        typer.echo(f"  {t:24} {n:>9,}")


analytics_app = typer.Typer(no_args_is_help=True,
                            help="Self-hosted product analytics: dashboards, saved SQL, consent, retention (docs/analytics.md).")
app.add_typer(analytics_app, name="analytics")

scrapers_app = typer.Typer(no_args_is_help=True,
                           help="Scraper health: is each site's scrape still reading right? (docs/scraper-health.md)")
app.add_typer(scrapers_app, name="scrapers")

prices_app = typer.Typer(no_args_is_help=True,
                         help="Card price history: load the TCGplayer daily archive, capture, status, trend.")
app.add_typer(prices_app, name="prices")


def _prices_result(res, as_json: bool) -> None:
    """Print a BackfillResult; exit 1 when any day failed, it was rate limited, or it had nothing to load."""
    if as_json:
        typer.echo(json.dumps(res.as_dict()))
    else:
        typer.echo(f"days loaded {res.days_loaded}, skipped {res.days_skipped}, "
                   f"missing {res.days_missing}, failed {res.days_failed}; {res.rows} rows")
        for day, detail in res.failures:
            typer.echo(f"  failed {day}: {detail}", err=True)
    if res.note and (res.rate_limited or not res.days_loaded):
        typer.echo(f"error: {res.note}", err=True)
        raise typer.Exit(1)
    if res.days_failed:
        raise typer.Exit(1)


@prices_app.command("backfill")
def prices_backfill(
    from_: str = typer.Option(None, "--from", help="First day, YYYY-MM-DD (default: first archive day)."),
    to: str = typer.Option(None, "--to", help="Last day, YYYY-MM-DD (default: today, UTC)."),
    families: str = typer.Option(None, "--families", help="Load only these set families again, comma-separated (default: every card)."),
    force: bool = typer.Option(False, "--force", help="Reload days already loaded / recorded missing."),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output."),
):
    """Load the TCGplayer daily price archive into card price history (resumable)."""
    from . import price_history
    try:
        res = price_history.backfill(
            start=from_, end=to, force=force,
            families=[f.strip() for f in families.split(",") if f.strip()] if families else None,
            progress=lambda m: typer.echo(m, err=True))
    except ValueError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    _prices_result(res, as_json)


@prices_app.command("capture")
def prices_capture(
    from_github: bool = typer.Option(False, "--from-github",
                                     help="First copy the price files GitHub has stored and this computer lacks."),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output."),
):
    """Top card price history up to today, filling any day since the daily start that has no prices."""
    from . import price_history, price_store
    bad: list[str] = []
    if from_github:
        try:
            days, bad = price_store.pull(progress=lambda m: typer.echo(m, err=True))
        except price_store.StoreError as e:
            typer.echo(f"error: {e}", err=True)
            raise typer.Exit(1)
        typer.echo(f"{len(days)} files copied from GitHub", err=True)
        if bad:
            typer.echo(f"warning: GitHub's copy can't be read for: {', '.join(bad)}", err=True)
    _prices_result(price_history.capture(progress=lambda m: typer.echo(m, err=True)), as_json)


@prices_app.command("store")
def prices_store(
    max_downloads: int = typer.Option(None, "--max-downloads", min=0,
                                      help="Most files to fetch from tcgcsv in one run (default 10; 0 = only upload local ones)."),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output."),
):
    """Keep the daily price files in the private price file repository on GitHub (what its daily job runs).

    Uploads local files GitHub lacks, then fetches missing days. Exit 1 when a recent day is overdue."""
    from . import price_store
    try:
        res = price_store.store(max_downloads=price_store.MAX_DOWNLOADS if max_downloads is None else max_downloads,
                                progress=lambda m: typer.echo(m, err=True))
    except price_store.StoreError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(1)
    typer.echo(json.dumps(res.as_dict()) if as_json else f"{len(res.uploaded)} files stored on GitHub")
    if res.note:
        typer.echo(res.note, err=True)
    if res.older_missing:
        typer.echo(f"{len(res.older_missing)} older days not stored yet ({res.older_missing[0]} .. {res.older_missing[-1]})", err=True)
    if res.late:
        typer.echo(f"error: still missing: {', '.join(res.late)}", err=True)
    if res.late or res.failed:
        raise typer.Exit(1)


@prices_app.command("status")
def prices_status(as_json: bool = typer.Option(False, "--json", help="Machine-readable output.")):
    """What card price history holds: days, rows, printings, archive files, gaps."""
    from . import price_history
    st = price_history.status()
    if as_json:
        typer.echo(json.dumps(st))
        return
    typer.echo(f"days: {st['days_loaded']} loaded, {st['days_missing']} missing, {st['days_failed']} failed "
               f"({st['first_day'] or '-'} .. {st['last_day'] or '-'})")
    if st["days_partial"]:
        typer.echo(f"partial: {st['days_partial']} of those days hold only the sets you owned then — "
                   f"run `mm prices backfill` to add every other card")
    typer.echo(f"rows: {st['rows']['tcgplayer']} tcgplayer, {st['rows']['scryfall']} scryfall; "
               f"{st['printings']} printings")
    typer.echo(f"archive: {st['archive_files']} files, {st['archive_bytes']} bytes")
    typer.echo(f"gaps: {len(st['gaps'])} wanted days not loaded"
               + (f" · {len(st['no_file'])} the site has no file for" if st["no_file"] else ""))


@prices_app.command("trend")
def prices_trend(
    selector: str = typer.Argument(None, help="Selector DSL string (e.g. 'set:fin+related rarity=mythic')."),
    card: str = typer.Option(None, "--card", help="One card by name (all its local printings) instead of a SELECTOR."),
    owned: bool = typer.Option(False, "--owned", help="Weight by copies you own (default: every printing once)."),
    since: str = typer.Option("90d", "--since", help="Window start: <n>d|w|m|y, YYYY-MM-DD, or all."),
    until: str = typer.Option(None, "--until", help="Window end, YYYY-MM-DD (default: newest loaded day)."),
    by: str = typer.Option(None, "--by", help="Break down by rarity|set|finish|treatment."),
    top: int = typer.Option(10, "--top", help="Biggest risers/fallers to list."),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output."),
):
    """How a basket of printings (or one card) moved in price over a window (local history)."""
    from . import price_trends
    if bool(selector) == bool(card):
        typer.echo("error: give exactly one of SELECTOR or --card", err=True)
        raise typer.Exit(2)
    try:
        sel = price_trends.card_selector(card) if card else selector
        res = price_trends.trend(sel, owned=owned, since=since, until=until, by=by, top=top)
    except sel_mod.SelectorInputError as e:
        typer.echo(e.message, err=True)
        raise typer.Exit(e.exit_code)
    except (ValueError, LookupError) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    if card:
        res.title = card
    if as_json:
        typer.echo(json.dumps(price_trends.as_dict(res)))
        return
    typer.echo(price_trends.render_markdown(res))
    for n in res.notes:
        typer.echo(n, err=True)


ingest_app = typer.Typer(no_args_is_help=True,
                         help="Ingest events (the provenance ledger): revert one import.")
app.add_typer(ingest_app, name="ingest")


@ingest_app.command("revert")
def ingest_revert(
    ingest_id: int = typer.Argument(..., help="The ingest event to revert (see History / mm audit provenance)."),
    apply: bool = typer.Option(False, "--apply", help="Write the revert. Default: dry run — print the plan only."),
):
    """Revert one import: append a compensating event that removes exactly the copies it
    added (and restores any it removed), and delete the unbuilt deck it saved. History is kept.
    Refused — nothing written — when any of those copies were removed since or are in a built deck."""
    from . import addcards
    try:
        plan = ingest_mod.revert_event(ingest_id, dry_run=True)
    except LookupError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    names = addcards.printings_for_ids(ln.scryfall_id for ln in plan.lines)
    typer.echo(f"Ingest {plan.ingest_id} · {plan.method} · {plan.label or '(no label)'} · {plan.at[:19]}")
    for ln in plan.lines:
        p = names.get(ln.scryfall_id, {})
        what = f"{p.get('name', ln.scryfall_id)} ({str(p.get('set_code', '')).upper()} {p.get('collector_number', '')})"
        act = f"remove {ln.remove}" if ln.remove else f"restore {ln.restore}"
        note = ""
        if ln.blocker == "removed":
            note = f"  ✗ only {ln.held} still from this import"
        elif ln.blocker == "pledged":
            note = f"  ✗ {ln.pledged} in built decks ({', '.join(ln.pledged_to)}), {ln.owned - ln.pledged} free"
        typer.echo(f"  {act:>10} × {what} {ln.finish}{note}")
    for d in plan.decks:
        typer.echo(f"  delete deck {d.name} ({d.slug})" + ("  ✗ built" if d.built or d.pledged else ""))
    typer.echo(f"Total: −{plan.copies_removed} copies, +{plan.copies_restored} restored, {len(plan.decks)} deck(s)")
    if not plan.ok:
        typer.echo(f"refused: {plan.refusal}", err=True)
        raise typer.Exit(1)
    if not apply:
        typer.echo("dry run — pass --apply to write it")
        return
    try:
        done = ingest_mod.revert_event(ingest_id, dry_run=False)
    except ingest_mod.RevertRefused as e:
        typer.echo(f"refused: {e.plan.refusal}", err=True)
        raise typer.Exit(1)
    typer.echo(f"reverted: ingest event {done.revert_ingest_id} undoes {ingest_id}")


@scrapers_app.command("health")
def scrapers_health(down_only: bool = typer.Option(False, "--down", help="Only scrapers flagged down.")) -> None:
    """Every scraper, per site: ok / DOWN since … / unverified / unknown. The
    daily canary (scripts/check_scrapers.py --live --record) keeps it current."""
    from . import scraper_health
    rows = scraper_health.health()
    for h in rows:
        if down_only and h.status != "down":
            continue
        since = f" since {h.since[:16].replace('T', ' ')}" if h.since and h.status != "ok" else ""
        why = f"  {h.code}: {h.message}" if h.status in ("down", "unverified") and h.code else ""
        typer.echo(f"{h.status.upper() if h.status == 'down' else h.status:10} {h.scraper.key:34} "
                   f"canary={h.scraper.canary:7}{since}{why}")
    n = sum(h.status == "down" for h in rows)
    typer.echo(f"\n{n} down of {len(rows)} · {scraper_health.path()}")
    if n:
        raise typer.Exit(1)


def _echo_rows(rows: list[dict]) -> None:
    if not rows:
        typer.echo("(no rows)")
        return
    cols = list(rows[0])
    typer.echo("\t".join(cols))
    for r in rows:
        typer.echo("\t".join("" if r[c] is None else str(r[c]) for c in cols))


@analytics_app.command("summary")
def analytics_summary(days: int = typer.Option(30, "--days", "-d", min=1, max=400),
                      as_json: bool = typer.Option(False, "--json")):
    """Errors, usage and sessions for the last N days."""
    import json as _json
    from .analytics import dashboard
    s = dashboard.summary(days)
    if as_json:
        typer.echo(_json.dumps(s, indent=2, default=str))
        return
    t = s["totals"]
    typer.echo(f"{s['since']} → {s['until']}: {t['errors']} errors · {t['usage']} usage events · "
               f"{t['sessions']} sessions ({t['sessions_with_errors']} with errors)")
    typer.echo("\nTop errors:")
    for e in s["top_errors"][:15]:
        dims = " ".join(f"{k}={v}" for k, v in e["dims"].items())
        typer.echo(f"  {e['n']:>5}  {e['name']}  {dims}  (last {e['last_seen']})")
    typer.echo("\nViews:")
    for v in s["views"]:
        typer.echo(f"  {v['n']:>5}  {v['view']}  (wide {v['wide']} · narrow {v['narrow']})")
    typer.echo("\nJobs:")
    for j in s["jobs"]:
        typer.echo(f"  {j['job']}: {j['runs']} runs · {j['failures']} failed · mean {j['mean_ms'] or '—'} ms")


@analytics_app.command("query")
def analytics_query(name: str = typer.Argument(None, help="A saved query; omit to list them."),
                    days: int = typer.Option(30, "--days", "-d", min=1),
                    limit: int = typer.Option(50, "--limit", "-n", min=1),
                    as_json: bool = typer.Option(False, "--json")):
    """Run one saved, portable SQL query (src/magic_manager/analytics/queries)."""
    import json as _json
    from .analytics import dashboard
    if not name:
        typer.echo("\n".join(dashboard.query_names()))
        return
    try:
        rows = dashboard.run(name, days=days, limit=limit)
    except LookupError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(2) from e
    typer.echo(_json.dumps(rows, indent=2)) if as_json else _echo_rows(rows)


@analytics_app.command("sql")
def analytics_sql(name: str = typer.Argument(..., help="A saved query name.")):
    """Print a saved query (named params :since, :limit, :request_id) for DuckDB / a notebook."""
    from .analytics import dashboard, store
    try:
        typer.echo(f"-- analytics DB: {store.path()}\n{dashboard.sql(name)}")
    except LookupError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(2) from e


@analytics_app.command("trace")
def analytics_trace(ref: str = typer.Argument(..., help="The request ref shown with an error (≥ 6 hex chars).")):
    """Every recorded event linked to one request."""
    from .analytics import dashboard
    try:
        events = dashboard.trace(ref)
    except ValueError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(2) from e
    for e in events:
        props = " ".join(f"{k}={v}" for k, v in e["props"].items())
        typer.echo(f"{e['ts']}  {e['name']}  {props}  request={e['request_id']} session={e['session_id']}")
    if not events:
        typer.echo("No events for that ref (errors are kept 30 days; nothing is recorded if you opted out).")


@analytics_app.command("prune")
def analytics_prune():
    """Apply retention now (the server also prunes at start and daily)."""
    from .analytics import store
    r = store.prune()
    typer.echo(f"pruned {r['errors']} error events, {r['usage']} usage events, {r['aggregates']} daily counts")


@analytics_app.command("consent")
def analytics_consent(errors: bool = typer.Option(None, "--errors/--no-errors", help="Error telemetry."),
                      usage: bool = typer.Option(None, "--usage/--no-usage", help="Usage analytics.")):
    """Show or change what this install records."""
    from .analytics import consent
    c = consent.update(errors=errors, usage=usage) if errors is not None or usage is not None else consent.get(fresh=True)
    note = " (MM_ANALYTICS=off: nothing is recorded)" if c.disabled else ""
    typer.echo(f"mode={c.mode} errors={'on' if c.errors else 'off'} usage={'on' if c.usage else 'off'}{note}")


@analytics_app.command("forget")
def analytics_forget(yes: bool = typer.Option(False, "--yes", "-y")):
    """Delete every raw event recorded for you (daily counts carry no user key and stay)."""
    from . import analytics
    if not yes and not interactive.confirm("Delete all your recorded analytics events?", flag="--yes"):
        raise typer.Exit(1)
    typer.echo(f"deleted {analytics.forget_user()} events")


@analytics_app.command("catalog")
def analytics_catalog():
    """The event catalog as a markdown table (config/analytics_events.toml)."""
    from .analytics import catalog
    cat = catalog.load()
    typer.echo("| Event | v | Category | Source | Properties | Purpose |\n|---|---|---|---|---|---|")
    for e in cat.events.values():
        props = ", ".join(f"`{p.name}`" for p in e.props.values()) or "—"
        typer.echo(f"| `{e.name}` | {e.version} | {e.category} | {e.source} | {props} | {e.purpose} |")


def _slug(s: str) -> str:
    raw = "".join(c if c.isalnum() else "-" for c in s.lower())
    # Collapse runs of hyphens so "Final Fantasy: Through the Ages" → "final-fantasy-through-the-ages"
    # rather than "final-fantasy--through-the-ages".
    while "--" in raw:
        raw = raw.replace("--", "-")
    return raw.strip("-")


# ---------- set ----------

@set_app.command("list-related")
def set_list_related(name_or_code: str = typer.Argument(...)):
    """Show parent + sibling/child sets for the user's confirmation step."""
    try:
        r = sets_mod.resolve(name_or_code)
    except LookupError as e:
        typer.echo(f"error: {e}", err=True); raise typer.Exit(2)
    typer.echo(f"Parent: {r.code} ({r.name})")
    typer.echo("Related sets:")
    for s in r.related:
        marker = "  *" if s["code"] == r.code else "   "
        typer.echo(f"{marker} {s['code']:6}  {s.get('set_type','?'):14}  "
                   f"{s.get('card_count','?'):>5} cards  {s['name']}")


@set_app.command("sync")
def set_sync(
    name_or_code: str = typer.Argument(...),
    include_related: bool = typer.Option(False, "--include-related",
                                         help="Sync parent + every sibling/child set."),
    with_tokens: bool = typer.Option(False, "--with-tokens",
                                     help="Also sync the family's token child set(s) "
                                          "(set_type='token', e.g. ttmc alongside tmt). "
                                          "Off by default; --include-related already covers them."),
    only: list[str] = typer.Option(None, "--only", help="Restrict to these set codes (comma-separated)."),
):
    """Resolve and sync set(s) into the local cards table."""
    try:
        r = sets_mod.resolve(name_or_code)
    except LookupError as e:
        typer.echo(f"error: {e}", err=True); raise typer.Exit(2)

    codes = r.all_codes if include_related else [r.code]
    if with_tokens:
        # Fold in the family's token child sets via the canonical filtered_codes
        # helper rather than re-encoding the set_type=='token' signal by hand.
        # The set difference isolates exactly the token-typed codes (token is
        # never in the default bundle, and the anchor cancels out), so this
        # preserves set_sync's base semantics (all_codes vs [code]) — unlike a
        # bare filtered_codes() call, which would swap in the default bundle.
        token_codes = (set(r.filtered_codes(include_kinds=("token",)))
                       - set(r.filtered_codes()))
        codes = list(dict.fromkeys(codes + sorted(token_codes)))
    if only:
        wanted = {c.strip().lower() for raw in only for c in raw.split(",")}
        codes = [c for c in codes if c in wanted]
        if not codes:
            typer.echo("error: --only filtered out all sets", err=True); raise typer.Exit(2)

    typer.echo(f"Syncing {len(codes)} set(s): {' '.join(codes)}")
    try:
        n = sets_mod.sync(codes)
    except sets_mod.SyncBatchError as e:
        _report_sync_batch_error(e); raise typer.Exit(1)
    typer.echo(f"  → {n} cards upserted")


def _report_sync_batch_error(e: "sets_mod.SyncBatchError") -> None:
    """Print an actionable partial-progress message for a mid-run sync failure.

    ``sets.sync`` commits per batch, so the batches before the failing one are
    already saved. Surface how far it got + that a re-run (cheap, 24h cache) only
    redoes the tail. Shared by ``set sync`` and ``set sync-all``.
    """
    typer.echo(
        f"✗ sync stopped at batch {e.batch_index}/{e.batch_count} after "
        f"{e.cards_done} card(s) — sets already synced are saved.", err=True)
    typer.echo(f"  Failed batch: {' '.join(e.failed_codes)}", err=True)
    typer.echo(f"  Cause: {e.__cause__}", err=True)
    typer.echo("  Safe to re-run — cached batches are instant.", err=True)


@set_app.command("sync-all")
def set_sync_all(
    dry_run: bool = typer.Option(False, "--dry-run",
                                 help="List the set codes that would be synced, without syncing."),
):
    """Re-sync EVERY distinct set code already present in the local cards table.

    The apply-everywhere companion to per-family ``set sync``: enumerates every
    ``set_code`` in ``cards`` and re-pulls it from Scryfall, RE-PROJECTING every
    matched card (``db.upsert_card`` does ``ON CONFLICT DO UPDATE`` on all
    columns). That repopulates fields added by later migrations — the V16
    ``legalities`` / ``keywords`` / ``game_changer`` columns used by
    ``deck legality`` / ``deck bracket`` — and refreshes prices, across the whole
    collection in one run.

    ``cards`` is a re-derivable table, so this is safe to run anytime (e.g. after
    a schema addition that widens the card projection). Distinct from
    ``set refresh-family``, which re-resolves family TOPOLOGY (``set_targets``),
    not card data.
    """
    with db.connect() as conn:
        codes = [r["set_code"] for r in conn.execute(
            "SELECT DISTINCT set_code FROM cards ORDER BY set_code"
        ).fetchall()]

    if not codes:
        typer.echo("No sets in the local cards table — nothing to sync.")
        return

    if dry_run:
        typer.echo(f"Would sync {len(codes)} set code(s): {' '.join(codes)}")
        return

    typer.echo(f"Syncing {len(codes)} set code(s) from the cards table…")

    def _progress(bi: int, bcount: int, cards_done: int) -> None:
        typer.echo(f"  batch {bi}/{bcount} done — {cards_done} cards so far")

    try:
        n = sets_mod.sync(codes, progress=_progress)
    except sets_mod.SyncBatchError as e:
        _report_sync_batch_error(e); raise typer.Exit(1)
    typer.echo(f"  → {n} cards upserted")


@app.command("serve")
def serve_cmd(
    host: str = typer.Option("127.0.0.1", help="Bind address (local-only by default)."),
    port: int = typer.Option(8765, help="Port."),
    reload: bool = typer.Option(False, help="Auto-reload on Python source changes (dev)."),
):
    """Run the web app: JSON API + job runner (SSE) + the built frontend (web/dist).

    Frontend dev uses Vite's server (`npm run dev` in web/), which proxies /api here."""
    import uvicorn
    from .web.app import DIST_DIR

    if not DIST_DIR.is_dir():
        typer.echo(f"note: {DIST_DIR} not built — API only. Run `npm --prefix web run build` "
                   "for the UI, or `npm --prefix web run dev` for live development.", err=True)
    # The app never waits on a person at the server's terminal — nor do the
    # scripts its jobs spawn (they inherit this; see `interactive`).
    os.environ["MM_NONINTERACTIVE"] = "1"
    from . import auth
    if auth.hosted():
        try:
            origin = auth.check_hosted()
        except auth.HostedConfigError as e:
            typer.echo(f"error: {e}", err=True)
            raise typer.Exit(2)
        typer.echo(f"hosted mode: sign-in on {origin} via {', '.join(auth.configured_providers())}", err=True)
    # proxy_headers=False: uvicorn would otherwise trust X-Forwarded-For from
    # 127.0.0.1; the app decides that itself (MM_TRUSTED_PROXY, web/security.py).
    uvicorn.run("magic_manager.web.app:create_app", factory=True,
                host=host, port=port, reload=reload, proxy_headers=False)


@set_app.command("backfill-dates")
def set_backfill_dates():
    """Fill missing per-printing release dates from Scryfall set dates (one cached call).

    Needed once after the V27 upgrade so "chronologically-first standard printing"
    works offline before every set is re-synced. Never overwrites a real date."""
    n = sets_mod.backfill_released_at()
    typer.echo(f"filled released_at on {n} card rows")


@set_app.command("backfill-illustrations")
def set_backfill_illustrations(
    refresh: bool = typer.Option(False, "--refresh", help="Re-check Scryfall's bulk listing first."),
):
    """Fill missing cards.illustration_id from Scryfall's default_cards bulk file.

    Needed once after the V30 upgrade so art tags can be matched to printings
    offline. Streams the cached bulk file; only fills NULLs."""
    from . import scryfall_art
    from .scryfall import ScryfallError
    try:
        n = scryfall_art.backfill_illustration_ids(
            refresh=refresh, progress=lambda m: typer.echo(m, err=True))
    except ScryfallError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    typer.echo(f"filled illustration_id on {n} card rows")


@set_app.command("backfill-tcgplayer-ids")
def set_backfill_tcgplayer_ids(
    refresh: bool = typer.Option(False, "--refresh", help="Re-check Scryfall's bulk listing first."),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output."),
):
    """Fill missing cards.tcgplayer_id / tcgplayer_etched_id from Scryfall's default_cards bulk file.

    Needed once after the V38 upgrade so the price-history archive can be joined to
    printings. Streams the cached bulk file; only fills NULLs."""
    from . import sets as sets_mod
    from .scryfall import ScryfallError
    try:
        n = sets_mod.backfill_tcgplayer_ids(
            refresh=refresh, progress=lambda m: typer.echo(m, err=True))
    except ScryfallError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    if as_json:
        typer.echo(json.dumps({"filled": n}))
    else:
        typer.echo(f"filled tcgplayer ids on {n} card rows")


@set_app.command("backfill-layouts")
def set_backfill_layouts(
    refresh: bool = typer.Option(False, "--refresh", help="Re-check Scryfall's bulk listing first."),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output."),
):
    """Fill missing cards.layout / back_image_uri from Scryfall's default_cards bulk file.

    Needed once after the V39 upgrade so the card inspector can turn over a
    double-faced card. Streams the cached bulk file; only fills NULLs."""
    from . import sets as sets_mod
    from .scryfall import ScryfallError
    try:
        n = sets_mod.backfill_layouts(
            refresh=refresh, progress=lambda m: typer.echo(m, err=True))
    except ScryfallError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    if as_json:
        typer.echo(json.dumps({"filled": n}))
    else:
        typer.echo(f"filled layout on {n} card rows")


@set_app.command("is-synced")
def set_is_synced(
    name_or_code: str = typer.Argument(...),
):
    """Report how many cards are synced per family set-code. Exits non-zero if
    the family has zero cards locally.

    Answers "do I need to `mm set sync` before importing a precon / running a
    query?" without a hand-written ``SELECT COUNT(*)``. Resolves the +related
    family and prints one line per code with its local card count.
    """
    try:
        r = sets_mod.resolve(name_or_code)
    except LookupError as e:
        typer.echo(f"error: {e}", err=True); raise typer.Exit(2)

    codes = r.all_codes
    placeholders = ",".join("?" for _ in codes)
    with db.connect() as conn:
        rows = conn.execute(
            f"SELECT set_code, COUNT(*) AS n, MAX(prices_updated_at) AS newest FROM cards "
            f"WHERE set_code IN ({placeholders}) GROUP BY set_code",
            [c.lower() for c in codes],
        ).fetchall()
    counts = {row["set_code"]: row["n"] for row in rows}
    newest = {row["set_code"]: row["newest"] for row in rows}
    stale = set(sets_mod.stale_set_codes(codes))
    total = sum(counts.values())

    # Family-topology drift: if a set_targets row exists and its cached
    # related_codes differs from the live resolve, the tracked family is stale
    # (Scryfall added/removed a sibling). Surface it — the fix is
    # `mm set refresh-family <anchor>`.
    import json as _json
    with db.connect() as conn:
        tgt = conn.execute(
            "SELECT related_codes FROM set_targets WHERE anchor_code = ?",
            (r.code.lower(),),
        ).fetchone()
    if tgt is not None:
        stored = set(_json.loads(tgt["related_codes"]))
        live = {c.lower() for c in codes}
        if stored != live:
            newly = sorted(live - stored)
            gone = sorted(stored - live)
            bits = []
            if newly:
                bits.append(f"+{', '.join(newly)}")
            if gone:
                bits.append(f"-{', '.join(gone)}")
            typer.echo(
                f"  ⚠ tracked family is stale ({'; '.join(bits)}); "
                f"run `mm set refresh-family {r.code}`.",
                err=True,
            )

    typer.echo(f"{r.name} (anchor {r.code}) — {total} cards across {len(codes)} code(s):")
    for c in codes:
        cl = c.lower()
        n = counts.get(cl, 0)
        if not n:
            typer.echo(f"  {c:8} {0:>5}  (not synced)")
            continue
        priced = (newest.get(cl) or "?")[:10]
        mark = "  (stale)" if cl in stale else ""
        typer.echo(f"  {c:8} {n:>5}  priced {priced}{mark}")
    if total == 0:
        raise typer.Exit(1)


@set_app.command("refresh-family")
def set_refresh_family_cmd(
    name_or_code: str = typer.Argument(...),
    json_out: bool = typer.Option(False, "--json", help="Emit result as JSON."),
):
    """Re-resolve a family's topology from Scryfall and refresh its set_targets row.

    ``set_targets.related_codes`` is a CACHED snapshot of the family taken when
    ``mm set master-list`` last ran; it goes stale when Scryfall adds a sibling
    set (a new masterpiece sheet, promo code, …). This re-runs ``sets.resolve``
    (live topology) and re-registers the target, preserving the stored
    ``include_variants`` / ``rarity_filter``. Reports what changed.
    """
    import json as _json
    try:
        r = sets_mod.resolve(name_or_code)
    except LookupError as e:
        typer.echo(f"error: {e}", err=True); raise typer.Exit(2)

    fresh_codes = sorted({c.lower() for c in r.all_codes})
    with db.connect() as conn:
        existing = conn.execute(
            "SELECT related_codes, include_variants, rarity_filter FROM set_targets "
            "WHERE anchor_code = ?", (r.code.lower(),),
        ).fetchone()

    if existing is None:
        typer.echo(f"error: no set_targets row for anchor {r.code!r}; run "
                   f"`mm set master-list {r.code}` first to register it.", err=True)
        raise typer.Exit(2)

    stored_codes = sorted(_json.loads(existing["related_codes"]))
    added = [c for c in fresh_codes if c not in stored_codes]
    removed = [c for c in stored_codes if c not in fresh_codes]
    rarity_filter = _json.loads(existing["rarity_filter"]) if existing["rarity_filter"] else None

    result = sets_mod.register_set_target(
        r.code, fresh_codes,
        include_variants=bool(existing["include_variants"]),
        rarity_filter=rarity_filter,
    )

    if json_out:
        json.dump({
            "anchor": r.code, "action": result["action"],
            "stored_codes": stored_codes, "fresh_codes": fresh_codes,
            "added": added, "removed": removed,
        }, sys.stdout, indent=2)
        sys.stdout.write("\n")
        return

    if not added and not removed:
        typer.echo(f"{r.name} (anchor {r.code}): family topology unchanged "
                   f"({len(fresh_codes)} code(s)).")
    else:
        typer.echo(f"{r.name} (anchor {r.code}): refreshed family topology.")
        if added:
            typer.echo(f"  + added:   {', '.join(added)}")
        if removed:
            typer.echo(f"  - removed: {', '.join(removed)}")


def _slice_suffix(*, only_codes: list[str], rarities: list[str]) -> str:
    """Build the filename slice suffix from optional set-code and rarity slices.

    No slice → ``""`` (empty — the unsliced default; filename has no slice token).
    Codes only → ``codes-joined-by-plus``.
    Rarities only → ``rarities-joined-by-plus``.
    Both → ``codes-rarities``.
    """
    parts: list[str] = []
    if only_codes:
        parts.append("+".join(only_codes))
    if rarities:
        parts.append("+".join(rarities))
    return "-".join(parts)


def _intake_path(slug: str, slice_suffix: str = "", ext: str = "xlsx", mode: str = "add") -> Path:
    # Filename shape: ``<slug>[-<slice>]-<mode>-checklist.<ext>``.
    # ``mode`` is ``add`` (default; blank-qty checklist for additive ingest)
    # or ``modify`` (prefilled-qty checklist for replace ingest). The mode
    # token in the filename is critical because cmux/Finder show filenames
    # without exposing _meta — surface intent on disk. Slice suffix encodes
    # the optional ``--only`` and ``--rarity`` filters; pre-V1.6 used an
    # explicit ``master`` token instead of an empty slice.
    middle = f"-{slice_suffix}" if slice_suffix else ""
    return CHECKLISTS_DIR / f"{slug}{middle}-{mode}-checklist.{ext}"


def _processed_path(slug: str, slice_suffix: str = "",
                    when: datetime | None = None, ext: str = "xlsx") -> Path:
    when = when or datetime.now()
    middle = f"-{slice_suffix}" if slice_suffix else ""
    return PROCESSED_DIR / f"{slug}{middle}-checklist-{when:%Y-%m-%d-%H%M%S}.{ext}"


def _file_sha256(path: Path) -> str:
    # Thin alias over the shared helper (one fingerprint impl feeds the ingest
    # dedup gate from both cli and scripts/collection_sync).
    return util.sha256_file(path)


def _split_csv(values: list[str] | None) -> list[str]:
    """Flatten a list of strings (each potentially comma-separated) into a
    deduplicated, lowercased list. Lets ``--include token,memorabilia`` and
    ``--include token --include memorabilia`` mean the same thing."""
    out: list[str] = []
    seen: set[str] = set()
    for raw in values or []:
        for part in raw.split(","):
            v = part.strip().lower()
            if v and v not in seen:
                seen.add(v)
                out.append(v)
    return out


def _resolve_codes(name_or_code: str, *, include_kinds: list[str], only: list[str]
                   ) -> tuple[sets_mod.ResolvedSet, list[str]]:
    r = sets_mod.resolve(name_or_code)
    only_codes = _split_csv(only)
    kinds = _split_csv(include_kinds)
    if only_codes:
        # Honor explicit --only codes verbatim, even if they aren't in the
        # parent's Scryfall related-set graph. UB families like SPM ship with
        # a separate masterpiece root (mar/Marvel Universe) whose
        # parent_set_code is null — the user knows it belongs in the family
        # checklist even though Scryfall doesn't link it.
        codes = list(only_codes)
    else:
        codes = r.filtered_codes(include_kinds=kinds)
    if not codes:
        raise typer.BadParameter("set selection produced 0 codes")
    return r, codes


def _stale_row_labels(rows: list[dict]) -> dict[str, dict]:
    """``{scryfall_id: {set, cn, name}}`` for the rows of a ``StaleCounts``."""
    ids = sorted({r["scryfall_id"] for r in rows})
    if not ids:
        return {}
    with db.connect() as conn:
        return {c["scryfall_id"]: {"set": c["set_code"], "cn": c["collector_number"], "name": c["name"]}
                for c in conn.execute(
                    "SELECT scryfall_id, set_code, collector_number, name FROM cards "
                    f"WHERE scryfall_id IN ({','.join('?' for _ in ids)})", ids)}


def _stale_regenerate_cmd(src: Path, anchor: str, meta: dict) -> str:
    """The `mm set master-list` command that rebuilds ``src`` in place, from the
    file's own ``_meta`` (set codes + rarity slice → ``--only``/``--rarity``, so the
    same partition) and its path/format (``--out`` + ``--format``). ``--force``
    states the cost: this file's edits are discarded."""
    parts = ["uv", "run", "mm", "set", "master-list", anchor]
    if meta.get("set_codes"):
        parts += ["--only", meta["set_codes"]]
    if meta.get("rarity_filter"):
        parts += ["--rarity", meta["rarity_filter"]]
    parts += ["--mode", "modify"]
    if src.suffix.lower() == ".md":
        parts += ["--format", "md"]
    parts += ["--out", str(src), "--force"]
    return shlex.join(parts)


@set_app.command("master-list")
def set_master_list(
    name_or_code: str = typer.Argument(...),
    only: list[str] = typer.Option(
        None, "--only",
        help="Hard subset of codes (comma-separated). Bypasses the default set-type filter.",
    ),
    include: list[str] = typer.Option(
        None, "--include",
        help="Opt extra set_types into the family beyond the default "
             "(expansion/commander/masterpiece/promo/eternal). E.g. --include token,memorabilia.",
    ),
    rarity: list[str] = typer.Option(
        None, "--rarity",
        help="Slice by rarity (repeatable, comma-OK). Values: "
             "mythic|rare|uncommon|common|bonus|special. Output filename gets a "
             "rarity suffix and ingest of this file only touches rows of the "
             "given rarity.",
    ),
    out: Path = typer.Option(
        None, "--out",
        help="Override output path. When set, collision detection is skipped.",
    ),
    force: bool = typer.Option(
        False, "--force",
        help="Overwrite an existing inventory checklist without prompting.",
    ),
    fmt: str = typer.Option(
        "xlsx", "--format",
        help="Output format: 'xlsx' (default; clickable Scryfall hyperlinks) "
             "or 'md' (markdown checklist editable in any text editor).",
    ),
    include_variants: bool | None = typer.Option(
        None, "--include-variants/--no-include-variants",
        help="Include prerelease, store-stamped, japanshowcase, serialized, "
             "and white/yellow-bordered variants. Off by default (Settings → What counts) — these are "
             "filtered out of the inventory checklist AND the seeded set:<anchor> list "
             "so set-missing math doesn't count them.",
    ),
    mode: str = typer.Option(
        "add", "--mode",
        help="'add' (default): blank checklist for additive ingest — qty>0 "
             "cells sum into existing inventory; safe (cannot zero rows). Use "
             "for new acquisitions (booster packs, precons, trade-ins). "
             "'modify': prefilled checklist for replace ingest — in-partition "
             "cells overwrite DB qty AND missing in-partition rows zero out. "
             "Use to correct existing records (sold cards, miscounts, audits).",
    ),
):
    """Build the inventory checklist for a release family or a slice of it.

    The default family is the anchor set + every related set whose set_type
    is in {expansion, commander, masterpiece, promo, eternal}. Tokens,
    memorabilia (art series, scene boxes), and other set_types are excluded
    by default; opt them in with ``--include token,memorabilia``.

    The checklist lands at ``input/<slug>-<slice>.<ext>`` where ``<slice>``
    encodes the optional ``--only`` and ``--rarity`` filters (or ``master``
    if neither is given) and ``<ext>`` is ``xlsx`` (default) or ``md``.
    There can be at most one active inventory checklist per slice + format
    at a time; if one exists, the command refuses with exit
    ``EXIT_UNPROCESSED_INTAKE`` (3). Either ingest that file first via
    ``mm set ingest`` or pass ``--force``.
    """
    fmt = fmt.lower()
    if fmt not in ("xlsx", "md"):
        typer.echo(f"error: --format must be 'xlsx' or 'md', got {fmt!r}", err=True)
        raise typer.Exit(2)
    mode = mode.lower()
    if mode not in ("add", "modify"):
        typer.echo(f"error: --mode must be 'add' or 'modify', got {mode!r}", err=True)
        raise typer.Exit(2)
    try:
        r, codes = _resolve_codes(name_or_code, include_kinds=list(include or []), only=list(only or []))
    except (LookupError, typer.BadParameter) as e:
        typer.echo(f"error: {e}", err=True); raise typer.Exit(2)

    only_codes = _split_csv(only)
    rarities = _split_csv(rarity)
    bad = [rr for rr in rarities if rr not in VALID_RARITIES]
    if bad:
        typer.echo(f"error: invalid --rarity value(s): {bad}; expected one of {VALID_RARITIES}", err=True)
        raise typer.Exit(2)

    slug = _slug(r.name)
    slice_suffix = _slice_suffix(only_codes=only_codes, rarities=rarities)
    out_path = out or _intake_path(slug, slice_suffix, ext=fmt, mode=mode)

    # Collision detection: only when the user is using the default path.
    if out is None and out_path.exists() and not force:
        typer.echo(f"refusing to overwrite existing inventory checklist: {out_path}", err=True)
        # Snapshot the current inventory rows that fall in this set's family.
        inv_rows = [r for r in inv_mod.inventory_show() if r.set_code in codes]
        if inv_rows:
            total_qty = sum(r.quantity for r in inv_rows)
            total_value = sum((r.line_value or 0.0) for r in inv_rows)
            typer.echo(
                f"  {len(inv_rows)} (card,finish) row(s) currently owned in this family, "
                f"qty {total_qty}, value ${total_value:.2f}",
                err=True,
            )
            top = sorted(inv_rows, key=lambda x: (x.line_value or 0.0), reverse=True)[:5]
            if top:
                typer.echo("  top by value:", err=True)
                for row in top:
                    price = f"${row.unit_price:.2f}" if row.unit_price is not None else "—"
                    typer.echo(
                        f"    {row.quantity}x {row.display_name} ({row.set_code.upper()}) "
                        f"{row.collector_number} [{row.finish}] @ {price}",
                        err=True,
                    )
        else:
            typer.echo(f"  no inventory rows yet in family {codes}", err=True)
        typer.echo("", err=True)
        typer.echo("To proceed, either:", err=True)
        typer.echo(f"  - Finish editing the existing XLSX, then: mm set ingest {name_or_code!r}", err=True)
        typer.echo(f"  - Discard partial edits and regenerate: mm set master-list {name_or_code!r} --force", err=True)
        raise typer.Exit(EXIT_UNPROCESSED_INTAKE)

    typer.echo(f"Syncing {len(codes)} set(s): {' '.join(codes)}")
    n_synced = sets_mod.sync(codes)
    typer.echo(f"  → {n_synced} cards upserted")

    target_result = sets_mod.register_set_target(
        r.code, codes, include_variants=include_variants, rarity_filter=rarities or None,
    )
    typer.echo(f"Registered set_target {r.code!r} ({target_result['action']}, "
               f"{len(target_result['related_codes'])} related code(s))")

    if force and out_path.exists():
        typer.echo(f"  ! --force: overwriting {out_path}", err=True)

    writer = (
        sets_mod.write_master_list_md if fmt == "md"
        else sets_mod.write_master_list_xlsx
    )
    n_rows, prefilled = writer(
        codes, out_path,
        # Tokens and memorabilia are governed by the family filter, not by a
        # second flag. If the user --included them they're in `codes` already.
        include_tokens=True,
        # mode='modify' prefills qty cells from current inventory (intended
        # for replace-style ingest). mode='add' leaves them blank (intended
        # for additive ingest of new acquisitions).
        prepopulate_from_inventory=(mode == "modify"),
        rarity_filter=rarities or None,
        anchor_code=r.code,
        slug=slug,
        include_variants=include_variants,
        mode=mode,
    )
    typer.echo(f"Wrote {n_rows} rows to {out_path} (mode={mode})")
    if prefilled:
        typer.echo(f"  → {prefilled} qty cell(s) pre-filled from inventory")
    typer.echo()
    typer.echo("Next steps:")
    if mode == "add":
        verb = "fill in qty_normal / qty_foil for the cards you're ADDING (cells start blank)"
    else:
        verb = "edit qty_normal / qty_foil to MODIFY existing inventory (prefilled values shown)"
    if fmt == "md":
        typer.echo(f"  1. Open {out_path} in any text editor and edit `[N:k F:k]` quantities ({verb}).")
    else:
        typer.echo(f"  1. Open {out_path} in Excel/Numbers — {verb}.")
    typer.echo(f"  2. When done: mm set ingest {name_or_code!r}  (auto-detects mode={mode} from _meta)")


@set_app.command("jumpstart-list")
def set_jumpstart_list(
    set_code: str = typer.Argument(
        ...,
        help="Jumpstart set code: tle, j25, j22, jmp, etc. The set itself "
             "must publish Jumpstart variants in MTGJSON (run "
             "`mm mtgjson decks --set <CODE>` to confirm).",
    ),
    out: Path = typer.Option(
        None, "--out",
        help="Override output path. When set, collision detection is skipped.",
    ),
    force: bool = typer.Option(
        False, "--force",
        help="Overwrite an existing Jumpstart checklist without prompting.",
    ),
    fmt: str = typer.Option(
        "xlsx", "--format",
        help="Output format: 'xlsx' (default) or 'md' (markdown).",
    ),
):
    """Build a pack-level checklist of every Jumpstart variant for a set.

    One row per sealed-pack variant (e.g. ~66 rows for TLE). Fill a single
    ``acquired_qty`` per pack — how many copies you opened. Ingest SPLITS it
    deterministically: a net-new pack keeps its first copy *constructed* (a
    ``pack:*`` recipe + one auto-composed physical copy) and records the rest
    *deconstructed* (tracked rows, cards loose); if you already own a built
    copy, every copy is deconstructed. You never pre-declare states, so you
    don't have to know your existing collection at fill time.

    Complements ``mm set master-list``: that one is per-card across the whole
    family, this one is per-pack inside one Jumpstart set. Use this when
    you've opened sealed product and want to ingest whole packs at once.
    """
    fmt = fmt.lower()
    if fmt not in ("xlsx", "md"):
        typer.echo(f"error: --format must be 'xlsx' or 'md', got {fmt!r}", err=True)
        raise typer.Exit(2)

    code = set_code.lower()
    # The slug embeds 'jumpstart' so the filename is self-describing on disk
    # (Finder/cmux don't show _meta) and never collides with a master-list
    # checklist for the same code.
    slug = f"{code}-jumpstart"
    out_path = out or (CHECKLISTS_DIR / f"{slug}-checklist.{fmt}")

    if out is None and out_path.exists() and not force:
        typer.echo(f"refusing to overwrite existing Jumpstart checklist: {out_path}", err=True)
        typer.echo("", err=True)
        typer.echo("To proceed, either:", err=True)
        typer.echo(f"  - Finish editing the existing file, then: mm set ingest --path {out_path}", err=True)
        typer.echo(f"  - Discard partial edits and regenerate: mm set jumpstart-list {set_code} --force", err=True)
        raise typer.Exit(EXIT_UNPROCESSED_INTAKE)

    # Sync the set's cards so usd_total roll-ups have prices to pull from
    # AND the eventual ingest can resolve every scryfall_id locally. Jumpstart
    # variants for a set like TLE include prints from BOTH the set itself AND
    # its parent expansion (TLA), so sync the family.
    try:
        r, codes = _resolve_codes(set_code, include_kinds=[], only=[])
    except (LookupError, typer.BadParameter) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    typer.echo(f"Syncing {len(codes)} set(s) (Jumpstart contents may span the family): {' '.join(codes)}")
    n_synced = sets_mod.sync(codes)
    typer.echo(f"  → {n_synced} cards upserted")

    if force and out_path.exists():
        typer.echo(f"  ! --force: overwriting {out_path}", err=True)

    writer = (
        sets_mod.write_jumpstart_list_md if fmt == "md"
        else sets_mod.write_jumpstart_list_xlsx
    )
    try:
        n_rows = writer(code, out_path, slug=slug)
    except ValueError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    typer.echo(f"Wrote {n_rows} Jumpstart variant rows to {out_path}")
    typer.echo()
    typer.echo("Next steps:")
    if fmt == "md":
        typer.echo(f"  1. Open {out_path} in any text editor and edit the `[A:n]` brackets (A=copies acquired; ingest splits built vs deconstructed).")
    else:
        typer.echo(f"  1. Open {out_path} in Excel/Numbers — fill acquired_qty per pack (copies opened; ingest splits built vs deconstructed).")
    typer.echo(f"  2. When done: mm set ingest --path {out_path}")


def _jumpstart_pack_rows(
    code: str, matched: dict, *, include_front: bool = True
) -> tuple[list, int]:
    """One Jumpstart pack as export-ready rows (+ its front card) — the
    :func:`magic_manager.jumpstart.pack_rows` engine seam."""
    from . import jumpstart as jumpstart_mod
    return jumpstart_mod.pack_rows(code, matched, include_front=include_front)


@set_app.command("jumpstart-pack")
def set_jumpstart_pack(
    set_code: str = typer.Argument(..., help="Jumpstart set code, e.g. msh"),
    theme: str = typer.Argument(..., help="Pack theme or MTGJSON fileName, e.g. Scarlet or Scarlet_MSH"),
    fmt: str = typer.Option("manapool", "--format", help="manapool|moxfield|tcgplayer|plain"),
    missing: bool = typer.Option(False, "--missing", help="Only cards not in inventory"),
    out: Path = typer.Option(None, "--out", help="Write to file instead of stdout"),
):
    """Emit a paste-ready export block for one Jumpstart pack — every
    gameplay single plus the pack's front/title card (from the quarantined
    ``front_cards`` table, e.g. FMSC for MSH), which never appears anywhere
    else in the app.
    """
    code = set_code.lower()

    # Sync the family so gameplay scryfall_ids resolve locally, mirroring
    # `jumpstart-list`'s sync sequence. Front-card sync is separate (and
    # NEVER touches the `cards` table) — best-effort.
    try:
        r, codes = _resolve_codes(set_code, include_kinds=[], only=[])
    except (LookupError, typer.BadParameter) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    sets_mod.sync(codes)
    front_cards_mod.sync_front_cards(code)

    variants = mtgjson_mod.jumpstart_variants(code)
    if not variants:
        typer.echo(f"error: no Jumpstart variants found for set {set_code!r}", err=True)
        raise typer.Exit(2)

    normalized_theme = front_cards_mod.normalize_theme(theme)
    exact_file = [v for v in variants if v.get("fileName") == theme]
    matches = exact_file or [v for v in variants if (v.get("name") or "").lower() == theme.lower()]
    if not matches:
        matches = [v for v in variants
                   if front_cards_mod.normalize_theme(v.get("name") or "") == normalized_theme]

    if not matches:
        available = ", ".join(sorted(v.get("name") or v.get("fileName") or "" for v in variants))
        typer.echo(f"error: no Jumpstart variant matches theme {theme!r} in {set_code!r}", err=True)
        typer.echo(f"available themes: {available}", err=True)
        raise typer.Exit(2)
    if len(matches) > 1:
        ambiguous = ", ".join(sorted(v.get("name") or v.get("fileName") or "" for v in matches))
        typer.echo(f"error: theme {theme!r} matches multiple variants: {ambiguous}", err=True)
        raise typer.Exit(2)

    matched = matches[0]
    rows, n_skipped = _jumpstart_pack_rows(code, matched)
    if n_skipped:
        typer.echo(f"warning: {n_skipped} card(s) not found locally, skipped", err=True)

    if missing:
        with db.connect() as conn:
            owned = {
                (row["scryfall_id"], row["finish"])
                for row in conn.execute("SELECT scryfall_id, finish FROM inventory").fetchall()
            }
        rows = [r for r in rows if (r.scryfall_id, r.finish) not in owned]

    try:
        text = exports.build(fmt, rows)
    except ValueError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)

    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        typer.echo(f"wrote {out}", err=True)
    else:
        typer.echo(text, nl=False)


@set_app.command("precon-list")
def set_precon_list(
    only_type: str = typer.Option(
        None, "--type",
        help="Narrow to one exact product type (e.g. 'Commander Deck', "
             "'Box Set', 'Duel Deck'). Default: the modern-constructed precon "
             "types (Commander, Box Set, Planeswalker, Duel, Starter Kit, …).",
    ),
    all_physical: bool = typer.Option(
        False, "--all-physical",
        help="Widen scope to EVERY physical product MTGJSON lists (~1500 rows, "
             "incl. old Theme Decks / Intro Packs / Welcome Decks). Default is "
             "the modern-constructed subset. Ignored when --type is given.",
    ),
    include_collector: bool = typer.Option(
        False, "--include-collector",
        help="Include the '… Collector's Edition' twins (excluded by default — "
             "they're a premium variant the collection doesn't track).",
    ),
    mode: str = typer.Option(
        "add", "--mode",
        help="'add' (default): a single blank acquired_qty column; enter how "
             "many copies you got and ingest SPLITS them (net-new buildable → 1 "
             "built + rest deconstructed; already-built → all deconstructed; "
             "products with no real decklist → all deconstructed). 'modify': "
             "constructed_qty/deconstructed_qty columns prefilled from your "
             "current deck collection (counts derived from the decks table); "
             "ingest applies the signed delta. Use 'modify' to correct absolute "
             "per-state counts.",
    ),
    sync_all: bool = typer.Option(
        False, "--sync-all",
        help="Sync every set referenced by the catalog from Scryfall before "
             "rollup so ALL usd_total values populate. Slow (pulls ~180 sets) "
             "and grows the local cards table with sets you may not own. "
             "Default: best-effort — totals blank for un-synced sets.",
    ),
    out: Path = typer.Option(
        None, "--out",
        help="Override output path. When set, collision detection is skipped.",
    ),
    force: bool = typer.Option(
        False, "--force",
        help="Overwrite an existing precon catalog without prompting.",
    ),
    fmt: str = typer.Option(
        "xlsx", "--format",
        help="Output format: 'xlsx' (default) or 'md' (markdown).",
    ),
):
    """Build a global catalog of preconstructed products across ALL sets.

    There are only a handful of precons per set, so this is one master list you
    populate once — not a per-set file. One row per product (Commander Deck,
    Box Set, Planeswalker Deck, …), carrying its set, deck name, product type,
    release date, commander(s), card count, and best-effort market value.

    Track precon decks AS UNITS. In ``--mode add`` (default) fill a single
    ``acquired_qty`` per product — how many copies you got — and ingest SPLITS
    them into built / deconstructed for you (net-new buildable → 1 built + rest
    deconstructed; already-built → all deconstructed; products with no real
    decklist → all deconstructed), so you never have to know your prior
    collection at fill time. In ``--mode modify`` two per-state columns
    (``constructed_qty`` / ``deconstructed_qty``) are prefilled from your
    current deck collection (counts derived from the decks table) and ingest
    applies the signed delta — use it to correct absolute counts.

    Scope defaults to the modern-constructed precon types; ``--type`` narrows to
    one, ``--all-physical`` opens it to everything. Collector's Edition variants
    are excluded unless ``--include-collector``. Digital (``MTGO …``), Jumpstart
    (own command), and Secret Lair (own bulk-add flow) products are never
    listed.

    Generation does NOT sync by default (an all-sets catalog can't sync all of
    Magic), so ``usd_total`` is blank for sets not yet in the local cards table;
    ingest of a filled row self-syncs that precon's sets, so values fill in over
    time. Pass ``--sync-all`` to sync every referenced set up front and populate
    all totals in one go (slower).
    """
    fmt = fmt.lower()
    if fmt not in ("xlsx", "md"):
        typer.echo(f"error: --format must be 'xlsx' or 'md', got {fmt!r}", err=True)
        raise typer.Exit(2)
    mode = mode.lower()
    if mode not in ("add", "modify"):
        typer.echo(f"error: --mode must be 'add' or 'modify', got {mode!r}", err=True)
        raise typer.Exit(2)

    # Global catalog — one file, not per-set. The slug embeds 'precons' + the
    # mode so it's self-describing on disk and add/modify files can coexist
    # (mirrors master-list's <slug>-<mode>-checklist convention).
    slug = "precons"
    out_path = out or (CHECKLISTS_DIR / f"{slug}-{mode}-checklist.{fmt}")

    if out is None and out_path.exists() and not force:
        typer.echo(f"refusing to overwrite existing precon catalog: {out_path}", err=True)
        typer.echo("", err=True)
        typer.echo("To proceed, either:", err=True)
        typer.echo(f"  - Finish editing the existing file, then: mm set ingest --path {out_path}", err=True)
        typer.echo(f"  - Discard partial edits and regenerate: mm set precon-list --mode {mode} --force", err=True)
        raise typer.Exit(EXIT_UNPROCESSED_INTAKE)

    if force and out_path.exists():
        typer.echo(f"  ! --force: overwriting {out_path}", err=True)

    typer.echo("Cataloging precons across all sets (reading MTGJSON per-deck files; first run may take a moment)…")
    if mode == "modify":
        typer.echo("  --mode modify: constructed_qty/deconstructed_qty prefilled from your current deck collection.")
    if sync_all:
        typer.echo("  --sync-all: will sync every referenced set from Scryfall first (this is the slow part)…")
    writer = (
        sets_mod.write_precon_list_md if fmt == "md"
        else sets_mod.write_precon_list_xlsx
    )
    try:
        n_rows = writer(out_path, slug=slug, mode=mode, only_type=only_type,
                        all_physical=all_physical,
                        include_collector=include_collector,
                        sync_all=sync_all,
                        progress=lambda m: typer.echo(f"  {m}"))
    except ValueError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    typer.echo(f"Wrote {n_rows} precon product rows to {out_path} (mode={mode})")
    typer.echo()
    typer.echo("Next steps:")
    if mode == "modify":
        if fmt == "md":
            typer.echo(f"  1. Open {out_path} in any text editor and edit the `[C:c D:d]` brackets (absolute per-state counts).")
        else:
            typer.echo(f"  1. Open {out_path} in Excel/Numbers — edit constructed_qty/deconstructed_qty per deck (absolute counts).")
    else:
        if fmt == "md":
            typer.echo(f"  1. Open {out_path} in any text editor and edit the `[A:n]` brackets (A=copies acquired; ingest splits the states).")
        else:
            typer.echo(f"  1. Open {out_path} in Excel/Numbers — fill acquired_qty per deck (copies acquired; ingest splits built/deconstructed).")
    typer.echo(f"  2. When done: mm set ingest --path {out_path}")


def _ingest_deck_checklist(src: Path, *, kind: str, sha: str, force: bool,
                           json_out: bool) -> None:
    """Apply a deck checklist (kind ∈ {'jumpstart', 'precon'}). Branches off
    ``mm set ingest`` when the file's _meta declares one of those kinds.

    A precon is the base concept; Jumpstart is a species of it — so both share
    this one consumer, parameterized by ``kind`` for the log label and the
    human-facing noun. Logs an ingest_events row with label ``<kind>:<setcode>``,
    archives the file under processed/. Mirrors the duplicate-detection +
    archive shape of the inventory ingest path so all checklists look the same
    on disk.
    """
    noun = "Jumpstart" if kind == "jumpstart" else "Precon"
    with db.connect() as conn:
        prior = ingest_mod.find_events_by_sha(conn, sha)
    prior_success = next((p for p in prior if p["status"] == "success"), None)
    if prior_success and not force:
        msg = (
            f"this file's SHA-256 matches a previous successful ingest "
            f"(event id {prior_success['id']}, "
            f"mode {prior_success['mode']}, at {prior_success['at']})."
        )
        if json_out:
            json.dump({
                "status": "duplicate",
                "file": str(src),
                "sha256": sha,
                "prior_log": prior_success,
                "message": msg,
            }, sys.stdout, indent=2)
            sys.stdout.write("\n")
        else:
            typer.echo(f"refusing to re-ingest: {msg}", err=True)
            typer.echo("  pass --force to proceed.", err=True)
        raise typer.Exit(EXIT_DUPLICATE_INGEST)

    error: str | None = None
    summary: dict | None = None
    try:
        summary = sets_mod.ingest_deck_checklist_from_path(src, kind=kind)
    except Exception as e:
        error = repr(e)

    archived: Path | None = None
    if summary is not None:
        # Deck checklists use a flat naming pattern: <setcode>-<kind>-checklist.<ext>
        # Archive with timestamp under processed/ so re-runs don't collide.
        ext = src.suffix.lstrip(".") or "xlsx"
        when = datetime.now()
        archived = PROCESSED_DIR / f"{src.stem}-{when:%Y-%m-%d-%H%M%S}.{ext}"
        archived.parent.mkdir(parents=True, exist_ok=True)
        src.rename(archived)

    meta = sets_mod.read_master_list_meta(archived or src) or {}
    # The global precon catalog carries no anchor_code/set_codes (it spans every
    # set); its rows each name their own set. Fall back to a bare kind label.
    set_code = meta.get("anchor_code") or meta.get("set_codes") or ""
    log_label = f"{kind}:{set_code}" if set_code else kind
    # Unified summary shape: ``built`` copies added, ``deconstructed``
    # torn-down/loose copies added.
    rows_added = (summary or {}).get("built", 0)
    rows_updated = (summary or {}).get("deconstructed", 0)
    # Record a `precon` ingest event for the checklist as a whole. The per-card
    # inventory deltas are emitted by import_precon (which each deck copy routes
    # through); this event is the file-level audit row (label/sha/archive +
    # built/deconstructed copy counts). Deck-checklist ingest is additive.
    with db.connect() as conn:
        ingest_mod.create_event(
            conn, "precon",
            label=log_label,
            source_path=str(src),
            archived_path=str(archived) if archived else None,
            source_sha256=sha,
            mode="additive",
            rows_added=rows_added,
            rows_updated=rows_updated,
            rows_zeroed=0,
            status="success" if error is None else "failed",
            error=error,
        )

    if json_out:
        out = {
            "status": "success" if error is None else "failed",
            "file": str(src),
            "archived_path": str(archived) if archived else None,
            "kind": kind,
            "set_code": set_code,
            "sha256": sha,
            "summary": summary,
            "error": error,
        }
        json.dump(out, sys.stdout, indent=2, default=str)
        sys.stdout.write("\n")
        if error is not None:
            raise typer.Exit(2)
        return

    if error is not None:
        typer.echo(f"error: {kind} ingest failed: {error}", err=True)
        raise typer.Exit(2)

    scope_seg = f" ({set_code})" if set_code else ""
    # Two summary shapes share the unified built/deconstructed tallies:
    #   - MODIFY precon rows carry ``count_before``/``count_after`` (signed delta).
    #   - ADD rows (jumpstart + precon add) carry ``acquired_qty``/``net_new``.
    is_modify = bool(summary["per_row"]) and "count_before" in summary["per_row"][0]
    typer.echo(
        f"{noun}{scope_seg}: "
        f"{summary['rows_acted']}/{summary['rows_total']} rows acted on, "
        f"{summary['built']} built, "
        f"{summary['deconstructed']} deconstructed, "
        f"{summary['inv_qty_total']} card-qty added to inventory."
    )
    for row in summary["per_row"]:
        if row["error"]:
            typer.echo(f"  ! {row['file_name']}: {row['error']}", err=True)
            continue
        if is_modify:
            bc, bd = row["count_before"]
            ac, ad = row["count_after"]
            typer.echo(
                f"  {row['file_name']} ({row['label']}): "
                f"built {bc}→{ac}, deconstructed {bd}→{ad}"
                + (f"  [+{row['built']} built]" if row["built"] else "")
                + (f"  [+{row['torn_down']} torn down]" if row["torn_down"] else "")
            )
        else:
            # add mode: acquired copies split into built/deconstructed.
            parts = []
            if row["built"]:
                parts.append(f"{row['built']} built → {row['slug']}")
            if row["torn_down"]:
                parts.append(f"{row['torn_down']} deconstructed")
            tag = "net-new" if row.get("net_new") else "duplicate → auto-deconstructed"
            typer.echo(
                f"  {row['file_name']} ({row['label']}): "
                f"acquired {row['acquired_qty']} → {', '.join(parts) or 'no-op'}  [{tag}]"
            )
        if row.get("warning"):
            typer.echo(f"    note: {row['warning']}", err=True)
        if row["missing_sids"]:
            typer.echo(
                f"    warning: {len(row['missing_sids'])} entries had no scryfallId",
                err=True,
            )
    for w in summary["warnings"]:
        typer.echo(f"  warning: {w}", err=True)
    if archived:
        typer.echo(f"Archived {noun} checklist → {archived}")


@set_app.command("ingest")
def set_ingest(
    name_or_code: str = typer.Argument(
        None,
        help="Set name or code. Optional when --path is given AND the file has a _meta sheet.",
    ),
    path: Path = typer.Option(
        None, "--path",
        help="Override path to the inventory checklist. Default: input/<slug>-master.xlsx.",
    ),
    mode: str = typer.Option(
        None, "--mode",
        help="OPTIONAL OVERRIDE. 'replace' (each in-partition row is SET to its "
             "cell value — a signed change vs current) or 'additive' (only qty>0 "
             "cells add to existing). Default: auto-detect from the checklist's "
             "_meta.mode ('modify' → replace, 'add' → additive). Pass --mode "
             "explicitly only to override the file's declared intent (logs a "
             "stderr warning) OR for legacy files with no _meta.mode.",
    ),
    zero_untouched: bool = typer.Option(
        None, "--zero-untouched/--no-zero-untouched",
        help="Replace/modify ingest ONLY. When set, in-partition rows absent "
             "from the file are also zeroed (full-audit: file is authoritative). "
             "Default: not set — you're asked at a terminal; with --json it "
             "defaults to NOT zeroing (safe; the file is a delta, not a wipe); "
             "with no terminal and no --json, pass one of the two flags.",
    ),
    force: bool = typer.Option(
        False, "--force",
        help="Re-ingest even if this exact file (by SHA-256) succeeded previously.",
    ),
    allow_stale: bool = typer.Option(
        False, "--allow-stale",
        help="Ingest a modify checklist even if the collection changed since it "
             "was generated — those rows are set back to the sheet's values.",
    ),
    json_out: bool = typer.Option(
        False, "--json",
        help="Emit a single JSON document on stdout summarizing the run "
             "(for the /ingest-new-inventory-list slash command).",
    ),
):
    """Ingest a filled-in inventory checklist, then archive it under input/processed/.

    Imports the qty_normal / qty_foil cells into ``set:<anchor>`` honoring
    the file's partition (set codes + rarity from ``_meta`` or inferred from
    rows), then atomically renames the file with a timestamp so the next
    ``mm set master-list`` run will produce a fresh inventory checklist
    pre-populated from the now-saved DB state.

    The ingest mode is read from the checklist's _meta sheet by default
    (``modify`` checklists → replace semantics, ``add`` checklists → additive
    semantics). Pass ``--mode`` explicitly to override; the override is honored
    with a stderr warning when it disagrees with the file's declared mode.

    A modify ingest is refused (exit 5, nothing written) when the ledger shows
    a row it would change moved since the file's ``_meta.generated_at`` — the
    stale sheet would set it back. Regenerate the checklist, or pass
    ``--allow-stale``.
    """
    if mode is not None and mode not in ("replace", "additive"):
        typer.echo(f"error: --mode must be 'replace' or 'additive', got {mode!r}", err=True)
        raise typer.Exit(2)

    # ---- kind dispatch (early): deck checklists (precon / jumpstart, its
    # species) route to the shared deck-checklist engine BEFORE the
    # inventory-specific anchor resolution below. The global precon catalog has
    # no anchor_code/set_codes in its _meta (it spans every set), so it must
    # short-circuit here or the anchor resolution would reject it. Only applies
    # with an explicit --path (deck checklists are always ingested by path).
    if path is not None and path.exists():
        early_meta = sets_mod.read_master_list_meta(path) or {}
        early_kind = early_meta.get("kind")
        if early_kind in ("jumpstart", "precon"):
            _ingest_deck_checklist(path, kind=early_kind, sha=_file_sha256(path),
                                   force=force, json_out=json_out)
            return

    # Resolve path + anchor. Either name_or_code or --path must give us enough.
    if path is not None:
        src = path
        if not src.exists():
            typer.echo(f"error: no inventory checklist found at {src}", err=True)
            raise typer.Exit(2)
        # Try the file's _meta first; fall back to name_or_code arg.
        meta = sets_mod.read_master_list_meta(src)
        if meta and meta.get("anchor_code"):
            anchor = meta["anchor_code"]
            slug = meta.get("slug") or _slug(anchor)
        elif name_or_code:
            try:
                r = sets_mod.resolve(name_or_code)
            except LookupError as e:
                typer.echo(f"error: {e}", err=True); raise typer.Exit(2)
            anchor = r.code
            slug = _slug(r.name)
        else:
            typer.echo(
                "error: --path file has no _meta sheet; pass NAME_OR_CODE to disambiguate",
                err=True,
            )
            raise typer.Exit(2)
    else:
        if not name_or_code:
            typer.echo("error: provide either NAME_OR_CODE or --path", err=True)
            raise typer.Exit(2)
        try:
            r = sets_mod.resolve(name_or_code)
        except LookupError as e:
            typer.echo(f"error: {e}", err=True); raise typer.Exit(2)
        anchor = r.code
        slug = _slug(r.name)
        # Look for intake docs matching this family's slug, in either format.
        # There can be more than one (master + rarity slices, or both xlsx and
        # md side-by-side); if exactly one matches use it, otherwise force the
        # user to disambiguate via --path.
        candidates = []
        if INPUT_DIR.exists():
            for ext in ("xlsx", "md"):
                candidates.extend(INPUT_DIR.glob(f"{slug}-*.{ext}"))
            candidates = sorted(candidates)
        if not candidates:
            typer.echo(f"error: no inventory checklist (.xlsx/.md) found in {INPUT_DIR}/ for slug {slug!r}", err=True)
            typer.echo(f"  run `mm set master-list {name_or_code!r}` first", err=True)
            raise typer.Exit(2)
        if len(candidates) > 1:
            typer.echo(
                f"error: multiple inventory checklists match slug {slug!r}; "
                "pass --path to choose:",
                err=True,
            )
            for c in candidates:
                typer.echo(f"  - {c}", err=True)
            raise typer.Exit(2)
        src = candidates[0]

    # ---- Mode resolution: auto-detect from _meta.mode, reconcile with --mode ----
    # Read _meta unconditionally now (the path-resolution branches above may
    # or may not have already done so). Source of truth is the file we're
    # about to ingest, regardless of how we found it.
    file_meta = sets_mod.read_master_list_meta(src) or {}
    declared_meta_mode = file_meta.get("mode")  # 'modify', 'add', or None (legacy)
    declared_to_op = {"modify": "replace", "add": "additive"}
    declared_op = declared_to_op.get(declared_meta_mode)  # 'replace', 'additive', or None
    if mode is None:
        # No explicit override → use the file's declared mode.
        if declared_op is None:
            typer.echo(
                f"error: this checklist has no _meta.mode (likely generated before "
                f"mode-aware tagging). Pass --mode replace or --mode additive "
                f"explicitly to ingest it.",
                err=True,
            )
            raise typer.Exit(2)
        mode = declared_op
    elif declared_op is not None and declared_op != mode:
        # User passed --mode AND it disagrees with the file's declaration.
        # Honor the override but warn loudly — getting this wrong on a
        # 'modify' checklist run as 'additive' (or vice versa) silently
        # corrupts the inventory state.
        typer.echo(
            f"warning: file's _meta.mode is {declared_meta_mode!r} (would ingest "
            f"as {declared_op!r}); --mode override is {mode!r} — applying "
            f"{mode!r} as requested. If this is wrong, ctrl-C now.",
            err=True,
        )
    # else: --mode passed and either agrees with declared OR file is legacy
    # (declared_op is None and user provided explicit --mode, which is fine).

    # Resolve zero_untouched (replace/modify only). Tri-state --flag:
    #   explicit --zero-untouched / --no-zero-untouched → honor it.
    #   unset + --json (non-interactive) → False (safe: file is a delta).
    #   unset + interactive → ask; default No.
    do_zero = False
    if mode == "replace":
        if zero_untouched is not None:
            do_zero = zero_untouched
        elif json_out:
            do_zero = False
        else:
            do_zero = interactive.confirm(
                "This is a MODIFY (replace) ingest. Each row in the file is set "
                "to its cell value. Also ZERO in-partition rows that are ABSENT "
                "from the file? (only if the file is a full-inventory audit)",
                flag="--zero-untouched or --no-zero-untouched",
                default=False,
            )
    sha = _file_sha256(src)
    log_label = f"set:{anchor}"
    with db.connect() as conn:
        prior = ingest_mod.find_events_by_sha(conn, sha)
    prior_success = next((p for p in prior if p["status"] == "success"), None)
    if prior_success and not force:
        msg = (
            f"this file's SHA-256 matches a previous successful ingest "
            f"(event id {prior_success['id']}, "
            f"mode {prior_success['mode']}, at {prior_success['at']})."
        )
        if json_out:
            json.dump({
                "status": "duplicate",
                "file": str(src),
                "sha256": sha,
                "prior_log": prior_success,
                "message": msg,
            }, sys.stdout, indent=2)
            sys.stdout.write("\n")
        else:
            typer.echo(f"refusing to re-ingest: {msg}", err=True)
            typer.echo("  pass --force to proceed (the file will be re-applied "
                       "in the chosen --mode and a new log row will be added).", err=True)
        raise typer.Exit(EXIT_DUPLICATE_INGEST)

    # Run the actual import — V2 path writes directly to the inventory table,
    # honoring the file's partition (set codes + rarity from _meta or rows).
    # The engine opens the `checklist` ingest event and appends signed ledger
    # deltas in its own transaction; it returns the ingest_id so we can stamp
    # the archived_path after renaming the file.
    error: str | None = None
    result: dict | None = None
    try:
        result = sets_mod.ingest_inventory_from_xlsx(
            src, mode=mode, zero_untouched=do_zero,
            label=log_label, source_sha256=sha, allow_stale=allow_stale,
        )
    except sets_mod.StaleCounts as e:
        # Nothing was written or archived; the file stays in place.
        labels = _stale_row_labels(e.rows)
        rows = [{**r, **labels.get(r["scryfall_id"], {"set": None, "cn": None, "name": None})}
                for r in e.rows]
        regenerate = _stale_regenerate_cmd(src, anchor, file_meta)
        if json_out:
            json.dump({"status": "stale", "file": str(src), "anchor": anchor,
                       "mode": declared_meta_mode, "kind": file_meta.get("kind"),
                       "message": str(e), "regenerate": regenerate, "rows": rows},
                      sys.stdout, indent=2)
            sys.stdout.write("\n")
        else:
            typer.echo(f"error: {e}", err=True)
            for r in rows[:20]:
                label = (f"{(r['set'] or '').upper()} {r['cn']} {r['name']}"
                         if r["name"] else r["scryfall_id"])
                typer.echo(f"  {label} [{r['finish']}]: sheet {r['expected']} → now {r['current']}",
                           err=True)
            if len(rows) > 20:
                typer.echo(f"  …and {len(rows) - 20} more", err=True)
            typer.echo("Two ways out:", err=True)
            typer.echo(f"  regenerate (discards any edits in this file): {regenerate}", err=True)
            typer.echo("  ingest anyway (sets the listed rows back to the sheet's values): "
                       "add --allow-stale", err=True)
        raise typer.Exit(EXIT_STALE_CHECKLIST)
    except Exception as e:
        error = repr(e)

    archived: Path | None = None
    if result is not None:
        # Compute slice suffix from the file's stem for the archive name.
        # Possible stems:
        #   <slug>-checklist           → unsliced (V1.6+)
        #   <slug>-<slice>-checklist   → sliced (V1.6+)
        #   <slug>-<slice>             → pre-V1.6 file the user hand-renamed
        #   <slug>                     → pre-V1.6 unsliced (rare)
        # Strip ``-checklist`` first so the rest is just ``<slug>[-<slice>]``.
        stem = src.stem
        if stem.endswith("-checklist"):
            stem = stem[: -len("-checklist")]
        if stem == slug:
            slice_suffix = ""
        elif stem.startswith(f"{slug}-"):
            slice_suffix = stem[len(slug) + 1:]
        else:
            slice_suffix = stem
        ext = src.suffix.lstrip(".") or "xlsx"
        archived = _processed_path(slug, slice_suffix, ext=ext)
        archived.parent.mkdir(parents=True, exist_ok=True)
        src.rename(archived)

    # The `checklist` ingest event + its signed deltas were already written by
    # the engine (atomic with the inventory mutation). Here we only stamp the
    # archived_path now that the file has been renamed under processed/. On a
    # failed ingest the engine raised before creating an event, so there's
    # nothing to finalize.
    if result is not None and result.get("ingest_id") is not None:
        with db.connect() as conn:
            ingest_mod.finalize_event(
                conn, result["ingest_id"],
                archived_path=str(archived) if archived else None,
            )

    # Snapshot inventory in this set's family post-ingest.
    inv_summary = None
    if error is None:
        try:
            family_codes = set(sets_mod.resolve(anchor).all_codes)
        except LookupError:
            family_codes = {anchor}
        inv_rows = [r for r in inv_mod.inventory_show() if r.set_code in family_codes]
        inv_summary = {
            "distinct_rows": len(inv_rows),
            "total_qty": sum(r.quantity for r in inv_rows),
            "total_value": sum((r.line_value or 0.0) for r in inv_rows),
        }

    if json_out:
        out = {
            "status": "success" if error is None else "failed",
            "file": str(src),
            "archived_path": str(archived) if archived else None,
            "anchor_code": anchor,
            "mode": mode,
            "zero_untouched": do_zero,
            "sha256": sha,
            "rows_added": (result or {}).get("added", 0),
            "rows_updated": (result or {}).get("updated", 0),
            "rows_zeroed": (result or {}).get("zeroed", 0),
            "warnings": (result or {}).get("warnings", []),
            "not_found": (result or {}).get("not_found", []),
            "extras": (result or {}).get("extras", []),
            "inventory_summary": inv_summary,
            "error": error,
        }
        json.dump(out, sys.stdout, indent=2, default=str)
        sys.stdout.write("\n")
        if error is not None:
            raise typer.Exit(2)
        return

    if error is not None:
        typer.echo(f"error: ingest failed: {error}", err=True)
        raise typer.Exit(2)

    zero_note = "" if mode != "replace" else (
        " [zeroed absent rows]" if do_zero else " [absent rows left alone]"
    )
    typer.echo(
        f"Inventory ({anchor}): {result['updated']} updated, "
        f"{result['added']} added, {result['zeroed']} zeroed (mode={mode}{zero_note})"
    )
    for w in result["warnings"]:
        typer.echo(f"  warning: {w}", err=True)
    for nf in result["not_found"]:
        if "raw" in nf:
            typer.echo(f"  not found: {nf['raw']} ({nf.get('reason','')})", err=True)
        else:
            typer.echo(f"  not found: {nf}", err=True)
    for ex in result["extras"]:
        typer.echo(f"  extra (outside file's partition): {ex['raw']}", err=True)
    typer.echo(f"Archived inventory checklist → {archived}")
    if inv_summary:
        typer.echo(
            f"Inventory in {anchor} family: {inv_summary['distinct_rows']} rows, "
            f"qty {inv_summary['total_qty']}, value ${inv_summary['total_value']:.2f}"
        )


# ---------- inventory (V2) ----------

def _read_text_or_path(source: str | None) -> tuple[str | None, Path | None]:
    """Resolve the (text, path) tuple for an import source argument.

    None or '-' means stdin. A non-existent path errors out.
    """
    if source is None or source == "-":
        return sys.stdin.read(), None
    p = Path(source)
    if not p.exists():
        typer.echo(f"error: file not found: {p}", err=True); raise typer.Exit(2)
    return None, p


def _resolve_block(text: str | None, path: Path | None):
    """Parse a text block / file with parsers.parse_text + resolve.

    Returns the ParseResult. Caller decides how to route entries into the
    target table (inventory / wishlist / deck_cards).
    """
    from . import parsers as _parsers
    if path is not None:
        fmt = _parsers.detect_format(path)
        if fmt == "xlsx":
            result = _parsers.parse_master_list_xlsx(path)
        elif fmt == "md":
            result = _parsers.parse_master_list_md(path)
        else:
            result = _parsers.parse_text(path.read_text(encoding="utf-8"))
    else:
        result = _parsers.parse_text(text)
    _parsers.resolve(result)
    return result


@inventory_app.command("show")
def inventory_show_cmd():
    """Show every printing in inventory with quantities and current value."""
    rows = inv_mod.inventory_show()
    if not rows:
        typer.echo("(inventory empty)"); return
    typer.echo(f"{'qty':>4} {'finish':>7} {'set':>6} {'cn':>6}  name (rarity, usd)")
    for r in rows:
        usd = f"${r.unit_price:.2f}" if r.unit_price is not None else "—"
        typer.echo(f"{r.quantity:>4} {r.finish:>7} {r.set_code:>6} "
                   f"{r.collector_number:>6}  {r.display_name} ({r.rarity}, {usd})")


@inventory_app.command("value")
def inventory_value_cmd():
    """Total inventory value in USD."""
    v = inv_mod.inventory_value()
    typer.echo(f"Inventory: ${v['total']:.2f} across {v['rows']} rows")
    if v["missing_price"]:
        typer.echo(f"Cards without USD price ({len(v['missing_price'])}):")
        for name, set_code, cn, finish in v["missing_price"]:
            typer.echo(f"  {name} ({set_code.upper()}) {cn} [{finish}]")


@inventory_app.command("add")
def inventory_add_cmd(
    scryfall_id: str = typer.Argument(...),
    finish: str = typer.Argument(..., help="nonfoil | foil"),
    qty: int = typer.Argument(1),
    replace: bool = typer.Option(False, "--replace", help="Set quantity outright instead of summing."),
):
    """Add (or replace) a single printing in inventory."""
    try:
        result = inv_mod.inventory_add(scryfall_id, finish, qty, replace=replace)
    except ValueError as e:
        typer.echo(f"error: {e}", err=True); raise typer.Exit(2)
    typer.echo(f"{result['action']}: {scryfall_id} {finish} qty={result['new_qty']}")


def _parse_card_spec(spec: str) -> tuple[str, str, str, int]:
    """Parse a single card spec into (set_code, collector_number, finish, qty).

    Accepts a space form (``"SET CN [finish] [qty]"``) or a colon form
    (``"SET:CN[:finish][:qty]"``). finish defaults to "nonfoil", qty defaults
    to 1.
    """
    if ":" in spec:
        tokens = spec.split(":")
    else:
        tokens = spec.split()
    if len(tokens) < 2:
        raise ValueError(f"malformed card spec {spec!r}: expected at least 'SET CN'")
    set_code = tokens[0].lower()
    collector_number = tokens[1]
    finish = "nonfoil"
    qty = 1
    for token in tokens[2:]:
        if token == "":
            continue
        if token.lower() in ("foil", "nonfoil"):
            finish = token.lower()
        elif token.isdigit():
            n = int(token)
            if n <= 0:
                raise ValueError(f"malformed card spec {spec!r}: qty must be a positive integer, got {token!r}")
            qty = n
        else:
            raise ValueError(f"malformed card spec {spec!r}: unrecognized token {token!r}")
    return set_code, collector_number, finish, qty


@inventory_app.command("add-card")
def inventory_add_card_cmd(
    specs: list[str] = typer.Argument(..., help="One or more card specs: 'SET CN [finish] [qty]' or 'SET:CN[:finish][:qty]'. finish=nonfoil|foil (default nonfoil), qty default 1."),
    replace: bool = typer.Option(False, "--replace", help="Set quantity outright instead of summing."),
    json_out: bool = typer.Option(False, "--json", help="Emit result as JSON."),
):
    """Add one or more cards to inventory by set + collector number."""
    from . import parsers as _parsers
    try:
        parsed = [_parse_card_spec(spec) for spec in specs]
    except ValueError as e:
        typer.echo(f"error: {e}", err=True); raise typer.Exit(2)

    result = _parsers.ParseResult(entries=[
        _parsers.Entry(qty=qty, raw=spec, name="", set=set_code, collector_number=cn, foil=(finish == "foil"), section="mainboard")
        for spec, (set_code, cn, finish, qty) in zip(specs, parsed)
    ])
    _parsers.resolve(result)

    added = updated = 0
    cards_out = []
    # One `adhoc` ingest event for the whole add-card batch, and one transaction
    # so every card's insert + its ledger delta commit together.
    with db.connect() as conn:
        with db.catalog_first(conn):  # §25.3: cards commit before the ledger writes
            for entry in result.entries:
                if entry.card is not None:
                    db.upsert_card(conn, entry.card)
        with ingest_mod.open_ingest_event(
            "adhoc", label="inventory add-card", conn=conn,
        ) as rec:
            for entry in result.entries:
                if entry.card is None:
                    continue
                finish = "foil" if entry.foil else "nonfoil"
                r = inv_mod.inventory_add(entry.card["id"], finish, entry.qty,
                                          replace=replace, conn=conn,
                                          ingest_id=rec.ingest_id)
                if r["action"] == "inserted":
                    added += 1
                else:
                    updated += 1
                cards_out.append({
                    "set": entry.set, "cn": entry.collector_number, "finish": finish,
                    "qty": r["new_qty"], "name": entry.card.get("name"), "action": r["action"],
                })
                if not json_out:
                    typer.echo(f"  {r['action']}: {entry.card.get('name')} ({entry.set} {entry.collector_number}) [{finish}] qty={r['new_qty']}")

    if json_out:
        json.dump({
            "added": added, "updated": updated, "cards": cards_out,
            "warnings": result.warnings, "not_found": result.not_found,
        }, sys.stdout, indent=2)
        sys.stdout.write("\n")
        return

    typer.echo(f"Inventory: {added} added, {updated} updated")
    for w in result.warnings:
        typer.echo(f"  warning: {w}", err=True)
    for nf in result.not_found:
        if isinstance(nf, dict) and "raw" in nf:
            typer.echo(f"  not found: {nf['raw']} ({nf.get('reason','')})", err=True)
        else:
            typer.echo(f"  not found: {nf}", err=True)


@inventory_app.command("remove")
def inventory_remove_cmd(
    scryfall_id: str = typer.Argument(...),
    finish: str = typer.Argument(..., help="nonfoil | foil"),
    qty: int = typer.Option(None, "--qty", help="Subtract this many (omit to delete the row)."),
):
    """Remove (or decrement) a single printing in inventory."""
    result = inv_mod.inventory_remove(scryfall_id, finish, qty)
    typer.echo(f"{result['action']}: {scryfall_id} {finish} new_qty={result['new_qty']}")


@inventory_app.command("import")
def inventory_import_cmd(
    source: str = typer.Argument(None, help="Path to file (XLSX/text) or '-' for stdin."),
):
    """Read a Moxfield-style block (stdin or file) and add to inventory.

    Insert-or-sum semantics: re-importing the same block doubles the qty.
    Use ``mm inventory remove`` or ``mm inventory add --replace`` to undo.
    """
    text, path = _read_text_or_path(source)
    result = _resolve_block(text, path)
    added = updated = 0
    # One `import-block` ingest event for the pasted block, in one transaction.
    with db.connect() as conn:
        with db.catalog_first(conn):  # §25.3: cards commit before the ledger writes
            for entry in result.entries:
                if entry.card is not None:
                    db.upsert_card(conn, entry.card)
        with ingest_mod.open_ingest_event(
            "import-block",
            label="inventory import",
            source_path=str(path) if path else None,
            conn=conn,
        ) as rec:
            for entry in result.entries:
                if entry.card is None:
                    continue
                finish = "foil" if entry.foil else "nonfoil"
                r = inv_mod.inventory_add(entry.card["id"], finish, entry.qty,
                                          conn=conn, ingest_id=rec.ingest_id)
                if r["action"] == "inserted":
                    added += 1
                else:
                    updated += 1
    typer.echo(f"Inventory: {added} added, {updated} updated")
    for w in result.warnings:
        typer.echo(f"  warning: {w}", err=True)
    for nf in result.not_found:
        if isinstance(nf, dict) and "raw" in nf:
            typer.echo(f"  not found: {nf['raw']} ({nf.get('reason','')})", err=True)
        else:
            typer.echo(f"  not found: {nf}", err=True)


# ---------- wishlist (V2) ----------

@wishlist_app.command("show")
def wishlist_show_cmd(
    category: str = typer.Option(None, "--category", "-c", help="Filter to one category."),
):
    """Show wishlist entries (optionally filtered to one category)."""
    rows = wishlist_mod.wishlist_show(category=category)
    if not rows:
        scope = f"category={category!r}" if category else "all categories"
        typer.echo(f"(wishlist empty for {scope})"); return
    typer.echo(f"{'qty':>4} {'finish':>7} {'set':>6} {'cn':>6}  category   name (rarity, usd)")
    for r in rows:
        usd = f"${r.unit_price:.2f}" if r.unit_price is not None else "—"
        typer.echo(f"{r.qty_wanted:>4} {r.finish:>7} {r.set_code:>6} "
                   f"{r.collector_number:>6}  {r.category:10} {r.display_name} ({r.rarity}, {usd})")


@wishlist_app.command("categories")
def wishlist_categories_cmd():
    """List distinct wishlist categories with row/qty counts."""
    cats = wishlist_mod.wishlist_categories()
    if not cats:
        typer.echo("(no wishlist entries)"); return
    typer.echo(f"{'category':30} {'rows':>6} {'qty':>6}")
    for c in cats:
        typer.echo(f"{c['category']:30} {c['rows']:>6} {c['total_qty']:>6}")


@wishlist_app.command("value")
def wishlist_value_cmd(
    category: str = typer.Option(None, "--category", "-c"),
):
    """Total wishlist value in USD (acquisition floor)."""
    v = wishlist_mod.wishlist_value(category=category)
    scope = f"({category})" if category else "(all)"
    typer.echo(f"Wishlist {scope}: ${v['total']:.2f} across {v['rows']} rows")
    if v["missing_price"]:
        typer.echo(f"Cards without USD price ({len(v['missing_price'])}):")
        for name, set_code, cn, finish in v["missing_price"]:
            typer.echo(f"  {name} ({set_code.upper()}) {cn} [{finish}]")


@wishlist_app.command("add")
def wishlist_add_cmd(
    scryfall_id: str = typer.Argument(...),
    finish: str = typer.Argument(..., help="nonfoil | foil | either"),
    category: str = typer.Argument("default"),
    qty: int = typer.Argument(1),
    priority: int = typer.Option(None, "--priority"),
    notes: str = typer.Option(None, "--notes"),
):
    """Add a single printing to a wishlist category."""
    try:
        result = wishlist_mod.wishlist_add(scryfall_id, finish, category, qty,
                                           priority=priority, notes=notes)
    except ValueError as e:
        typer.echo(f"error: {e}", err=True); raise typer.Exit(2)
    typer.echo(f"{result['action']}: {scryfall_id} {finish} {category} qty={result['new_qty']}")


@wishlist_app.command("remove")
def wishlist_remove_cmd(
    scryfall_id: str = typer.Argument(...),
    finish: str = typer.Argument(..., help="nonfoil | foil | either"),
    category: str = typer.Argument("default"),
    qty: int = typer.Option(None, "--qty"),
):
    """Remove a wishlist entry (or decrement its qty)."""
    result = wishlist_mod.wishlist_remove(scryfall_id, finish, category, qty)
    typer.echo(f"{result['action']}: {scryfall_id} {finish} {category} new_qty={result['new_qty']}")


@wishlist_app.command("import")
def wishlist_import_cmd(
    category: str = typer.Argument(...),
    source: str = typer.Argument(None, help="Path to file or '-' for stdin."),
    finish: str = typer.Option("either", "--finish", help="Default finish for imported lines."),
):
    """Read a Moxfield-style block and add to a wishlist category."""
    if finish not in ("nonfoil", "foil", "either"):
        typer.echo(f"error: --finish must be nonfoil|foil|either, got {finish!r}", err=True)
        raise typer.Exit(2)
    text, path = _read_text_or_path(source)
    result = _resolve_block(text, path)
    added = updated = 0
    with db.connect() as conn:
        for entry in result.entries:
            if entry.card is None:
                continue
            db.upsert_card(conn, entry.card)
    for entry in result.entries:
        if entry.card is None:
            continue
        # If the entry's parsed finish is foil, use that; otherwise the --finish default.
        eff_finish = "foil" if entry.foil else finish
        r = wishlist_mod.wishlist_add(entry.card["id"], eff_finish, category, entry.qty)
        if r["action"] == "inserted":
            added += 1
        else:
            updated += 1
    typer.echo(f"Wishlist {category!r}: {added} added, {updated} updated")
    for w in result.warnings:
        typer.echo(f"  warning: {w}", err=True)
    for nf in result.not_found:
        if isinstance(nf, dict) and "raw" in nf:
            typer.echo(f"  not found: {nf['raw']} ({nf.get('reason','')})", err=True)
        else:
            typer.echo(f"  not found: {nf}", err=True)


# ---------- deck (V2) ----------

@deck_app.command("ls")
def deck_ls_cmd():
    """List every deck. Columns:
      - ``status`` — the CURRENT version's composition-lifecycle state
        (``brew`` = in progress, ``tuned`` = finalized).
      - ``ver`` — the current version number (v1, v2, …).
      - ``state`` — physical state: ``decon`` flags a deck torn down for parts
        (or a product with no real decklist — Starter Collection / Scene Box).
    """
    ds = decks_mod.deck_list()
    if not ds:
        typer.echo("(no decks)"); return
    _state_flag = {"built": "", "deconstructed": "decon"}
    # Fetch each deck's current version (status + number) in one pass.
    status_by_slug: dict[str, tuple[str, int]] = {}
    for d in ds:
        cur = next((v for v in decks_mod.version_list(d.slug) if v.is_current), None)
        status_by_slug[d.slug] = (cur.status, cur.version_number) if cur else ("—", 0)
    typer.echo(f"{'slug':30} {'name':36} {'format':12} {'author':16} {'status':6} {'ver':>4} {'state':6} {'kind':4} {'updated_at'}")
    for d in ds:
        flags = _state_flag.get(getattr(d, "precon_state", "built"), "")
        status, vnum = status_by_slug[d.slug]
        vlabel = f"v{vnum}" if vnum else "—"
        typer.echo(f"{d.slug:30} {d.name:36} {(d.format or '—'):12} {(d.author or '—'):16} {status:6} "
                   f"{vlabel:>4} {flags:6} {d.kind:4} {d.updated_at}")


@deck_app.command("set-kind")
def deck_set_kind_cmd(
    slug: str = typer.Argument(...),
    kind: str = typer.Argument(..., help="deck | pool"),
):
    """Override a deck's KIND: ``deck`` (playable recipe) or ``pool`` (product
    contents, never playable). Survives ``mm deck backfill-kinds``."""
    try:
        decks_mod.set_kind(slug, kind)
    except (ValueError, LookupError) as e:
        typer.echo(f"error: {e}", err=True); raise typer.Exit(2)
    typer.echo(f"{slug}: kind set to {kind}")


@deck_app.command("printings")
def deck_printings_cmd(
    slug: str = typer.Argument(...),
    policy: str = typer.Argument(None, help="cheapest | generic | exact (omit to show the current one)"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Apply without asking when a built deck's cards must change"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show or set which printing stands for a deck's cards: ``cheapest`` (default:
    any printing, shown at the cheapest), ``generic`` (any printing, shown at the
    newest standard one) or ``exact`` (the stored printings). Precons are always
    exact. Cards pinned in the editor stay exact. In a BUILT deck a new choice can
    pull cards out: the swap is then listed and needs --yes."""
    from . import deck_edit, interactive, printing_policy
    swap = None
    try:
        if policy:
            swap = deck_edit.preview_printing_policy(slug, policy)
            if swap and swap["pull"]:
                with db.connect() as conn:
                    ids = {m["scryfall_id"] for key in swap for m in swap[key]}
                    card = {r["scryfall_id"]: r for r in conn.execute(
                        "SELECT scryfall_id, name, set_code, collector_number FROM cards "
                        f"WHERE scryfall_id IN ({','.join('?' * len(ids))})", list(ids))}
                typer.echo(f"{slug} is built. Changing its printings would:", err=True)
                for verb, key in (("pull", "pull"), ("put in", "sleeve"), ("leave short", "short")):
                    for m in swap[key]:
                        c = card[m["scryfall_id"]]
                        typer.echo(f"  {verb} {m['qty']}× {c['name']} ({c['set_code'].upper()} {c['collector_number']}, {m['finish']})", err=True)
                if not yes and not interactive.confirm("Change the built deck?", flag="--yes"):
                    typer.echo("nothing changed", err=True); raise typer.Exit(1)
            deck_edit.set_printing_policy(slug, policy)
        d = decks_mod.deck_get(slug)
        if d is None:
            raise LookupError(f"deck with slug {slug!r} not found")
    except (ValueError, LookupError, deck_edit.ReadOnlyDeck, deck_edit.StaleDraft) as e:
        typer.echo(f"error: {e}", err=True); raise typer.Exit(2)
    now = printing_policy.effective(d.printing_policy, d.source_precon_file_name)
    typer.echo(json.dumps({"slug": slug, "printing_policy": now, "swap": swap}) if as_json else f"{slug}: {now}")


@deck_app.command("backfill-kinds")
def deck_backfill_kinds_cmd():
    """Classify every precon deck row as deck/pool (skips user overrides)."""
    r = decks_mod.backfill_kinds()
    typer.echo(f"classified {r['classified']} precon rows ({r['changed']} changed): "
               f"{r['deck']} deck, {r['pool']} pool")


@deck_app.command("backfill-built")
def deck_backfill_built_cmd():
    """Mark imported / hand-built decks with nothing pledged as not built (one-off; idempotent)."""
    r = decks_mod.backfill_built_state()
    typer.echo(f"marked {r['corrected']} unpledged decks and {r['precon_extras']} extra precon copies as not built")


@deck_app.command("combos")
def deck_combos_cmd(
    slug: str = typer.Argument(...),
    as_json: bool = typer.Option(False, "--json", help="Print the full result as JSON."),
):
    """Commander Spellbook combos the deck contains and the ones it is ONE card away from
    (with what you own of the missing card and its cheapest price). Network, cached 24h."""
    from . import combos as combos_mod

    try:
        r = combos_mod.deck_combos(slug)
    except LookupError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(2)
    if as_json:
        typer.echo(json.dumps(combos_mod.to_json(r), indent=2))
        return
    if not r.available:
        typer.echo(r.error, err=True)
        raise typer.Exit(1)
    typer.echo(f"In the deck: {len(r.included)}")
    for c in r.included:
        typer.echo(f"  {' + '.join(p.name for p in c.pieces)} → {', '.join(c.produces[:2])}")
    typer.echo(f"One card away: {len(r.almost)} combos via {len(r.missing_cards)} cards"
               + (f" ({r.off_color} more need another color)" if r.off_color else ""))
    for m in r.missing_cards:
        f = m.piece.facts
        price = f"${f.lowest_usd:.2f}" if f.lowest_usd is not None else "—"
        typer.echo(f"  {m.piece.name}: {len(m.combos)} combo(s) · own {f.owned} ({f.free} free) · from {price}")


@deck_app.command("show")
def deck_show_cmd(slug: str = typer.Argument(...)):
    """Show every card in a deck (all boards)."""
    try:
        rows = decks_mod.deck_show(slug)
    except LookupError as e:
        typer.echo(f"error: {e}", err=True); raise typer.Exit(2)
    if not rows:
        typer.echo(f"(deck {slug!r} is empty)"); return
    d = decks_mod.deck_get(slug)
    if d is not None and d.author:
        typer.echo(f"# author: {d.author}", err=True)
    typer.echo(f"{'cnt':>4} {'finish':>7} {'board':>10} {'set':>6} {'cn':>6}  name (rarity, usd)")
    for r in rows:
        usd = f"${r.unit_price:.2f}" if r.unit_price is not None else "—"
        typer.echo(f"{r.count:>4} {r.finish:>7} {r.board:>10} {r.set_code:>6} "
                   f"{r.collector_number:>6}  {r.display_name} ({r.rarity}, {usd})")


@deck_app.command("create")
def deck_create_cmd(
    slug: str = typer.Argument(...),
    name: str = typer.Option(..., "--name"),
    format: str = typer.Option(None, "--format"),
    archetype: str = typer.Option(None, "--archetype"),
    notes: str = typer.Option(None, "--notes"),
):
    """Create a new (empty) deck. Starts at version 1 with status ``brew``."""
    try:
        d = decks_mod.deck_create(slug, name, format=format, archetype=archetype, notes=notes,
                                  precon_state="deconstructed")
    except ValueError as e:
        typer.echo(f"error: {e}", err=True); raise typer.Exit(2)
    typer.echo(f"Created deck #{d.deck_id}: {d.slug} ({d.name}) — v1 (brew)")


# ---------- versioning (SCD-2) ----------

@deck_app.command("versions")
def deck_versions_cmd(slug: str = typer.Argument(...)):
    """List every version of a deck (SCD-2 history), oldest first."""
    try:
        vs = decks_mod.version_list(slug)
    except LookupError as e:
        typer.echo(f"error: {e}", err=True); raise typer.Exit(2)
    if not vs:
        typer.echo("(no versions)"); return
    typer.echo(f"{'ver':>4} {'status':6} {'cur':>3} {'bracket':>7} {'from':25} {'reason'}")
    for v in vs:
        cur = "*" if v.is_current else ""
        br = f"B{v.suggested_bracket}" if v.suggested_bracket else "—"
        typer.echo(f"v{v.version_number:<3} {v.status:6} {cur:>3} {br:>7} "
                   f"{v.effective_from:25} {v.change_reason or ''}")


@deck_app.command("draft")
def deck_draft_cmd(
    slug: str = typer.Argument(...),
    reason: str = typer.Option(None, "--reason", help="Why you're cutting a new draft."),
):
    """Start a new ``brew`` version seeded from the current version's cards (a
    working copy to tweak). The prior version is kept as immutable history."""
    try:
        v = decks_mod.new_draft_from_current(slug, change_reason=reason)
    except LookupError as e:
        typer.echo(f"error: {e}", err=True); raise typer.Exit(2)
    typer.echo(f"Started v{v.version_number} (brew) of {slug} from the current version.")


@deck_app.command("version-new")
def deck_version_new_cmd(
    slug: str = typer.Argument(...),
    reason: str = typer.Option(None, "--reason"),
    empty: bool = typer.Option(False, "--empty", help="Start blank instead of copying current cards."),
):
    """Cut a new version. Copies the current version's cards unless ``--empty``."""
    try:
        v = decks_mod.create_version(slug, status="brew", change_reason=reason,
                                     copy_from_current=not empty)
    except LookupError as e:
        typer.echo(f"error: {e}", err=True); raise typer.Exit(2)
    how = "empty" if empty else "copied from current"
    typer.echo(f"Created v{v.version_number} (brew, {how}) of {slug}.")


@deck_app.command("status")
def deck_status_cmd(
    slug: str = typer.Argument(...),
    status: str = typer.Argument(None, help="brew | tuned. Omit to just show the current status."),
):
    """Get or set the current version's status (``brew``/``tuned``) directly.

    Setting status here does NOT run legality/bracket validation — use
    ``deck finalize`` for that. Use this to flip a finalized list back to
    ``brew`` for more editing."""
    try:
        if status is None:
            cur = next((v for v in decks_mod.version_list(slug) if v.is_current), None)
            if cur is None:
                typer.echo("(no current version)"); return
            typer.echo(f"{slug}: v{cur.version_number} status={cur.status}")
            return
        v = decks_mod.set_status(slug, status)
    except (LookupError, ValueError) as e:
        typer.echo(f"error: {e}", err=True); raise typer.Exit(2)
    typer.echo(f"{slug}: v{v.version_number} status set to {v.status}")


@deck_app.command("state")
def deck_state_cmd(
    slug: str = typer.Argument(...),
    state: str = typer.Argument(None, help="built | decon(structed). Omit to show current physical state."),
):
    """Get or set a deck's PHYSICAL state (``built`` / ``deconstructed``) — the
    deck-level axis independent of composition status/versioning."""
    d = decks_mod.deck_get(slug)
    if d is None:
        typer.echo(f"error: deck {slug!r} not found", err=True); raise typer.Exit(2)
    if state is None:
        typer.echo(f"{slug}: state={d.precon_state}")
        return
    norm = "deconstructed" if state in ("decon", "deconstructed") else state
    if norm not in ("built", "deconstructed"):
        typer.echo(f"error: state must be built|decon, got {state!r}", err=True); raise typer.Exit(2)
    decks_mod.set_precon_state(slug, norm)
    typer.echo(f"{slug}: state set to {norm}")


@deck_app.command("finalize")
def deck_finalize_cmd(
    slug: str = typer.Argument(...),
    reason: str = typer.Option(None, "--reason"),
    size: int = typer.Option(None, "--size", help="Override the expected deck size (e.g. a Brawl variant)."),
    no_spellbook: bool = typer.Option(False, "--no-spellbook", help="Skip the Commander Spellbook combo lookup (offline)."),
):
    """Mark the current version ``tuned`` and record legality + bracket metadata.

    WARN-ONLY: finalizing always succeeds. It prints the legality report (with
    any violations) and, for Commander decks, a SUGGESTED bracket floor + the
    cards that gate it — but never blocks. You are the authority."""
    try:
        res = decks_mod.finalize(slug, change_reason=reason, size_override=size,
                                 use_spellbook=not no_spellbook)
    except LookupError as e:
        typer.echo(f"error: {e}", err=True); raise typer.Exit(2)
    _print_legality(res["legality"])
    if res["bracket"] is not None:
        _print_bracket(res["bracket"])
    typer.echo(f"\n{slug}: v{res['version_number']} finalized (tuned).")


@deck_app.command("version-diff")
def deck_version_diff_cmd(
    slug: str = typer.Argument(...),
    version_a: int = typer.Argument(..., help="Earlier version number."),
    version_b: int = typer.Argument(..., help="Later version number."),
):
    """Show what changed between two versions of a deck (added / removed / changed)."""
    try:
        diff = decks_mod.version_diff(slug, version_a, version_b)
    except LookupError as e:
        typer.echo(f"error: {e}", err=True); raise typer.Exit(2)
    typer.echo(f"v{version_a} → v{version_b}: "
               f"+{len(diff['added'])} / -{len(diff['removed'])} / "
               f"~{len(diff['changed'])} changed / {diff['unchanged_count']} unchanged")
    for r in diff["added"]:
        typer.echo(f"  + {r['count']}x {r['name']} [{r['board']}/{r['finish']}]")
    for r in diff["removed"]:
        typer.echo(f"  - {r['count']}x {r['name']} [{r['board']}/{r['finish']}]")
    for r in diff["changed"]:
        typer.echo(f"  ~ {r['name']} [{r['board']}/{r['finish']}]: {r['count_a']} → {r['count_b']}")


@deck_app.command("legality")
def deck_legality_cmd(
    slug: str = typer.Argument(...),
    version: int = typer.Option(None, "--version", help="Version number (default: current)."),
    size: int = typer.Option(None, "--size"),
):
    """Check the current (or a specific) version's legality WITHOUT finalizing.

    Runs the deck's ``format`` through the legality validator and prints the
    report. Read-only — does not change status or write metadata."""
    from magic_manager import legality as legality_mod
    d = decks_mod.deck_get(slug)
    if d is None:
        typer.echo(f"error: deck {slug!r} not found", err=True); raise typer.Exit(2)
    with db.connect() as conn:
        if version is not None:
            vrow = conn.execute(
                "SELECT deck_version_id FROM deck_versions WHERE deck_id=? AND version_number=?",
                (d.deck_id, version)).fetchone()
            if vrow is None:
                typer.echo(f"error: {slug!r} has no version {version}", err=True); raise typer.Exit(2)
            vid = vrow["deck_version_id"]
        else:
            vid = d.current_version_id
        cards = decks_mod._materialize_for_checks(conn, vid)
    report = legality_mod.validate(cards, format=(d.format or "commander"), size_override=size)
    _print_legality(report.to_json())


@deck_app.command("bracket")
def deck_bracket_cmd(
    slug: str = typer.Argument(...),
    version: int = typer.Option(None, "--version"),
    no_spellbook: bool = typer.Option(False, "--no-spellbook"),
):
    """Suggest a Commander bracket FLOOR for the current (or a specific) version.

    Counts Game Changers, detects mass-land-denial / extra-turn cards, and (unless
    ``--no-spellbook``) queries Commander Spellbook for two-card combos. The result
    is a suggestion + the gating cards — never authoritative (you declare the bracket)."""
    from magic_manager import brackets as brackets_mod
    d = decks_mod.deck_get(slug)
    if d is None:
        typer.echo(f"error: deck {slug!r} not found", err=True); raise typer.Exit(2)
    with db.connect() as conn:
        if version is not None:
            vrow = conn.execute(
                "SELECT deck_version_id FROM deck_versions WHERE deck_id=? AND version_number=?",
                (d.deck_id, version)).fetchone()
            if vrow is None:
                typer.echo(f"error: {slug!r} has no version {version}", err=True); raise typer.Exit(2)
            vid = vrow["deck_version_id"]
        else:
            vid = d.current_version_id
        cards = decks_mod._materialize_for_checks(conn, vid)
    spellbook = None
    if not no_spellbook:
        from magic_manager import commander_spellbook as _sb
        spellbook = _sb
    detail = brackets_mod.suggest(cards, spellbook=spellbook)
    _print_bracket(detail.to_json())


def _print_legality(report: dict) -> None:
    """Render a legality report dict (from legality.LegalityReport.to_json)."""
    verdict = "LEGAL" if report["legal"] else "ILLEGAL"
    typer.echo(f"Legality [{report['format']}]: {verdict} ({report['checked_count']} cards checked)")
    for v in report["violations"]:
        marker = {"error": "✗", "warning": "!", "info": "·"}.get(v["severity"], "·")
        typer.echo(f"  {marker} [{v['code']}] {v['message']}")
        if v["cards"]:
            shown = ", ".join(v["cards"][:8])
            more = f" (+{len(v['cards'])-8} more)" if len(v["cards"]) > 8 else ""
            typer.echo(f"      {shown}{more}")


def _print_bracket(detail: dict) -> None:
    """Render a bracket detail dict (from brackets.BracketDetail.to_json)."""
    b = detail["suggested_bracket"]
    if b is None:
        typer.echo("Bracket: n/a (not a Commander deck)")
    else:
        typer.echo(f"Suggested bracket FLOOR: {b}  (a suggestion — you declare the actual bracket)")
    typer.echo(f"  Game Changers: {detail['game_changer_count']}"
               + (f" — {', '.join(detail['game_changers'])}" if detail["game_changers"] else ""))
    if detail["mass_land_denial"]:
        typer.echo(f"  Mass land denial: {', '.join(detail['mass_land_denial'])}")
    if detail["extra_turns"]:
        typer.echo(f"  Extra turns: {', '.join(detail['extra_turns'])}")
    if detail["two_card_combos"]:
        typer.echo(f"  Two-card combos: {detail['two_card_combos']}")
    for line in detail["rationale"]:
        typer.echo(f"  · {line}")


@deck_app.command("delete")
def deck_delete_cmd(
    slug: str = typer.Argument(...),
    yes: bool = typer.Option(False, "--yes", "-y"),
):
    """Delete a deck (cascades to deck_cards)."""
    if not yes:
        typer.echo("refusing without --yes; this deletes the deck and all its cards.", err=True)
        raise typer.Exit(2)
    n = decks_mod.deck_delete(slug)
    typer.echo(f"Deleted {n} deck(s)")


@deck_app.command("find")
def deck_find_cmd(
    query: str = typer.Argument(
        ...,
        help="A scryfall_id, a 'set cn' pair (QUOTED, e.g. 'fin 248'), or an exact card name (QUOTED if it has spaces). Tries each form in order.",
    ),
    json_out: bool = typer.Option(False, "--json"),
):
    """List every deck that contains a given printing.

    Resolution order: scryfall_id (UUID-shaped) → 'set cn' pair (two
    whitespace-separated tokens) → exact case-insensitive name match against
    cards.name OR cards.flavor_name. Reports per-deck commitments plus the
    inventory↔committed↔available math for the resolved scryfall_id.
    """
    import re as _re

    q = query.strip()
    candidates: list[str] = []  # scryfall_ids matching the query
    with db.connect() as conn:
        # Form 1: UUID-shaped → exact scryfall_id lookup.
        if _re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", q.lower()):
            r = conn.execute("SELECT scryfall_id FROM cards WHERE scryfall_id = ?", (q.lower(),)).fetchone()
            if r is not None:
                candidates.append(r["scryfall_id"])

        # Form 2: 'set cn' two-token form.
        if not candidates:
            parts = q.split()
            if len(parts) == 2:
                setc, cn = parts[0].lower(), parts[1]
                rows = conn.execute(
                    "SELECT scryfall_id FROM cards WHERE set_code = ? AND collector_number = ?",
                    (setc, cn),
                ).fetchall()
                candidates.extend(r["scryfall_id"] for r in rows)

        # Form 3: exact name (or flavor_name) match, case-insensitive.
        if not candidates:
            rows = conn.execute(
                "SELECT scryfall_id FROM cards "
                "WHERE LOWER(name) = ? OR LOWER(flavor_name) = ? "
                "ORDER BY set_code, collector_number",
                (q.lower(), q.lower()),
            ).fetchall()
            candidates.extend(r["scryfall_id"] for r in rows)

    if not candidates:
        typer.echo(f"no card found matching {query!r} (tried scryfall_id, 'set cn', and exact name)", err=True)
        raise typer.Exit(1)

    # For each candidate scryfall_id, gather (deck slug, board, finish, count)
    # plus inventory and computed available.
    results: list[dict] = []
    with db.connect() as conn:
        for sid in candidates:
            card = conn.execute(
                "SELECT name, flavor_name, set_code, collector_number, rarity FROM cards WHERE scryfall_id=?",
                (sid,),
            ).fetchone()
            # Version-scoped (V18): a printing "in a deck" means in the deck's
            # CURRENT version's composition — join deck_cards on the deck's
            # current_version_id pointer.
            deck_rows = conn.execute(
                "SELECT d.slug, dc.board, dc.finish, dc.count "
                "FROM deck_cards dc JOIN decks d ON d.current_version_id = dc.deck_version_id "
                "WHERE dc.scryfall_id = ? "
                "ORDER BY d.slug, dc.board, dc.finish",
                (sid,),
            ).fetchall()
            inv_rows = conn.execute(
                "SELECT finish, quantity FROM inventory WHERE scryfall_id = ?",
                (sid,),
            ).fetchall()
            committed_by_finish: dict[str, int] = {}
            for r in deck_rows:
                committed_by_finish[r["finish"]] = committed_by_finish.get(r["finish"], 0) + r["count"]
            owned_by_finish = {r["finish"]: r["quantity"] for r in inv_rows}
            available_by_finish = {
                fin: max(0, owned_by_finish.get(fin, 0) - committed_by_finish.get(fin, 0))
                for fin in set(owned_by_finish) | set(committed_by_finish)
            }
            results.append({
                "scryfall_id": sid,
                "name": card["name"],
                "flavor_name": card["flavor_name"],
                "set": card["set_code"],
                "collector_number": card["collector_number"],
                "rarity": card["rarity"],
                "decks": [
                    {"slug": r["slug"], "board": r["board"], "finish": r["finish"], "count": r["count"]}
                    for r in deck_rows
                ],
                "owned": owned_by_finish,
                "committed": committed_by_finish,
                "available": available_by_finish,
            })

    if json_out:
        json.dump(results, sys.stdout, indent=2); sys.stdout.write("\n")
        return

    for res in results:
        flavor = res["flavor_name"]
        display = f"{flavor} / {res['name']}" if flavor else res["name"]
        setc = (res["set"] or "?").upper()
        cn = res["collector_number"] or "?"
        typer.echo(f"\n{display} ({setc} {cn}, {res['rarity']})  scryfall_id={res['scryfall_id']}")
        if not res["decks"]:
            typer.echo("  (not in any deck)")
        else:
            for dk in res["decks"]:
                typer.echo(f"  deck={dk['slug']:<30} board={dk['board']:<10} finish={dk['finish']:<8} count={dk['count']}")
        # Math line
        finish_keys = sorted(set(res["owned"]) | set(res["committed"]))
        for fin in finish_keys:
            o = res["owned"].get(fin, 0)
            c = res["committed"].get(fin, 0)
            a = res["available"].get(fin, 0)
            typer.echo(f"  {fin:>7}: owned={o}  committed={c}  available={a}")


@deck_app.command("value")
def deck_value_cmd(slug: str = typer.Argument(...)):
    """Total deck value in USD."""
    try:
        v = decks_mod.deck_value(slug)
    except LookupError as e:
        typer.echo(f"error: {e}", err=True); raise typer.Exit(2)
    typer.echo(f"Deck {slug!r}: ${v['total']:.2f} across {v['rows']} rows")
    if v["missing_price"]:
        typer.echo(f"Cards without USD price ({len(v['missing_price'])}):")
        for name, set_code, cn, finish in v["missing_price"]:
            typer.echo(f"  {name} ({set_code.upper()}) {cn} [{finish}]")


@deck_app.command("import-precon")
def deck_import_precon_cmd(
    file_name: str = typer.Argument(
        ...,
        help="MTGJSON deck fileName (e.g. CounterBlitzFinalFantasyX_FIC). See `mm mtgjson decks` to list available precons.",
    ),
    slug: str = typer.Option(
        None, "--slug",
        help="Override the auto-derived slug. Defaults to slugified MTGJSON deck name.",
    ),
    name: str = typer.Option(
        None, "--name",
        help="Override the deck's display name. Defaults to MTGJSON 'name' field.",
    ),
    copies: int = typer.Option(
        1, "--copies", min=1,
        help="Multiply inventory-add by N (you opened N physical copies). Deck composition is still created ONCE — a recipe is a recipe. Use `mm deck compose <slug>` afterwards to pledge the physical copies to the deck.",
    ),
    add_inventory: bool = typer.Option(
        True, "--add-inventory/--no-add-inventory",
        help="Also add the precon's cards to inventory (default: yes). --no-add-inventory builds the deck composition without claiming physical ownership.",
    ),
    state: str = typer.Option(
        None, "--state",
        help="Precon unit state: 'built' (assembled deck, cards pledged) or "
             "'deconstructed' (torn down for parts — recipe kept, cards loose). "
             "Default: auto-detected (deconstructed for products with no real "
             "decklist — Starter Collection, Scene Box — else built).",
    ),
    deconstruct: bool = typer.Option(
        False, "--deconstruct", hidden=True,
        help="Deprecated alias for --state deconstructed.",
    ),
    merge_inventory: bool = typer.Option(
        False, "--merge-inventory",
        help="Skip deck creation; the composition already exists at this slug. Just add another copy's worth of cards to inventory. Requires the deck to already exist.",
    ),
):
    """Import an MTGJSON precon into the local DB.

    Creates one deck row (carrying the MTGJSON fileName, so precon unit counts
    derive straight from the decks table) AND adds the cards to inventory. The
    row's ``--state`` decides handling: ``built`` pledges a physical copy;
    ``deconstructed`` leaves cards loose. When ``--state`` is omitted it's
    auto-detected — products with no real decklist (Starter Collection, Scene
    Box) default to ``deconstructed``, everything else to ``built`` — and the
    choice is printed. This and the precon checklist feed one source of truth
    (no ledger).

    The MTGJSON Card(Deck) entries carry `identifiers.scryfallId` which maps
    directly to our cards table. No Scryfall API calls; the precon JSON is
    cached after first fetch.
    """
    # Resolve the state: explicit --state > --deconstruct alias > auto-detect.
    if state is not None:
        if state not in ("built", "deconstructed"):
            typer.echo(f"error: --state must be built|deconstructed, got {state!r}", err=True)
            raise typer.Exit(2)
        resolved_state = state
    elif deconstruct:
        resolved_state = "deconstructed"
    elif merge_inventory:
        resolved_state = "built"  # unused (no row created), keep valid
    else:
        resolved_state = mtgjson_mod.default_precon_state(file_name, name=name)
        if resolved_state == "deconstructed":
            typer.echo(
                f"ℹ auto-detected a product with no real decklist (not a playable "
                f"deck) → recording as deconstructed: cards go loose in inventory, "
                f"no pledged deck. Override with --state built if you really want "
                f"a deck.",
            )
    try:
        result = decks_mod.import_precon(
            file_name,
            slug=slug,
            name=name,
            copies=copies,
            add_inventory=add_inventory,
            deconstruct=(resolved_state != "built"),
            precon_state=(None if merge_inventory else resolved_state),
            merge_inventory=merge_inventory,
        )
    except mtgjson_mod.MtgJsonError as e:
        typer.echo(f"error: could not fetch MTGJSON precon {file_name!r}: {e}", err=True)
        raise typer.Exit(2)
    except ValueError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)

    deck_name = result["deck_name"]
    effective_slugs = result["effective_slugs"]
    if not merge_inventory and resolved_state != "built":
        slug_list = ", ".join(effective_slugs) or "(none)"
        label = "torn-down copy"
        typer.echo(
            f"Imported precon {deck_name!r} as {resolved_state} ({label}): "
            f"marker deck {slug_list}, cards loose in inventory — "
            f"{result['inv_added']} new rows, {result['inv_updated']} bumped, "
            f"{result['inv_qty_total']} total card-qty across "
            f"{result['inv_distinct']} distinct (printing, finish) entries × {copies} copies."
        )
    elif merge_inventory:
        typer.echo(
            f"Merged {copies} physical copies of {deck_name!r} into inventory: "
            f"{result['inv_added']} new rows, {result['inv_updated']} bumped "
            f"({result['inv_qty_total']} total card-qty). Deck composition untouched."
        )
    else:
        slug_list = ", ".join(effective_slugs) or "(none)"
        copies_note = f" × {copies} physical copies" if copies > 1 else ""
        typer.echo(
            f"Imported precon {deck_name!r} as deck: {slug_list}. "
            f"Deck rows: {result['deck_added']} added, {result['deck_updated']} updated "
            f"({result['deck_card_qty']} total card-qty)."
        )
        if add_inventory:
            typer.echo(
                f"Inventory{copies_note}: {result['inv_added']} new rows, "
                f"{result['inv_updated']} bumped ({result['inv_qty_total']} total card-qty)."
            )
            if copies > 1:
                typer.echo(
                    f"  Physical copies are LOOSE. Pledge one to the deck with "
                    f"`mm deck compose {effective_slugs[0]}`."
                )
        else:
            typer.echo("Inventory: skipped (--no-add-inventory).")

    missing_sids = result["missing_sids"]
    if missing_sids:
        typer.echo(
            f"warning: {len(missing_sids)} entries had no scryfallId and were skipped:",
            err=True,
        )
        for m in missing_sids[:5]:
            typer.echo(f"  - {m['name']} ({m['set']} {m['cn']}, board={m['board']})", err=True)
        if len(missing_sids) > 5:
            typer.echo(f"  ...and {len(missing_sids) - 5} more", err=True)


def _resolve_precon_filenames(
    target: str,
    name_query: str | None,
    *,
    want_all: bool,
    only_type: str | None,
    include_collector: bool,
) -> list[dict]:
    """Resolve the add-precon selector to a list of MTGJSON deck dicts.

    Three forms:
      - ``target`` is an exact MTGJSON fileName (``Name_CODE``) → that one deck.
      - ``target`` is a set code → every physical precon in that set
        (``--all`` / no name query), or the fuzzy-name match of ``name_query``.
      - ``target`` set code + ``name_query`` naming a **sealed box/bundle**
        (Beginner Box, Bundle, …) → the box's component decks. A sealed box has
        no decklist of its own, so it never appears in ``precon_variants``; its
        membership lives in ``sealedProduct[].contents.deck``. This is a
        FALLBACK: it only runs when the single-deck fuzzy path finds no match,
        so a real deck named the same still wins.

    Raises ``LookupError`` (→ exit 2) when nothing matches or a name query is
    ambiguous; the message lists the candidates so the caller can disambiguate.
    """
    def _try_sealed_box() -> list[dict] | None:
        """Resolve ``name_query`` as a sealed product's component decks, or None
        if no such product exists (let the deck-path error stand).

        Distinguishes three product outcomes and raises/warns accordingly:
          - no ``contents.deck`` at all → a genuinely deckless product (pack-only
            Bundle); raise (add-precon only tracks decks).
          - ``contents.deck`` present but NONE resolved to a local DeckList entry
            → a data/cache mismatch; raise a DISTINCT error (not "deckless").
          - some resolved, some not → PARTIAL; warn (naming the unresolved
            components) and proceed with what resolved.
        Also warns that precon-only flags (``--type`` / ``--include-collector``)
        don't apply to sealed-box resolution and were ignored."""
        if not name_query:
            return None
        try:
            refs = mtgjson_mod.sealed_product_deck_refs(target.lower(), name_query)
        except LookupError:
            return None  # no sealed product by that name — let the deck-path error stand
        resolved, unresolved = refs["resolved"], refs["unresolved"]
        if not refs["has_deck_contents"]:
            raise LookupError(
                f"sealed product {name_query!r} in {target.upper()} has no component "
                f"decks to add — add-precon only tracks decks; use bulk-add / "
                f"inventory add-card for loose cards."
            )
        if not resolved:
            # contents.deck listed decks but none matched the local DeckList —
            # a data/cache mismatch, NOT a genuinely deckless product.
            missing = ", ".join(r.get("name") or "?" for r in unresolved)
            raise LookupError(
                f"sealed product {name_query!r} in {target.upper()} lists "
                f"{len(unresolved)} component deck(s) but none resolved to a local "
                f"MTGJSON DeckList entry (data/cache mismatch — try "
                f"`.claude/skills/mtgjson-search/mtgjson.sh refresh {target.upper()}.json`). "
                f"Unresolved: {missing}."
            )
        if unresolved:
            total = len(resolved) + len(unresolved)
            missing = ", ".join(r.get("name") or "?" for r in unresolved)
            typer.echo(
                f"warning: sealed product {name_query!r} in {target.upper()} ships "
                f"{total} component deck(s); {len(resolved)} resolved, "
                f"{len(unresolved)} did NOT and will be skipped: {missing}. "
                f"(MTGJSON data/cache mismatch — the rest are being added.)",
                err=True,
            )
        if only_type or include_collector:
            typer.echo(
                "warning: --type / --include-collector don't apply to sealed-box "
                "resolution (a box's component decks come from sealedProduct, not "
                "the precon-type filter) — ignored.",
                err=True,
            )
        return resolved

    # Exact fileName? (deck() succeeds only for a real fileName; cheap, cached.)
    if name_query is None and not want_all:
        try:
            d = mtgjson_mod.deck(target)
            return [{
                "fileName": target,
                "name": d.get("name") or target,
                "type": d.get("type") or "",
                "code": (d.get("code") or "").upper(),
            }]
        except mtgjson_mod.MtgJsonError:
            pass  # not a fileName — fall through to set-code resolution

    variants = mtgjson_mod.precon_variants(
        target.lower(), only_type=only_type, include_collector=include_collector,
    )
    if not variants:
        # No single-deck precons in this set — but a sealed box might still exist
        # (its components are excluded types, e.g. Jumpstart). Try that first.
        box = _try_sealed_box()
        if box is not None:
            return box
        type_note = f" of type {only_type!r}" if only_type else ""
        raise LookupError(
            f"no physical precons{type_note} found for set {target!r} "
            f"(try `mm mtgjson decks --set {target.lower()}` to list them)."
        )

    if want_all or name_query is None:
        return variants

    # Fuzzy name match: case-insensitive substring first, then difflib.
    q = name_query.strip().lower()
    subs = [v for v in variants if q in (v["name"] or "").lower()]
    if len(subs) == 1:
        return subs
    pool = subs or variants
    if len(subs) > 1:
        names = ", ".join(f"{v['name']!r} ({v['fileName']})" for v in subs)
        raise LookupError(
            f"ambiguous name {name_query!r} for set {target!r} — matches: {names}. "
            f"Refine the name or pass --all."
        )
    # No substring hit — try difflib against the full variant list.
    import difflib
    best = difflib.get_close_matches(
        q, [(v["name"] or "").lower() for v in pool], n=3, cutoff=0.5,
    )
    if len(best) == 1:
        return [v for v in pool if (v["name"] or "").lower() == best[0]]
    # No single deck matched — deck-first fallback to a sealed box/bundle.
    box = _try_sealed_box()
    if box is not None:
        return box
    names = ", ".join(f"{v['name']!r} ({v['fileName']})" for v in pool)
    raise LookupError(
        f"no precon in set {target!r} matched name {name_query!r}. "
        f"Available: {names}. Pass --all to add every deck."
    )


@deck_app.command("add-precon")
def deck_add_precon_cmd(
    target: str = typer.Argument(
        ...,
        help="A set code (e.g. blc) OR an exact MTGJSON fileName (e.g. FamilyMatters_BLC).",
    ),
    name_query: str = typer.Argument(
        None,
        help="Fuzzy deck-name filter within the set (e.g. 'Family Matters'), OR the "
             "name of a sealed box/bundle (e.g. 'Foundations Beginner Box') to add its "
             "component decks. Omit with a set code to require --all.",
    ),
    constructed: int = typer.Option(
        None, "--constructed", "-c", min=0,
        help="Built copies to add per deck (each creates a deck + adds its cards to inventory).",
    ),
    deconstructed: int = typer.Option(
        None, "--deconstructed", "-d", min=0,
        help="Torn-down copies to add per deck (loose cards, marker deck row).",
    ),
    want_all: bool = typer.Option(
        False, "--all",
        help="With a set code: add EVERY physical precon in the set (no name query).",
    ),
    only_type: str = typer.Option(
        None, "--type",
        help="Filter set-code resolution to one exact product type (e.g. 'Commander Deck').",
    ),
    include_collector: bool = typer.Option(
        False, "--include-collector",
        help="Include '… Collector's Edition' variants (excluded by default).",
    ),
    json_out: bool = typer.Option(False, "--json", help="Emit the summary as JSON."),
):
    """Add constructed/deconstructed precon copies AS TRACKED UNITS.

    The one-liner form of filling a precon checklist: resolve the deck(s), then
    run the same deck+inventory transaction the checklist ingest uses. Precon
    unit counts are DERIVED from the ``decks`` table (each copy is a deck row
    carrying the MTGJSON fileName + a precon_state of built/deconstructed), so
    both this and ``mm deck import-precon`` feed the same single source of
    truth — there's no separate ledger to keep in sync.

    Selection:
      - ``mm deck add-precon blc --all``            → all BLC precons
      - ``mm deck add-precon blc "Family Matters"``  → one, by fuzzy name
      - ``mm deck add-precon FamilyMatters_BLC``     → one, by exact fileName
      - ``mm deck add-precon fdn "Foundations Beginner Box"`` → a sealed box's
        component decks (resolved via ``sealedProduct``; a box has no decklist
        of its own). Deck-first: a real deck by that name wins over a box.
      - ``--type "Commander Deck"``                  → narrow set resolution

    Additive: re-running adds ANOTHER copy (built 1→2). Remove a copy with
    ``mm deck delete <slug>``. If you pass NO count flags, the state is
    auto-detected per deck — products with no real decklist (Starter
    Collection, Scene Box) default to one ``deconstructed`` copy, everything
    else to one ``built`` copy.
    """
    explicit = any(v is not None for v in (constructed, deconstructed))
    if explicit and not (constructed or deconstructed):
        typer.echo("error: nothing to add — pass --constructed / --deconstructed > 0.", err=True)
        raise typer.Exit(2)

    try:
        decks = _resolve_precon_filenames(
            target, name_query, want_all=want_all,
            only_type=only_type, include_collector=include_collector,
        )
    except LookupError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)

    # Build the in-memory precon checklist (add mode) and run the shared engine —
    # the deck+inventory transaction the checklist ingest uses. No XLSX round-trip.
    # When the user gave explicit counts, use them verbatim for every deck.
    # Otherwise auto-detect per deck: no-real-decklist → deconstructed 1, else built 1.
    from . import parsers as _parsers
    rows = []
    auto_deconstructed = []
    for d in decks:
        if explicit:
            c, dq = (constructed or 0), (deconstructed or 0)
        else:
            st = mtgjson_mod.default_precon_state(d["fileName"], name=d.get("name"))
            c, dq = (0, 1) if st == "deconstructed" else (1, 0)
            if st == "deconstructed":
                auto_deconstructed.append(d.get("name") or d["fileName"])
        rows.append(_parsers.JumpstartRow(
            file_name=d["fileName"], theme=d.get("name") or "",
            keep_qty=c, deconstructed_qty=dq,
        ))
    parsed = _parsers.JumpstartParseResult(
        rows=rows, warnings=[], meta={"kind": "precon", "mode": "add"},
    )
    summary = sets_mod._apply_precon_checklist(parsed, mode="add")

    if json_out:
        json.dump(summary, sys.stdout, indent=2)
        sys.stdout.write("\n")
        return

    if auto_deconstructed:
        typer.echo(
            f"ℹ auto-detected {len(auto_deconstructed)} product(s) with no real "
            f"decklist (not playable decks) → recorded as deconstructed (cards "
            f"loose): {', '.join(auto_deconstructed)}. Override with --constructed/-c."
        )
    typer.echo(
        f"Added precons: {summary['rows_acted']} deck(s) changed — "
        f"{summary['built']} built, {summary['deconstructed']} torn down, "
        f"{summary['inv_qty_total']} cards added."
    )
    for pr in summary["per_row"]:
        bc, bd = pr["count_before"]
        ac, ad = pr["count_after"]
        typer.echo(
            f"  {pr['label']} ({pr['file_name']}): "
            f"built {bc}→{ac}, deconstructed {bd}→{ad}"
        )
        if pr.get("warning"):
            typer.echo(f"    warning: {pr['warning']}", err=True)
        if pr.get("error"):
            typer.echo(f"    error: {pr['error']}", err=True)
        if pr.get("missing_sids"):
            typer.echo(f"    note: {len(pr['missing_sids'])} entries had no scryfallId (skipped).", err=True)
    for w in summary.get("warnings", []):
        typer.echo(f"  warning: {w}", err=True)


@deck_app.command("import")
def deck_import_cmd(
    slug: str = typer.Argument(...),
    source: str = typer.Argument(None, help="Path to file or '-' for stdin."),
    board: str = typer.Option("main", "--board", help="main | side | commander | companion | maybe"),
):
    """Import a Moxfield-style block into a deck/board.

    The deck must already exist (use ``mm deck create``). All entries land
    on the given --board; for sideboards, run a second import with
    --board side.
    """
    if board not in ("main", "side", "commander", "companion", "maybe"):
        typer.echo(f"error: --board must be one of main/side/commander/companion/maybe, got {board!r}", err=True)
        raise typer.Exit(2)
    if decks_mod.deck_get(slug) is None:
        typer.echo(f"error: no deck {slug!r}; create with `mm deck create`", err=True)
        raise typer.Exit(2)
    text, path = _read_text_or_path(source)
    result = _resolve_block(text, path)
    with db.connect() as conn:
        for entry in result.entries:
            if entry.card is None:
                continue
            db.upsert_card(conn, entry.card)
    added = updated = 0
    for entry in result.entries:
        if entry.card is None:
            continue
        finish = "foil" if entry.foil else "nonfoil"
        r = decks_mod.deck_add_card(slug, entry.card["id"], board, finish, entry.qty)
        if r["action"] == "inserted":
            added += 1
        else:
            updated += 1
    typer.echo(f"Deck {slug!r} (board={board}): {added} added, {updated} updated")
    for w in result.warnings:
        typer.echo(f"  warning: {w}", err=True)
    for nf in result.not_found:
        if isinstance(nf, dict) and "raw" in nf:
            typer.echo(f"  not found: {nf['raw']} ({nf.get('reason','')})", err=True)
        else:
            typer.echo(f"  not found: {nf}", err=True)


@deck_app.command("import-deck")
def deck_import_deck_cmd(
    source_arg: str = typer.Argument(None, help="Path to normalized-cards JSON, or '-' for stdin."),
    slug: str = typer.Option(..., "--slug", help="Deck slug to create-or-append to."),
    name: str = typer.Option(None, "--name", help="Deck name (defaults to slug on create)."),
    force: bool = typer.Option(False, "--force", help="Re-import a deck already pulled from this source: "
                               "REPLACE its cards with the fresh pull (instead of refusing)."),
    add_to_collection: bool = typer.Option(False, "--add-to-collection",
                                           help="Also add one copy of the deck's playable cards to your collection "
                                                "(you have them in hand). The deck is still NOT marked built — "
                                                "run `mm deck compose <slug>` to pledge them."),
):
    """Ingest a normalized deck (JSON) fetched from Moxfield/Archidekt/MTGGoldfish/ManaBox/Scryfall/MythicHub/Moxgate/MTG Master.

    The JSON is produced by ``scripts/import_deck.py <url>`` (which owns all the
    network I/O per the repo's sanctioned-wrapper rule); this command does NO
    external fetch except the rate-limited Scryfall resolution inside
    ``decksource.import_deck``. Pipeline:

        uv run python scripts/import_deck.py <url> \\
            | uv run mm deck import-deck --slug my-deck -

    The JSON is either a bare list of normalized-card dicts or an object with a
    ``"cards"`` key (plus optional ``"name"``/``"author"``/``"source"``/``"id"``);
    see ``decksource`` for the schema.

    **Re-pull safety:** when the JSON carries ``source`` + ``id`` (every
    ``import_deck.py`` URL fetch does), re-importing a deck already pulled from that
    upstream is REFUSED (exit 3) so a second pull can't silently double every card;
    pass ``--force`` to replace the existing deck's cards with the fresh pull.
    """
    from . import decksource as _decksource

    text, path = _read_text_or_path(source_arg)
    raw = path.read_text(encoding="utf-8") if path is not None else (text or "")
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as e:
        typer.echo(f"error: input is not valid JSON: {e}", err=True)
        raise typer.Exit(2)
    author = src = source_deck_id = None
    if isinstance(payload, dict):
        cards = payload.get("cards") or []
        name = name or payload.get("name")
        author = payload.get("author")
        src = payload.get("source")
        source_deck_id = payload.get("id")
    else:
        cards = payload
    if not isinstance(cards, list) or not cards:
        typer.echo("error: no cards in input (expected a list of normalized-card dicts)", err=True)
        raise typer.Exit(2)

    res = _decksource.import_deck(
        cards, slug=slug, name=name, author=author,
        source=src, source_deck_id=source_deck_id, force=force,
    )
    if res.get("duplicate"):
        typer.echo(
            f"error: deck already imported from {src}:{source_deck_id} as slug "
            f"{res['existing_slug']!r}; re-run with --force to replace its cards.",
            err=True,
        )
        raise typer.Exit(3)
    verb = "created" if res["created"] else ("replaced" if res.get("replaced") else "updated")
    by = f" by {author}" if (author and res["created"]) else ""
    typer.echo(f"Deck {res['slug']!r} ({verb}){by}: {res['added']} added, {res['updated']} updated")
    if add_to_collection:
        from . import deck_edit as _deck_edit
        added = _deck_edit.add_recipe_to_collection(res["slug"])
        typer.echo(f"Added to collection: {added['summary']}")
    for w in res["warnings"]:
        typer.echo(f"  warning: {w}", err=True)
    for nf in res["not_found"]:
        typer.echo(
            f"  not found: {nf['qty']}x {nf.get('name') or ''} "
            f"({nf.get('set')}) {nf.get('collector_number')} ({nf['reason']})",
            err=True,
        )


@deck_app.command("push-moxfield")
def deck_push_moxfield_cmd(
    slug: str = typer.Argument(..., help="Local deck slug to push."),
    name: str = typer.Option(None, "--name", help="Name for the new Moxfield deck."),
):
    """Push a local deck to Moxfield by driving the deck-builder UI (best-effort).

    Moxfield has no write API, so this renders the deck to Moxfield's import-text
    format via the existing exporter and hands it to ``scripts/moxfield_push.py``,
    which pastes it into the bulk-import textarea with Playwright. Fragile by
    nature (UI selectors drift); confirm the result on Moxfield.
    """
    import subprocess

    if decks_mod.deck_get(slug) is None:
        typer.echo(f"error: no deck {slug!r}", err=True)
        raise typer.Exit(2)
    rows = sel_mod.materialize(f"deck:{slug}")
    block = exports.build("moxfield", rows)
    script = Path(__file__).resolve().parent.parent.parent / "scripts" / "moxfield_push.py"
    cmd = ["uv", "run", "python", str(script)]
    if name:
        cmd += ["--name", name]
    proc = subprocess.run(cmd, input=block, text=True)
    raise typer.Exit(proc.returncode)


# ---------- V5: physical composition (deck_assignments) ----------

@deck_app.command("compose")
def deck_compose_cmd(
    slug: str = typer.Argument(..., help="Deck slug to physically assemble from loose inventory."),
    foil_first: bool = typer.Option(
        False, "--foil-first",
        help="For 'either'-finish recipe slots, prefer foil over nonfoil (default: nonfoil first).",
    ),
    allow_shortfall: bool = typer.Option(
        False, "--allow-shortfall",
        help="Assign whatever inventory covers, skip rows that would overflow. Default: refuse to write anything if ANY row would overflow.",
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run",
        help="Preview the assignment (rows, shortfalls, 'either' choices) without writing.",
    ),
):
    """Pledge loose inventory to a deck to physically assemble it.

    The deck composition (deck_cards) is unchanged. Assignment happens in
    ``deck_assignments`` — a separate join table so inventory qty is preserved
    and the recipe survives a later decompose.

    Tops up: only the recipe cards NOT already pledged to this deck are
    pledged, so re-running on a partly-pledged deck completes it.

    Overflow protection: refuses to write if the total pledged (including
    prior assignments across all decks) would exceed either the deck's own
    recipe or the free inventory pool.
    """
    try:
        plan = decks_mod.deck_compose_plan(slug, foil_first=foil_first)
    except LookupError as e:
        typer.echo(f"error: {e}", err=True); raise typer.Exit(2)

    if dry_run:
        typer.echo(f"# selector: deck:{slug} (compose plan, foil_first={foil_first})")
        typer.echo(f"# rows: {len(plan['rows'])}  shortfalls: {len(plan['shortfalls'])}  either_choices: {len(plan['either_choices'])}")
        cov = decks_mod.compose_summary(plan)
        typer.echo(f"# already pledged to this deck: {cov['pledged']} of {cov['need']} card-qty")
        if plan["shortfalls"]:
            typer.echo("shortfalls:")
            for s in plan["shortfalls"][:20]:
                typer.echo(
                    f"  {s['scryfall_id'][:8]}/{s['finish']}: need {s['remaining']} "
                    f"(recipe {s['need']}, pledged {s['pledged']}), free {s['free']}"
                )
            if len(plan["shortfalls"]) > 20:
                typer.echo(f"  ...and {len(plan['shortfalls']) - 20} more")
        if plan["either_choices"]:
            typer.echo(f"either-slot resolutions: {len(plan['either_choices'])} (first 5 shown)")
            for c in plan["either_choices"][:5]:
                typer.echo(f"  {c['scryfall_id'][:8]}: chose {c['chose_finish']} ({c['reason']})")
        return

    try:
        result = decks_mod.deck_assign_from_composition(
            slug, foil_first=foil_first, allow_shortfall=allow_shortfall,
        )
    except LookupError as e:
        typer.echo(f"error: {e}", err=True); raise typer.Exit(2)
    except decks_mod.AssignmentOverflow as e:
        typer.echo(f"error: {e}", err=True)
        typer.echo(
            "Retry with --allow-shortfall to skip overflowing rows, or "
            "add the missing cards to inventory first.",
            err=True,
        )
        raise typer.Exit(3)

    typer.echo(
        f"Deck {slug!r} composed: {result['assigned_rows']} rows pledged "
        f"({result['assigned_qty']} total card-qty)."
    )
    if result.get("either_choices"):
        typer.echo(f"  Resolved {len(result['either_choices'])} 'either'-finish slot(s).")
    if result.get("shortfalls"):
        typer.echo(
            f"warning: skipped {len(result['shortfalls'])} row(s) that would overflow "
            f"(--allow-shortfall). Run `mm deck free {slug} --dry-run` to see them.",
            err=True,
        )


@deck_app.command("construct-from-loose")
def deck_construct_from_loose_cmd(
    file_name: str = typer.Argument(..., help="MTGJSON deck fileName, e.g. BlueBlack_FIN. Find via `mm mtgjson decks --set <code>`."),
    slug: str = typer.Option(None, "--slug", help="Override the derived deck slug (only when creating a new recipe)."),
    name: str = typer.Option(None, "--name", help="Override the deck display name (only when creating)."),
    foil_first: bool = typer.Option(
        False, "--foil-first",
        help="For 'either'-finish recipe slots, prefer foil over nonfoil (default: nonfoil first).",
    ),
    allow_shortfall: bool = typer.Option(
        False, "--allow-shortfall",
        help="Pledge whatever loose inventory covers, leaving the rest as shortfalls. Default: refuse to pledge if ANY card is short.",
    ),
    new_copy: bool = typer.Option(
        False, "--new-copy",
        help="Force a fresh deck row even if a built deck already exists for this fileName (a second physical copy).",
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run",
        help="Create the recipe if needed, then only PREVIEW the pledge (no assignments written).",
    ),
    json_out: bool = typer.Option(False, "--json", help="Emit the result dict as JSON."),
):
    """Register an MTGJSON precon as a tracked ``built`` deck and pledge the
    cards you already own LOOSE to it — WITHOUT adding them to inventory (no
    double-count).

    For a precon you assembled from singles you already had (e.g. the FIN
    Starter Kit decks). Creates the recipe if it doesn't exist yet (reusing an
    existing one for the same fileName on re-run — no ``-2`` clone), previews
    coverage vs your free inventory, and with ``--allow-shortfall`` pledges
    whatever is covered, leaving the rest visible as shortfalls.

    Contrast: `import-precon` ADDS the cards to inventory (a precon you just
    bought); this pledges cards ALREADY in inventory and adds nothing.
    """
    try:
        result = decks_mod.construct_precon_from_loose(
            file_name, slug=slug, name=name, foil_first=foil_first,
            allow_shortfall=allow_shortfall, new_copy=new_copy, dry_run=dry_run,
        )
    except mtgjson_mod.MtgJsonError as e:
        typer.echo(f"error: {e}", err=True); raise typer.Exit(2)
    except decks_mod.AssignmentOverflow as e:
        typer.echo(f"error: {e}", err=True)
        typer.echo(
            "Retry with --allow-shortfall to pledge what you own and leave the "
            "rest as shortfalls, or add the missing cards to inventory first. "
            "(The built deck row was created; a later run will reuse it.)",
            err=True,
        )
        raise typer.Exit(3)
    except (ValueError, LookupError) as e:
        typer.echo(f"error: {e}", err=True); raise typer.Exit(2)

    if json_out:
        typer.echo(json.dumps(result, indent=2)); return

    origin = "reused existing" if result["reused_existing"] else "created"
    typer.echo(
        f"Deck {result['slug']!r} ({origin} recipe, {result['recipe_card_qty']} "
        f"card-qty): {result['assigned_rows']} rows pledged "
        f"({result['assigned_qty']} card-qty)."
    )
    if result.get("either_choices"):
        typer.echo(f"  Resolved {len(result['either_choices'])} 'either'-finish slot(s).")
    sf = result.get("shortfalls") or []
    if dry_run:
        n = len(result["plan"]["shortfalls"])
        typer.echo(
            f"  DRY RUN — no assignments written. Coverage: "
            f"{len(result['plan']['rows']) - n}/{len(result['plan']['rows'])} rows "
            f"fully covered, {n} short."
        )
        for s in result["plan"]["shortfalls"][:20]:
            typer.echo(f"    short: {s['scryfall_id'][:8]}/{s['finish']}: need {s['need']}, free {s['free']}")
        if n > 20:
            typer.echo(f"    ...and {n - 20} more")
    elif sf:
        typer.echo(
            f"warning: {len(sf)} card(s) not covered by loose inventory and left "
            f"as shortfalls (--allow-shortfall). Run "
            f"`mm deck compose {result['slug']} --dry-run` to see them.",
            err=True,
        )
    elif result["fully_covered"]:
        typer.echo("  Fully covered — every recipe card pledged from loose inventory.")


@deck_app.command("product-coverage")
@deck_app.command("trueup")  # back-compat alias for muscle memory
def deck_product_coverage_cmd(
    target: str = typer.Argument(
        None, help="Set code/family or product-name substring to scope to. "
        "Omit for --from-unattributed (default).",
    ),
    from_unattributed: bool = typer.Option(
        False, "--from-unattributed",
        help="(default when no target/--all) Only sets with unattributed-backfill copies.",
    ),
    all_sets: bool = typer.Option(
        False, "--all", help="Every set you own loose cards from (full sweep).",
    ),
    apply: bool = typer.Option(
        False, "--apply", help="Write: impute the covered products as acquisition "
        "events (default is a read-only report).",
    ),
    pick: str = typer.Option(
        "", "--pick", help="Comma-separated fileNames to claim from the conflict list.",
    ),
    refute: str = typer.Option(
        "", "--refute",
        help="Comma-separated fileNames you did NOT buy — dropped from candidates so "
        "they're never imputed (their cards stay available for other products). "
        "Review the OWNED list first, then refute any erroneous one.",
    ),
    sld_partial_threshold: float = typer.Option(
        0.9, "--sld-partial-threshold",
        help="Flag Secret Lair drops with at least this fraction of CNs owned as near-complete.",
    ),
    json_out: bool = typer.Option(False, "--json", help="Emit the result dict as JSON."),
):
    """Product-coverage: impute which deterministic-content PRODUCTS (precon /
    jumpstart / scene box / card pool / complete Secret Lair drop) your loose
    cards came from — a product-level view of what you've bought and what to buy.

    Coverage is measured against the UNATTRIBUTED-BACKFILL ledger balance (owned
    minus what's already attributed to products you own), so ONE physical copy
    backs at most ONE product (a card already accounted for can't be double-
    claimed). Overlap cases self-correct: an LTR jumpstart whose Mountains are all
    attributed to your LTR starter kit shows 0 balance → not claimable, until you
    actually buy it and add its cards.

    A product is claimed only on FULL coverage from the balance. Products that
    contend for a shared copy are REPORTED (not auto-resolved) — resolve with
    ``--pick <fileName>``. Read-only by default; ``--apply`` registers each
    covered product as a ``deconstructed`` deck row (fixing precon unit counts,
    no inventory double-count) AND records the product-grain acquisition as a
    ``precon`` ingest event linked (by ingest_id) to the exact card copies it
    moves out of the unattributed bucket — completing the star schema.
    """
    from . import trueup as tp
    mode = "all" if all_sets else ("target" if target else "from-unattributed")
    picks = [s.strip() for s in pick.split(",") if s.strip()]
    refute_set = {s.strip() for s in refute.split(",") if s.strip()}
    tp.run(mode=mode, target=target, apply=apply, picks=picks,
           sld_threshold=sld_partial_threshold, json_out=json_out, refute=refute_set)


@deck_app.command("decompose")
def deck_decompose_cmd(
    slug: str = typer.Argument(..., help="Deck slug to physically disassemble; recipe survives."),
):
    """Unpledge every card assigned to a deck — the recipe stays intact.

    Under V5 this is a pure ``deck_assignments`` delete: inventory qty is
    unchanged, ``deck_cards`` (the recipe) is unchanged, only the
    "which physical copies are currently pledged" join table shrinks. Use
    ``mm deck delete <slug>`` if you also want to drop the composition.
    """
    try:
        result = decks_mod.deck_unassign_batch(slug, "all")
    except LookupError as e:
        typer.echo(f"error: {e}", err=True); raise typer.Exit(2)
    if result["unassigned_rows"] == 0:
        typer.echo(f"Deck {slug!r} had no assignments to unpledge.")
    else:
        typer.echo(
            f"Deck {slug!r} decomposed: {result['unassigned_rows']} rows "
            f"({result['unassigned_qty']} card-qty) unpledged. Recipe preserved."
        )


@deck_app.command("assign")
def deck_assign_cmd(
    slug: str = typer.Argument(..., help="Deck slug to assign inventory to."),
    from_composition: bool = typer.Option(
        True, "--from-composition/--no-from-composition",
        help="Assign the entire recipe in one shot (default). --no-from-composition reserved for future partial-assign paths.",
    ),
    foil_first: bool = typer.Option(False, "--foil-first"),
    allow_shortfall: bool = typer.Option(False, "--allow-shortfall"),
):
    """Alias for ``mm deck compose`` today. Reserved for a future partial-
    assign flow (e.g. accepting a piped card block for one-by-one binding).
    """
    if not from_composition:
        typer.echo(
            "error: --no-from-composition is reserved for a future partial-assign flow; "
            "for now use `mm deck compose <slug>` (or omit the flag).",
            err=True,
        )
        raise typer.Exit(2)
    # Delegate to compose (same underlying primitive).
    ctx = typer.Context.current if hasattr(typer.Context, "current") else None
    del ctx
    return deck_compose_cmd(
        slug=slug, foil_first=foil_first, allow_shortfall=allow_shortfall, dry_run=False,
    )


@deck_app.command("unassign")
def deck_unassign_cmd(
    slug: str = typer.Argument(..., help="Deck slug to unassign from."),
    all_flag: bool = typer.Option(
        True, "--all/--no-all",
        help="Unassign every row (default). --no-all reserved for future partial paths.",
    ),
):
    """Alias for ``mm deck decompose`` today; reserved for future partial paths."""
    if not all_flag:
        typer.echo(
            "error: --no-all reserved for a future partial-unassign flow. "
            "For now use `mm deck decompose <slug>`.",
            err=True,
        )
        raise typer.Exit(2)
    return deck_decompose_cmd(slug=slug)


@deck_app.command("free")
def deck_free_cmd(
    slug: str = typer.Argument(..., help="Deck slug to plan a compose against."),
    foil_first: bool = typer.Option(False, "--foil-first"),
):
    """Preview what ``mm deck compose <slug>`` would do — shortfalls, 'either'
    resolutions — without writing. Alias for ``mm deck compose <slug> --dry-run``.
    """
    return deck_compose_cmd(
        slug=slug, foil_first=foil_first, allow_shortfall=False, dry_run=True,
    )


# ---------- query (V2 selectors) ----------

# Artifact output paths come from util.output_dir(<type>, <category>) — the one
# home for the output/ tree (replaced the old flat QUERIES_DIR = Path("queries")).


# _selector_slug merged into _slug (identical implementation) — use _slug.


def _materialize_or_die(selector: str):
    try:
        return sel_mod.materialize_or_raise(selector)
    except sel_mod.SelectorInputError as e:
        typer.echo(e.message, err=True); raise typer.Exit(e.exit_code)


def _validate_chase(chase: str | None) -> str:
    """Reject an unknown ``--chase`` mode with exit 2. Shared by the two query
    commands that expose the flag (missing-set + card-diff) so both emit the
    same message; `missing.missing_printings` keeps its own ValueError as the
    library-boundary guard. ``None`` (flag omitted) resolves to the user's
    "What counts" preference; returns the mode to use."""
    from . import collection_prefs, missing as missing_mod
    if chase is None:
        return collection_prefs.get().chase_in_lists
    if chase not in missing_mod.CHASE_MODES:
        typer.echo(f"error: --chase must be one of {missing_mod.CHASE_MODES}, got {chase!r}", err=True)
        raise typer.Exit(2)
    return chase


def _row_unit_price(r: sel_mod.MaterializedRow) -> float | None:
    if r.finish == "foil":
        return r.card.get("prices_usd_foil")
    return r.card.get("prices_usd")


def _row_line_value(r: sel_mod.MaterializedRow) -> float | None:
    from . import jumpstart as jumpstart_mod
    return jumpstart_mod.row_value(r)


def _row_display_name(r: sel_mod.MaterializedRow) -> str:
    flavor = r.card.get("flavor_name")
    name = r.card.get("name") or ""
    return f"{flavor} / {name}" if flavor else name


_RARITY_RANK = {"mythic": 0, "rare": 1, "uncommon": 2, "common": 3,
                "special": 4, "bonus": 5}
_VALID_SORTS = ("default", "value-desc", "value-asc", "rarity")


def _apply_sort(rows: list[sel_mod.MaterializedRow], sort_key: str) -> list[sel_mod.MaterializedRow]:
    """Apply a named sort to materialized rows, with deterministic tie-breaking.

    'default' is a no-op — the materializer already sorts by (set, cn, finish).
    'value-desc' / 'value-asc' use line value. Unpriced rows always sink to
    the BOTTOM (regardless of direction) — None is informationally similar to
    'unknown' rather than 'cheapest', so surfacing it at the top of value-asc
    would mislead someone scanning for low-hanging fruit. 'rarity' orders
    mythic > rare > uncommon > common > special > bonus. All sorts break ties
    on (set, cn, finish).
    """
    if sort_key == "default":
        return rows
    if sort_key not in _VALID_SORTS:
        typer.echo(f"error: --sort must be one of {_VALID_SORTS}, got {sort_key!r}", err=True)
        raise typer.Exit(2)

    def tie(r: sel_mod.MaterializedRow):
        return (r.card.get("set") or "", r.card.get("collector_number") or "", r.finish)

    if sort_key == "value-desc":
        # Unpriced rows go to the bottom: priority bit 1 for unpriced, 0 for priced.
        return sorted(rows, key=lambda r: (
            0 if _row_line_value(r) is not None else 1,
            -(_row_line_value(r) or 0.0),
            tie(r),
        ))
    if sort_key == "value-asc":
        # Same priority bit so unpriced rows stay at the bottom in asc too.
        return sorted(rows, key=lambda r: (
            0 if _row_line_value(r) is not None else 1,
            _row_line_value(r) if _row_line_value(r) is not None else 0.0,
            tie(r),
        ))
    if sort_key == "rarity":
        return sorted(rows, key=lambda r: (_RARITY_RANK.get((r.card.get("rarity") or "").lower(), 99), tie(r)))
    return rows


@query_app.command("show")
def query_show_cmd(
    selector: str = typer.Argument(..., help="V2 selector, e.g. 'inventory' or 'set:sld missing rarity=mythic'"),
    first: int = typer.Option(None, "--first", help="Cap displayed rows (total count still printed)."),
    sort: str = typer.Option("default", "--sort",
        help="Sort order: default (set,cn,finish) | value-desc | value-asc | rarity."),
    json_out: bool = typer.Option(False, "--json"),
):
    """Show rows matching a selector."""
    rows = _materialize_or_die(selector)
    rows = _apply_sort(rows, sort)
    if json_out:
        out = [
            {
                "scryfall_id": r.scryfall_id,
                "set": r.card.get("set"),
                "collector_number": r.card.get("collector_number"),
                "name": r.card.get("name"),
                "flavor_name": r.card.get("flavor_name"),
                "rarity": r.card.get("rarity"),
                "finish": r.finish,
                "quantity": r.quantity,
                "unit_price": _row_unit_price(r),
                "line_value": _row_line_value(r),
            }
            for r in rows
        ]
        json.dump(out, sys.stdout, indent=2); sys.stdout.write("\n")
        return
    typer.echo(f"# selector: {selector}", err=True)
    typer.echo(f"# rows: {len(rows)}", err=True)
    if not rows:
        raise typer.Exit(1)
    capped = rows[:first] if first else rows
    typer.echo(f"{'qty':>4} {'finish':>7} {'set':>6} {'cn':>6} {'rarity':>9}  name (usd / line)")
    for r in capped:
        unit = _row_unit_price(r); line = _row_line_value(r)
        usd = f"${unit:.2f}" if unit is not None else "—"
        line_s = f"${line:.2f}" if line is not None else "—"
        typer.echo(f"{r.quantity:>4} {r.finish:>7} {r.card.get('set',''):>6} "
                   f"{r.card.get('collector_number',''):>6} {(r.card.get('rarity') or ''):>9}  "
                   f"{_row_display_name(r)} ({usd} / {line_s})")
    if first and len(rows) > first:
        typer.echo(f"# truncated to first {first}; total {len(rows)}", err=True)


@query_app.command("value")
def query_value_cmd(
    selector: str = typer.Argument(...),
    json_out: bool = typer.Option(False, "--json"),
):
    """Total USD value of a selector's rows."""
    rows = _materialize_or_die(selector)
    total = 0.0
    missing = []
    priced_rows: list[tuple[float, sel_mod.MaterializedRow]] = []
    for r in rows:
        line = _row_line_value(r)
        if line is None and r.quantity > 0:
            missing.append((_row_display_name(r), r.card.get("set"), r.card.get("collector_number"), r.finish))
        else:
            total += line or 0.0
            if line is not None:
                priced_rows.append((line, r))
    priced_rows.sort(key=lambda t: t[0], reverse=True)
    top_5 = [
        {"name": _row_display_name(r), "set": r.card.get("set"),
         "cn": r.card.get("collector_number"), "finish": r.finish, "line_value": v}
        for v, r in priced_rows[:5]
    ]
    if json_out:
        json.dump({"selector": selector, "total": total, "rows": len(rows),
                   "missing_price": [{"name": n, "set": s, "cn": c, "finish": f}
                                     for n, s, c, f in missing],
                   "top_5": top_5}, sys.stdout, indent=2)
        sys.stdout.write("\n")
        return
    typer.echo(f"Selector {selector!r}: ${total:.2f} across {len(rows)} rows")
    if missing:
        typer.echo(f"  ({len(missing)} rows have no USD price)")
    if top_5:
        typer.echo("Top 5 by line value:")
        for t in top_5:
            typer.echo(f"  ${t['line_value']:.2f}  {t['name']} ({(t['set'] or '').upper()}) {t['cn']} [{t['finish']}]")


@query_app.command("top")
def query_top_cmd(
    n: int = typer.Argument(10, help="Show top-N rows by line value."),
):
    """Top-N inventory rows by line value (shorthand for `mm query show inventory` sorted)."""
    rows = _materialize_or_die("inventory")
    priced = [(r, _row_line_value(r)) for r in rows]
    priced = [(r, v) for r, v in priced if v is not None]
    priced.sort(key=lambda t: t[1], reverse=True)
    capped = priced[:n]
    typer.echo(f"Top {len(capped)} inventory rows by line value:")
    for r, line in capped:
        typer.echo(f"  ${line:.2f}  {_row_display_name(r)} "
                   f"({(r.card.get('set') or '').upper()}) {r.card.get('collector_number')} "
                   f"[{r.finish}] qty={r.quantity}")


@query_app.command("total")
def query_total_cmd():
    """Shorthand for `mm query value inventory`."""
    query_value_cmd(selector="inventory", json_out=False)


@query_app.command("multiples")
def query_multiples_cmd():
    """Inventory rows with quantity > 1, ordered by qty desc."""
    rows = _materialize_or_die("inventory qty>=2")
    rows.sort(key=lambda r: r.quantity, reverse=True)
    if not rows:
        typer.echo("(no multiples in inventory)"); return
    typer.echo(f"{'qty':>4} {'finish':>7} {'set':>6} {'cn':>6}  name")
    for r in rows:
        typer.echo(f"{r.quantity:>4} {r.finish:>7} {(r.card.get('set') or ''):>6} "
                   f"{r.card.get('collector_number',''):>6}  {_row_display_name(r)}")


@query_app.command("stats")
def query_stats_cmd(
    json_out: bool = typer.Option(False, "--json"),
):
    """Inventory rollup: totals, by-rarity, by-set, by-finish."""
    rows = _materialize_or_die("inventory")
    total = 0.0
    by_rarity: dict[str, dict] = {}
    by_set: dict[str, dict] = {}
    by_finish: dict[str, dict] = {}
    for r in rows:
        line = _row_line_value(r) or 0.0
        total += line
        rar = (r.card.get("rarity") or "unknown").lower()
        st = (r.card.get("set") or "unknown").lower()
        bucket = by_rarity.setdefault(rar, {"rows": 0, "qty": 0, "value": 0.0})
        bucket["rows"] += 1; bucket["qty"] += r.quantity; bucket["value"] += line
        bucket = by_set.setdefault(st, {"rows": 0, "qty": 0, "value": 0.0})
        bucket["rows"] += 1; bucket["qty"] += r.quantity; bucket["value"] += line
        bucket = by_finish.setdefault(r.finish, {"rows": 0, "qty": 0, "value": 0.0})
        bucket["rows"] += 1; bucket["qty"] += r.quantity; bucket["value"] += line
    out = {"total": total, "rows": len(rows),
           "qty": sum(r.quantity for r in rows),
           "by_rarity": by_rarity, "by_set": by_set, "by_finish": by_finish}
    if json_out:
        json.dump(out, sys.stdout, indent=2); sys.stdout.write("\n"); return
    typer.echo(f"Total: ${total:.2f} / {out['qty']} cards / {len(rows)} rows")
    typer.echo("\nBy rarity:")
    for rar, b in sorted(by_rarity.items()):
        typer.echo(f"  {rar:10} rows={b['rows']:>4} qty={b['qty']:>4} value=${b['value']:.2f}")
    typer.echo("\nBy set:")
    for st, b in sorted(by_set.items()):
        typer.echo(f"  {st.upper():10} rows={b['rows']:>4} qty={b['qty']:>4} value=${b['value']:.2f}")
    typer.echo("\nBy finish:")
    for fin, b in sorted(by_finish.items()):
        typer.echo(f"  {fin:10} rows={b['rows']:>4} qty={b['qty']:>4} value=${b['value']:.2f}")


@query_app.command("url")
def query_url_cmd(
    selector: str = typer.Argument(...),
    chunk_size: int = typer.Option(20, "--chunk-size",
                                   help="Cards per Scryfall search URL chunk (default 20; Scryfall web UI caps at 20 nested OR conditions)."),
    mode: str = typer.Option("oracle", "--mode",
                             help="'oracle' = !\"<name>\" form, dedupe by oracle name (good for shopping by name). "
                                  "'prints' = (set:CODE cn:\"CN\") form with unique=prints, one entry per printing "
                                  "(good for set-completion / 'which exact printing am I missing')."),
    sort: str = typer.Option("default", "--sort",
                             help="Sort order applied before chunking. default (set,cn,finish) | value-desc | value-asc | rarity. "
                                  "Use value-asc with --mode prints for cheapest-first set-completion URLs."),
):
    """Synthesize Scryfall search URLs for the result of a selector.

    Two modes:

    \b
    - oracle (default): emits `!"<oracle name>"` ORed terms, deduped by oracle
      name. Multiple finishes / printings of the same card collapse to one URL
      term. Best for shopping by name (let Scryfall show every printing so you
      can pick the cheapest).
    - prints: emits `(set:CODE cn:"CN")` ORed terms, one per distinct printing
      from the selector results, with `unique=prints&order=usd&dir=asc` appended
      to the URL so Scryfall returns each printing as a separate result sorted
      cheapest-first. Best for set-completion / "which exact printing am I
      missing" workflows. Honors `cn:"..."` quoting so hyphenated CNs (PMEI
      2025-13) and A-prefix variants (FIN A-248) work correctly.

    URLs are chunked at --chunk-size (default 20). Scryfall's web UI caps OR'd
    queries at 20 nested conditions; chunks larger than 20 will fail in the
    browser even if the API accepts them.
    """
    rows = _materialize_or_die(selector)
    rows = _apply_sort(rows, sort)
    if not rows:
        typer.echo("(selector matched 0 rows)"); raise typer.Exit(1)

    if mode not in ("oracle", "prints"):
        typer.echo(f"error: --mode must be 'oracle' or 'prints', got {mode!r}", err=True)
        raise typer.Exit(2)

    if mode == "oracle":
        # Dedupe by oracle name — multiple finishes / printings of the same card
        # collapse to one URL term.
        names: list[str] = []
        seen: set[str] = set()
        for r in rows:
            nm = r.card.get("name")
            if nm and nm not in seen:
                seen.add(nm); names.append(nm)
        chunks = [names[i:i+chunk_size] for i in range(0, len(names), chunk_size)]
        typer.echo(f"{len(names)} distinct cards → {len(chunks)} URL(s) (mode=oracle)")
        for i, chunk in enumerate(chunks, start=1):
            terms = " or ".join(f'!"{nm}"' for nm in chunk)
            url = scryfall_urls_mod.scryfall_search_url(terms)
            typer.echo(f"Chunk {i}/{len(chunks)} ({len(chunk)} cards): {url}")
        return

    # mode == "prints"
    # Collapse to one entry per (set, cn) — within a printing, multiple finishes
    # are the same Scryfall card. Preserve sort order from _apply_sort.
    printings = scryfall_urls_mod.dedupe_printings(rows)

    chunks = scryfall_urls_mod.printing_url_chunks(printings, chunk_size=chunk_size)
    typer.echo(f"{len(printings)} distinct printings → {len(chunks)} URL(s) (mode=prints)")
    for uc in chunks:
        typer.echo(f"Chunk {uc.index}/{len(chunks)} ({uc.n} printings): {uc.url}")


def _write_query_xlsx(
    rows: list[sel_mod.MaterializedRow],
    target: Path,
    selector: str,
    slug: str,
    kind: str = "query",
) -> None:
    """Write a list of materialized rows to an XLSX checklist artifact.

    Shared by `mm query xlsx` (kind="query", ad-hoc selector results) and
    `mm query missing-set` (kind="missing", canonical missing-checklist
    output). The `kind` field is recorded in the hidden `_meta` sheet so
    consumers can distinguish missing checklists from ad-hoc query results
    or from `mm set master-list`'s inventory checklists (which are written
    by a separate function in sets.py with `kind: "inventory"`).

    Columns: set, collector_number, name, mana_cost, rarity, finish, qty,
    unit_usd, line_value. The `name` cell is hyperlinked to the card's Scryfall page
    (same convention as the inventory checklist) so the user can click
    through to the printing without copying a UUID. Hidden _meta sheet
    records the originating selector and timestamp.
    """
    headers = ["set", "collector_number", "name", "mana_cost", "rarity", "finish",
               "qty", "unit_usd", "line_value"]
    cell_rows = []
    uris: list[str | None] = []
    for r in rows:
        cell_rows.append([
            r.card.get("set"), r.card.get("collector_number"),
            _row_display_name(r), util.fmt_mana_cost(r.card.get("mana_cost")),
            r.card.get("rarity"), r.finish,
            r.quantity, _row_unit_price(r), _row_line_value(r),
        ])
        uris.append(r.card.get("scryfall_uri"))
    results = exports.xlsx.SheetSpec(
        title="results", headers=headers, rows=cell_rows,
        widths={1: 6, 2: 8, 3: 48, 4: 10, 5: 10, 6: 8, 7: 5, 8: 9, 9: 11},
        money_cols=(8, 9), text_cols=(2,),
        # name cell (col 3) hyperlinks to the printing's Scryfall page.
        hyperlinks={3: lambda _row, i: uris[i]},
    )
    meta = exports.xlsx.meta_sheet([
        ("kind", kind), ("selector", selector), ("slug", slug),
        ("generated_at", datetime.now().isoformat(timespec="seconds")),
        ("row_count", str(len(rows))),
    ])
    exports.xlsx.write_workbook(target, [results, meta])


@query_app.command("xlsx")
def query_xlsx_cmd(
    selector: str = typer.Argument(...),
    name: str = typer.Option(None, "--name", help="Override the slug for the filename."),
    out: Path = typer.Option(None, "--out", help="Override the full output path."),
    sort: str = typer.Option("default", "--sort",
        help="Sort order: default (set,cn,finish) | value-desc | value-asc | rarity."),
):
    """Write the selector's rows to an output/query/reports/<slug>-<timestamp>.xlsx artifact.

    The XLSX has columns: set, collector_number, name, rarity, finish, qty,
    unit_usd, line_value. A hidden _meta sheet records the selector verbatim.
    Empty result still writes a file (with headers + empty body) and warns.
    """
    rows = _materialize_or_die(selector)
    rows = _apply_sort(rows, sort)
    slug = name or _slug(selector)
    ts = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    target = out if out else util.output_dir("query", "reports") / f"{slug}-{ts}.xlsx"
    _write_query_xlsx(rows, target, selector, slug)
    if not rows:
        typer.echo(f"warning: selector matched 0 rows; wrote empty file {target}", err=True)
    typer.echo(f"wrote {target} ({len(rows)} rows)")


@query_app.command("missing-set")
def query_missing_set_cmd(
    code: str = typer.Argument(
        ...,
        help="Anchor set code (e.g. 'fin', 'avatar', 'tmnt'). Resolves +related family automatically.",
    ),
    chunk_size: int = typer.Option(
        20, "--chunk-size",
        help="Cards per Scryfall URL chunk (default 20; matches Scryfall web UI's nested-conditions cap).",
    ),
    treatment_class: str = typer.Option(
        "preferred", "--treatment-class",
        help="Treatment class for the alt sub-selector. Default 'preferred' (collectible-alt minus "
             "datestamped-with-sibling and family-configured fancy-foil dupes). "
             "Pass 'collectible-alt' to skip the dupe filtering, 'alt' to also include pure-ff, "
             "'any-alt' to also include ext.",
    ),
    chase: str | None = typer.Option(
        None, "--chase",
        help="Grey/chase-tier handling (premium-art showcase/foil tiers configured as "
             "tier='chase' per family): 'exclude' (dropped, today's behavior), "
             "'include' (normal missing list PLUS the chase prints), or 'only' (ONLY the "
             "chase prints). Default: Settings → What counts (exclude until changed).",
    ),
):
    """Canonical "what am I missing from set <CODE>?" workflow.

    Materializes the union of three sub-selectors (rare-regular, mythic-regular,
    treatment-class) printing-level, then emits:

    \b
    1. Scryfall printing-specific URL chunks (markdown table → STDOUT for chat).
       Sorted cheapest-first; uses (set:CODE cn:"CN") form with unique=prints
       and order=usd&dir=asc so each URL renders the EXACT missing printings.
    2. XLSX checklist (set-grouped, sorted by CN within each set) → output/missing-set/checklists/.
    3. ManaPool bulk-add .txt (flat list, *F* foil markers per line) → output/missing-set/buy-lists/.
    4. TCGplayer Mass Entry .txt (flat list, no per-line foil marker — user runs
       TCGplayer's cart optimizer to select foil/nonfoil per row) → output/missing-set/buy-lists/.

    The chat output is always just the URL table + file:// link lines so the
    user can click to open the artifacts. The bulk-add files are NEVER rendered
    inline — the user explicitly wants them as files only, and they must be
    paste-ready (no comments, headers, or fences) since portals don't tolerate
    extra characters.

    When --treatment-class=preferred (default), the rare/mythic regular-treatment
    sub-selectors are ALSO post-filtered to drop datestamped reprints that have
    a non-stamped sibling at the same treatment in the family. This catches
    e.g. PFIN's prerelease-stamped versions of FIN cards that are otherwise
    visually identical.

    New families with no FAMILY_DUPE_FOIL_PROMO_TYPES config will fail with a
    clear error from the selector layer. Either configure the family or pass
    --treatment-class collectible-alt to opt into the looser pre-`preferred`
    behavior.

    Set-agnostic: works for FIN today, Avatar/TMNT/etc. tomorrow with the same
    invocation, once each new family is configured.
    """
    import re as _re
    import json as _json

    from . import missing as missing_mod

    code_l = code.lower()

    chase = _validate_chase(chase)

    # 1. Materialize the printing-level union of the missing-set sub-selectors.
    # Shared with scripts/manapool_cart_check.py via magic_manager.missing.
    try:
        rows_union = missing_mod.missing_printings(code_l, treatment_class, chase=chase)
    except sel_mod.SelectorParseError as e:
        typer.echo(f"error: invalid selector: {e}", err=True); raise typer.Exit(2)
    except LookupError as e:
        typer.echo(f"error: {e}", err=True); raise typer.Exit(2)

    if not rows_union:
        typer.echo(f"# No missing printings found for set:{code_l}+related (full collection? wrong code?).")
        raise typer.Exit(0)

    # 2. Cheapest-first ordering for the Scryfall URL chunks.
    rows_by_value = sorted(rows_union, key=lambda r: (
        0 if _row_line_value(r) is not None else 1,
        _row_line_value(r) or 0.0,
        r.card.get("set") or "", util.cn_sort_key(r.card.get("collector_number")),
    ))
    url_chunks = scryfall_urls_mod.printing_url_chunks(
        [(r.card.get("set"), r.card.get("collector_number")) for r in rows_by_value],
        chunk_size=chunk_size,
        prices=[_row_line_value(r) for r in rows_by_value],
    )

    # 3. Build the XLSX checklist artifact (grouped by set, sorted by CN within each).
    rows_for_xlsx = sorted(rows_union, key=lambda r: (
        r.card.get("set") or "",
        util.cn_sort_key(r.card.get("collector_number")),
        r.finish,
    ))
    ts = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    # Suffix non-default chase modes into every filename so include/only runs
    # don't overwrite (or get mistaken for) the default checklist/buy-lists.
    chase_sfx = "" if chase == "exclude" else f"-chase-{chase}"
    xlsx_path = util.output_dir("missing-set", "checklists") / f"missing-{code_l}{chase_sfx}-checklist-{ts}.xlsx"
    if chase == "only":
        union_selector_repr = (
            f"set:{code_l}+related missing [chase-tier only] "
            f"(tier='chase' unobtainable rules, art-aware inclusion)"
        )
    else:
        _subs = missing_mod.sub_selectors(code_l, treatment_class)
        union_selector_repr = (
            # The regular-treatment sub-selectors (the "What counts" rarities);
            # with the default preference this is today's three-part header.
            " ∪ ".join(f"({sel})" for slug, sel in _subs if slug in missing_mod.REGULAR_SLUGS)
            + "  [printing-level union]"
            + ("  + chase-tier prints" if chase == "include" else "")
        )
    _write_query_xlsx(
        rows_for_xlsx, xlsx_path, union_selector_repr,
        f"missing-{code_l}-checklist", kind="missing",
    )

    # 4. Build the bulk-add artifacts.
    #    All three are plain text — no headings, no comments, no fences. Pasting
    #    into a portal's mass-entry box must succeed without any pre-edit.
    #    Order rows by (set, cn, finish) within each file for predictability.
    rows_for_bulk = sorted(rows_union, key=lambda r: (
        r.card.get("set") or "",
        util.cn_sort_key(r.card.get("collector_number")),
        r.finish,
    ))
    total_value = sum((_row_line_value(r) or 0.0) for r in rows_union)

    _buylists = util.output_dir("missing-set", "buy-lists")
    # ManaPool: single flat list, *F* foil markers preserved per-line.
    mp_path = _buylists / f"missing-{code_l}{chase_sfx}-manapool-{ts}.txt"
    mp_path.write_text(exports.build("manapool", rows_for_bulk), encoding="utf-8")

    # TCGplayer: single flat list. Foil/nonfoil isn't marked per-line — the
    # user runs TCGplayer's cart optimizer afterward to pick finish per row.
    tcg_path = _buylists / f"missing-{code_l}{chase_sfx}-tcgplayer-{ts}.txt"
    tcg_path.write_text(exports.build("tcgplayer", rows_for_bulk), encoding="utf-8")

    # 5. Emit chat output: URL table + file:// links. Nothing else.
    _chase_label = {
        "exclude": "",
        "include": " · chase-tier included",
        "only": " · chase-tier ONLY",
    }[chase]
    typer.echo(f"# Missing from set:{code_l}+related — {len(rows_union)} distinct printings · ${total_value:,.2f}{_chase_label}")
    typer.echo(f"")
    typer.echo(f"## Scryfall URLs ({len(url_chunks)} chunks, cheapest first)")
    typer.echo(f"")
    for line in scryfall_urls_mod.render_chunk_table(url_chunks):
        typer.echo(line)
    typer.echo(f"")
    typer.echo(f"📋 Checklist (xlsx): [{xlsx_path}](file://{xlsx_path.resolve()})")
    typer.echo(f"🛒 ManaPool bulk-add ({len(rows_for_bulk)} rows): [{mp_path}](file://{mp_path.resolve()})")
    typer.echo(f"🛒 TCGplayer Mass Entry ({len(rows_for_bulk)} rows): [{tcg_path}](file://{tcg_path.resolve()})")


@query_app.command("card-diff")
def query_card_diff_cmd(
    code: str = typer.Argument(
        None,
        help="Family anchor/member code. Omit for a collection-wide chart.",
    ),
    pool: str = typer.Option(
        "all", "--pool",
        help="Which pool(s) to show: printing|functional|variant-chase|all.",
    ),
    chunk_size: int = typer.Option(
        20, "--chunk-size",
        help="Printings per Scryfall URL chunk (default 20; matches Scryfall web UI's nested-conditions cap).",
    ),
    refresh: bool = typer.Option(
        False, "--refresh",
        help="Sync stale (>7d) referenced sets before pricing. Default: local-first "
             "(fast, uses local prices as-is; stale sets are just noted on stderr).",
    ),
    chase: str | None = typer.Option(
        None, "--chase",
        help="Grey/chase-tier handling (tier='chase' premium-art rules): 'exclude', "
             "'include' (chase prints also feed the pools — e.g. the "
             "variant-chase pool for cards you own), or 'only' (chase prints only). "
             "Default: Settings → What counts (exclude until changed).",
    ),
):
    """Three-pool "diff vs collection" report for a family (or every owned
    family at once).

    \b
    - printing: missing_printings — every art/frame variant not owned.
    - functional: functional_missing — mechanically-unique cards (by oracle_id)
      owned in ZERO printings.
    - variant-chase: variant_chase_printings — printing-missing rows whose
      card you ALREADY own (borderless/alt-art/fancy-foil chase).

    No CODE → a collection-wide chart (one row per owned+configured family):
    counts/$ only, no URLs — use the single-family mode below to drill into a
    specific family's Scryfall shopping URLs.

    WITH a CODE → a single-family report: for each requested pool (--pool,
    default all three), a header + a chunked Scryfall-URL table (sorted
    cheapest-first), matching `mm query missing-set`'s table shape.

    Prices are LOCAL-FIRST (read from the local `cards` table, not re-fetched
    live) — pass --refresh to sync stale (>7d) referenced sets first.
    """
    from . import card_diff as card_diff_mod

    valid_pools = ("printing", "functional", "variant-chase")
    if pool not in ("all", *valid_pools):
        typer.echo(f"error: --pool must be one of all|{'|'.join(valid_pools)}, got {pool!r}", err=True)
        raise typer.Exit(2)
    pools = list(valid_pools) if pool == "all" else [pool]

    chase = _validate_chase(chase)

    stale_codes: list[str] = []
    log = lambda m: typer.echo(m, err=True)  # noqa: E731

    if code is None:
        diffs = card_diff_mod.collection_diff(refresh=refresh, warn=stale_codes.extend, log=log, chase=chase)
        if not diffs:
            typer.echo("## Collection card-diff\n\nNo owned families yet.")
            raise typer.Exit(0)
        typer.echo(f"## Collection card-diff · {len(diffs)} families")
        typer.echo(f"")
        typer.echo(f"| Family | Collection $ | Missing printing (n·$) | Missing functional (n·$) | Variant-chase (n·$) |")
        typer.echo(f"|---|---:|---|---|---|")
        tot_owned = 0.0
        tot_p_n = tot_f_n = tot_v_n = 0
        tot_p_usd = tot_f_usd = tot_v_usd = 0.0
        for d in diffs:
            typer.echo(
                f"| {d.code} — {d.name} | {util.fmt_usd(d.owned_usd)} | "
                f"{d.printing.count}p · {util.fmt_usd(d.printing.usd)} | "
                f"{d.functional.count}c · {util.fmt_usd(d.functional.usd)} | "
                f"{d.variant_chase.count}p · {util.fmt_usd(d.variant_chase.usd)} |"
            )
            tot_owned += d.owned_usd
            tot_p_n += d.printing.count; tot_p_usd += d.printing.usd
            tot_f_n += d.functional.count; tot_f_usd += d.functional.usd
            tot_v_n += d.variant_chase.count; tot_v_usd += d.variant_chase.usd
        typer.echo(
            f"| **Total** | **{util.fmt_usd(tot_owned)}** | "
            f"**{tot_p_n}p · {util.fmt_usd(tot_p_usd)}** | "
            f"**{tot_f_n}c · {util.fmt_usd(tot_f_usd)}** | "
            f"**{tot_v_n}p · {util.fmt_usd(tot_v_usd)}** |"
        )
        msg = sets_mod.stale_warning(stale_codes)
        if msg:
            typer.echo(msg, err=True)
        return

    fd = card_diff_mod.family_diff(code, refresh=refresh, warn=stale_codes.extend, log=log, chase=chase)
    if fd is None:
        typer.echo(f"error: {code!r} is not a resolvable/configured family (unknown code, or no "
                    f"missing-set rules — see FAMILY_DUPE_FOIL_PROMO_TYPES).", err=True)
        raise typer.Exit(2)

    typer.echo(f"# Card diff: {fd.code} — {fd.name}")
    typer.echo(f"")
    typer.echo(f"Owned: {fd.owned_prints} printings / {fd.owned_qty} cards · {util.fmt_usd(fd.owned_usd)}")

    def _echo_url_table(header: str, printings: list, prices: list, note: str | None = None) -> None:
        """Emit a `## header` + chunked Scryfall-URL table for already-extracted,
        already-sorted (set, cn) printings with parallel per-printing prices.
        The single table renderer behind every pool — printing/variant-chase feed
        it from MaterializedRows, functional from FunctionalMissingCards.
        `note`, if given, is a one-line markdown aside echoed right under the
        header (e.g. functional cards omitted for lack of a resolvable printing)."""
        typer.echo(f"\n## {header}")
        if note:
            typer.echo(f"\n{note}")
        if not printings:
            typer.echo("\n(none)")
            return
        typer.echo(f"")
        chunks = scryfall_urls_mod.printing_url_chunks(
            printings, chunk_size=chunk_size, prices=prices,
        )
        for line in scryfall_urls_mod.render_chunk_table(chunks):
            typer.echo(line)

    def _echo_printing_pool(rows, label: str) -> None:
        """Printing / variant-chase pool: sort rows cheapest-first (same key as
        missing-set), then render via the shared table."""
        rows_by_value = sorted(rows, key=lambda r: (
            0 if _row_line_value(r) is not None else 1,
            _row_line_value(r) or 0.0,
            r.card.get("set") or "", util.cn_sort_key(r.card.get("collector_number")),
        ))
        total = sum((_row_line_value(r) or 0.0) for r in rows_by_value)
        _echo_url_table(
            f"{label} — {len(rows_by_value)} prints · {util.fmt_usd(total)}",
            [(r.card.get("set"), r.card.get("collector_number")) for r in rows_by_value],
            [_row_line_value(r) for r in rows_by_value],
        )

    if "printing" in pools:
        _echo_printing_pool(fd.printing.rows, "Missing printing")

    if "functional" in pools:
        # Functional cards carry their cheapest in-family printing (set_code +
        # family_cn + family_usd); sort cheapest-first and feed the same table.
        cards_by_value = sorted(fd.functional.rows, key=lambda c: (
            0 if c.family_usd is not None else 1,
            c.family_usd or 0.0,
            c.set_code or "", util.cn_sort_key(c.family_cn),
        ))
        resolvable = [c for c in cards_by_value if c.set_code and c.family_cn]
        omitted = fd.functional.count - len(resolvable)
        _echo_url_table(
            f"Missing functional — {fd.functional.count} cards · {util.fmt_usd(fd.functional.usd)}",
            [(c.set_code, c.family_cn) for c in resolvable],
            [c.family_usd for c in resolvable],
            note=(
                f"_{len(resolvable)} of {fd.functional.count} have a resolvable printing; "
                f"{omitted} card(s) omitted from the table._"
            ) if omitted else None,
        )

    if "variant-chase" in pools:
        _echo_printing_pool(fd.variant_chase.rows, "Variant-chase")

    msg = sets_mod.stale_warning(stale_codes)
    if msg:
        typer.echo(msg, err=True)


@query_app.command("missing-jumpstart")
def query_missing_jumpstart_cmd(
    code: str = typer.Argument(
        ...,
        help="Jumpstart set code (e.g. 'j25', 'msh', 'tle'). Must publish "
             "Jumpstart variants in MTGJSON.",
    ),
):
    """Buy list for the Jumpstart packs you don't own from a set.

    A pack is "missing" when you have no ``pack:<theme>-<code>`` deck for it
    (i.e. you never opened/ingested it). For every such pack this emits the
    full singles list — gameplay cards plus the pack's front/title card — as
    three combined artifacts under ``output/missing-jumpstart/``: an XLSX checklist, a ManaPool
    bulk-add ``.txt``, and a TCGplayer Mass Entry ``.txt``.

    Contents are NOT deduped across packs and NOT reduced by cards you already
    own — it lists each un-owned pack's full contents. (A future workflow will
    shrink the list by building packs from free inventory.)
    """
    code_l = code.lower()

    # Sync the family (gameplay scryfall_ids) + front cards, mirroring
    # jumpstart-list / jumpstart-pack.
    try:
        _r, codes = _resolve_codes(code, include_kinds=[], only=[])
    except (LookupError, typer.BadParameter) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    sets_mod.sync(codes)
    front_cards_mod.sync_front_cards(code_l)

    variants = mtgjson_mod.jumpstart_variants(code_l)
    if not variants:
        typer.echo(
            f"error: no Jumpstart variants found for set {code!r}. "
            f"Check `mm mtgjson decks --set {code_l}` for available decks.",
            err=True,
        )
        raise typer.Exit(2)

    # Un-owned packs (no deck row for the version, built or broken down) with
    # their full contents + front card — the jumpstart engine's whole-pack list.
    from . import jumpstart as jumpstart_mod
    res = jumpstart_mod.missing_packs(code_l)
    missing_variants = [v for v, _ in res.packs]
    if not missing_variants:
        typer.echo(
            f"# You own all {len(variants)} Jumpstart pack(s) for set:{code_l}. Nothing missing."
        )
        raise typer.Exit(0)
    all_rows = [r for _, rows in res.packs for r in rows]
    pack_summaries = [
        (v.get("name") or v.get("fileName") or "?", len(rows),
         sum((_row_line_value(r) or 0.0) for r in rows))
        for v, rows in res.packs
    ]
    total_skipped = res.skipped

    if not all_rows:
        typer.echo(
            f"# {len(missing_variants)} missing pack(s) for set:{code_l}, but no cards "
            f"resolved locally (sync issue?).",
            err=True,
        )
        raise typer.Exit(2)

    ts = datetime.now().strftime("%Y-%m-%d-%H%M%S")

    # Artifacts are named `missing-jumpstart-<code>-*` so they never collide
    # with `query missing-set`'s `missing-<code>-*` files.
    rows_for_xlsx = sorted(all_rows, key=lambda r: (
        r.card.get("set") or "",
        util.cn_sort_key(r.card.get("collector_number")),
        r.finish,
    ))
    xlsx_path = (util.output_dir("missing-jumpstart", "checklists")
                 / f"missing-jumpstart-{code_l}-checklist-{ts}.xlsx")
    _write_query_xlsx(
        rows_for_xlsx, xlsx_path,
        f"jumpstart-missing:{code_l} ({len(missing_variants)} un-owned packs)",
        f"missing-jumpstart-{code_l}-checklist", kind="missing",
    )

    _buylists = util.output_dir("missing-jumpstart", "buy-lists")
    mp_path = _buylists / f"missing-jumpstart-{code_l}-manapool-{ts}.txt"
    mp_path.write_text(exports.build("manapool", rows_for_xlsx), encoding="utf-8")

    tcg_path = _buylists / f"missing-jumpstart-{code_l}-tcgplayer-{ts}.txt"
    tcg_path.write_text(exports.build("tcgplayer", rows_for_xlsx), encoding="utf-8")

    total_value = sum((_row_line_value(r) or 0.0) for r in all_rows)
    typer.echo(
        f"# Missing Jumpstart packs for set:{code_l} — "
        f"{len(missing_variants)} of {len(variants)} packs · "
        f"{len(all_rows)} card-rows · ${total_value:,.2f}"
    )
    typer.echo("")
    typer.echo("| Pack | Cards | Value |")
    typer.echo("|---|---:|---:|")
    for theme, n_cards, usd in pack_summaries:
        typer.echo(f"| {theme} | {n_cards} | ${usd:,.2f} |")
    typer.echo("")
    if total_skipped:
        typer.echo(f"> ⚠️ {total_skipped} card(s) not found locally, skipped.")
        typer.echo("")
    typer.echo(f"📋 Checklist (xlsx): [{xlsx_path}](file://{xlsx_path.resolve()})")
    typer.echo(f"🛒 ManaPool bulk-add ({len(rows_for_xlsx)} rows): [{mp_path}](file://{mp_path.resolve()})")
    typer.echo(f"🛒 TCGplayer Mass Entry ({len(rows_for_xlsx)} rows): [{tcg_path}](file://{tcg_path.resolve()})")


# ---------- ad-hoc scryfall query ----------

def _scryfall_art_cmd(rest: list[str], *, cards: str | None, deck: str | None,
                      owned: bool, first: int) -> None:
    """`mm scryfall art <tag> [--cards …|--deck <slug>] [--owned]` — thin relay
    over magic_manager.scryfall_art.printings_with_art."""
    from . import scryfall_art

    ref = " ".join(rest).strip()
    if not ref:
        typer.echo("usage: mm scryfall art <tag> [--cards \"A,B\" | --deck <slug>] [--owned]", err=True)
        raise typer.Exit(2)
    if cards and deck:
        typer.echo("error: --cards and --deck are mutually exclusive", err=True)
        raise typer.Exit(2)
    oracle_ids: set[str] | None = None
    with db.connect() as conn:
        if cards:
            oracle_ids = set()
            for name in (n.strip() for n in cards.split(",") if n.strip()):
                r = conn.execute("SELECT oracle_id FROM cards WHERE name = ? COLLATE NOCASE "
                                 "AND oracle_id IS NOT NULL LIMIT 1", (name,)).fetchone()
                if not r:
                    typer.echo(f"error: {name!r} not in the local cards table", err=True)
                    raise typer.Exit(1)
                oracle_ids.add(r[0])
        elif deck:
            sids = [r.scryfall_id for r in decks_mod.deck_show(deck)]
            oracle_ids = {r[0] for i in range(0, len(sids), 900) for r in conn.execute(
                "SELECT oracle_id FROM cards WHERE oracle_id IS NOT NULL AND scryfall_id IN "
                f"({','.join('?' * len(sids[i:i + 900]))})", sids[i:i + 900])}
        try:
            rows = scryfall_art.printings_with_art(ref, oracle_ids=oracle_ids,
                                                   owned_only=owned, conn=conn)
        except LookupError as e:
            hits = scryfall_art.art_tag_search(ref, 5, conn=conn)
            typer.echo(f"error: {e}" + (f" — did you mean: {', '.join(h['slug'] for h in hits)}?" if hits else ""),
                       err=True)
            raise typer.Exit(1)
    typer.echo(f"{len(rows)} printing(s) with {ref!r} art" + (" (owned)" if owned else ""))
    for r in rows[:first]:
        typer.echo(f"{r['set_code']:<6} {r['collector_number']:<6} {r['name'][:34]:<34} "
                   f"{(r['weight'] or '-'):<11} own={r['owned']}  {', '.join(r['tags'])[:40]}")
    if len(rows) > first:
        typer.echo(f"… {len(rows) - first} more (raise --first)")


def _scryfall_tags_cmd(action: str, rest: list[str], *, refresh: bool, kind: str = "all") -> None:
    """`mm scryfall tags sync|show` — thin relay over magic_manager.scryfall_tags."""
    from . import scryfall_tags
    from .scryfall import ScryfallError

    if action == "sync":
        if kind not in ("all", *scryfall_tags.KINDS):
            typer.echo(f"error: --kind must be one of all, {', '.join(scryfall_tags.KINDS)}", err=True)
            raise typer.Exit(2)
        kinds = tuple(scryfall_tags.KINDS) if kind == "all" else (kind,)
        try:
            results = scryfall_tags.sync_kinds(
                kinds, refresh=refresh, progress=lambda m: typer.echo(m, err=True))
        except ScryfallError as e:
            typer.echo(f"error: {e}", err=True)
            raise typer.Exit(2)
        for name, res in results.items():
            state = "already current" if res.skipped else "synced"
            typer.echo(f"Scryfall {name} tags {state}: {res.tags} tags · {res.taggings} taggings "
                       f"· {res.source} (published {res.updated_at or '?'})")
        return

    name = " ".join(rest).strip()
    if not name:
        typer.echo("usage: mm scryfall tags show <card name>", err=True)
        raise typer.Exit(2)
    with db.connect() as conn:
        row = conn.execute(
            "SELECT oracle_id, name FROM cards WHERE name = ? COLLATE NOCASE "
            "AND oracle_id IS NOT NULL LIMIT 1", (name,)).fetchone()
    if not row:
        typer.echo(f"error: {name!r} not in the local cards table", err=True)
        raise typer.Exit(1)
    summ = scryfall_tags.card_summaries([row[0]]).get(row[0])
    tags = scryfall_tags.tags_for_oracles([row[0]]).get(row[0], [])
    typer.echo(f"{row[1]}")
    typer.echo(f"  functions: {', '.join(summ.functions) if summ and summ.functions else '—'}")
    typer.echo(f"  preview:   {', '.join(t.label for t in summ.tags) if summ else '—'}")
    typer.echo(f"  all tags ({len(tags)}): {', '.join(t.slug for t in tags) or '—'}")



@app.command("scryfall")
def scryfall_cmd(
    query_parts: list[str] = typer.Argument(
        ..., metavar="QUERY",
        help="Scryfall search query (any syntax the API accepts). "
             "`mm scryfall tags sync [--refresh]` refreshes the local Tagger cache; "
             "`mm scryfall tags show <card>` lists a card's functions + tags; "
             "`mm scryfall art <tag> [--cards …|--deck …] [--owned]` lists printings with that art."),
    refresh: bool = typer.Option(False, "--refresh",
                                 help="(tags sync only) re-check Scryfall's bulk listing and rewrite."),
    kind: str = typer.Option("all", "--kind", help="(tags sync only) oracle | art | all."),
    cards: str = typer.Option(None, "--cards", help="(art only) comma-separated card names to restrict to."),
    deck: str = typer.Option(None, "--deck", help="(art only) restrict to this deck slug's cards."),
    owned: bool = typer.Option(False, "--owned", help="(art only) only printings you own."),
    first: int = typer.Option(20, "--first", help="Show at most N results."),
    json_out: bool = typer.Option(False, "--json", help="Emit raw Scryfall JSON instead of the table."),
    fields: str = typer.Option(
        "set,collector_number,name,treatment,rarity",
        "--fields",
        help="Comma-separated columns. Available: set,collector_number,name,rarity,"
             "treatment,full_art,border_color,frame_effects,promo_types,security_stamp,"
             "prices_usd,prices_usd_foil,scryfall_uri",
    ),
):
    """Run an ad-hoc Scryfall search and pretty-print the results.

    Avoids the shell-quoting trap of writing one-shot Python at the prompt.
    Uses the rate-limited wrapper (``scryfall.sh``) under the hood, so
    multi-page queries paginate cleanly. Card-name apostrophes are passed
    through without escaping issues.

    Each row's computed treatment string (per ``treatments.compute_treatment``)
    is included by default, so distinct printings of the same card
    (e.g. Cloud, Ex-SOLDIER variants) are immediately visually distinguishable.
    """
    if query_parts and query_parts[0] == "tags" and len(query_parts) >= 2 \
            and query_parts[1] in ("sync", "show"):
        _scryfall_tags_cmd(query_parts[1], query_parts[2:], refresh=refresh, kind=kind)
        return
    if query_parts and query_parts[0] == "art" and len(query_parts) >= 2:
        _scryfall_art_cmd(query_parts[1:], cards=cards, deck=deck, owned=owned, first=first)
        return
    query = " ".join(query_parts)

    from .scryfall import search as sf_search
    from .treatments import compute_treatment

    cols = [c.strip().lower() for c in fields.split(",") if c.strip()]
    rows: list[dict] = []
    try:
        for i, c in enumerate(sf_search(query, unique="prints")):
            if i >= first:
                break
            rows.append(c)
    except Exception as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)

    if not rows:
        typer.echo(f"(no results for {query!r})", err=True)
        raise typer.Exit(1)

    if json_out:
        json.dump(rows, sys.stdout, indent=2, default=str)
        sys.stdout.write("\n")
        return

    def get(c: dict, col: str):
        if col == "treatment":
            return compute_treatment(c) or "—"
        if col == "frame_effects":
            return ",".join(c.get("frame_effects") or []) or "—"
        if col == "promo_types":
            return ",".join(c.get("promo_types") or []) or "—"
        if col == "prices_usd":
            return (c.get("prices") or {}).get("usd") or "—"
        if col == "prices_usd_foil":
            return (c.get("prices") or {}).get("usd_foil") or "—"
        if col == "scryfall_uri":
            return c.get("scryfall_uri") or "—"
        if col == "full_art":
            return "yes" if c.get("full_art") else "no"
        v = c.get(col, "—")
        return v if v not in (None, "") else "—"

    # Compute column widths for a tight table.
    widths = {col: max(len(col), max(len(str(get(r, col))) for r in rows)) for col in cols}
    header = "  ".join(col.ljust(widths[col]) for col in cols)
    typer.echo(header)
    typer.echo("  ".join("-" * widths[col] for col in cols))
    for r in rows:
        typer.echo("  ".join(str(get(r, col)).ljust(widths[col]) for col in cols))
    typer.echo("", err=True)
    typer.echo(f"# {len(rows)} result(s) for {query!r}", err=True)


# ---------- mtgjson (precon decks + set data) ----------

@mtgjson_app.command("meta")
def mtgjson_meta(
    json_out: bool = typer.Option(False, "--json", help="Emit raw JSON."),
):
    """Show MTGJSON's current build date and version."""
    from . import mtgjson as mj
    m = mj.meta()
    if json_out:
        json.dump(m, sys.stdout, indent=2)
        sys.stdout.write("\n")
        return
    typer.echo(f"date:    {m.get('date')}")
    typer.echo(f"version: {m.get('version')}")


@mtgjson_app.command("set")
def mtgjson_set(
    set_code: str = typer.Argument(..., help="Set code, e.g. fic, FIC."),
    json_out: bool = typer.Option(False, "--json", help="Emit raw set JSON."),
):
    """Pretty-print MTGJSON's per-set summary."""
    from . import mtgjson as mj
    s = mj.set_file(set_code)
    if json_out:
        json.dump(s, sys.stdout, indent=2, default=str)
        sys.stdout.write("\n")
        return
    typer.echo(f"name:           {s.get('name')}")
    typer.echo(f"code:           {s.get('code')}")
    typer.echo(f"type:           {s.get('type')}")
    typer.echo(f"releaseDate:    {s.get('releaseDate')}")
    typer.echo(f"totalSetSize:   {s.get('totalSetSize')}")
    typer.echo(f"baseSetSize:    {s.get('baseSetSize')}")
    cards = s.get("cards") or []
    tokens = s.get("tokens") or []
    decks = s.get("decks") or []
    typer.echo(f"cards:          {len(cards)}")
    typer.echo(f"tokens:         {len(tokens)}")
    typer.echo(f"decks (inline): {len(decks)}")


@mtgjson_app.command("decks")
def mtgjson_decks(
    set_code: str = typer.Option(None, "--set", help="Filter to one set code."),
    first: int = typer.Option(50, "--first", help="Show at most N rows."),
    json_out: bool = typer.Option(False, "--json", help="Emit raw DeckList JSON."),
):
    """List decks (filterable by set code) from MTGJSON's DeckList.json."""
    from . import mtgjson as mj
    rows = mj.deck_list(set_code=set_code)
    if json_out:
        json.dump(rows, sys.stdout, indent=2, default=str)
        sys.stdout.write("\n")
        return
    if not rows:
        typer.echo(f"(no decks{f' for set {set_code.upper()}' if set_code else ''})", err=True)
        raise typer.Exit(1)
    rows = rows[:first]
    cols = ("code", "fileName", "name", "type", "releaseDate")
    widths = {c: max(len(c), max(len(str(r.get(c) or "")) for r in rows)) for c in cols}
    typer.echo("  ".join(c.ljust(widths[c]) for c in cols))
    typer.echo("  ".join("-" * widths[c] for c in cols))
    for r in rows:
        typer.echo("  ".join(str(r.get(c) or "—").ljust(widths[c]) for c in cols))


@mtgjson_app.command("deck")
def mtgjson_deck(
    file_name: str = typer.Argument(..., help="MTGJSON deck fileName, e.g. CounterBlitzFinalFantasyX_FIC."),
    json_out: bool = typer.Option(False, "--json", help="Emit raw deck JSON."),
    show: int = typer.Option(10, "--show", help="Show at most N cards per board in summary view."),
):
    """Pretty-print one MTGJSON deck file (commander, mainBoard, sideBoard)."""
    from . import mtgjson as mj
    d = mj.deck(file_name)
    if json_out:
        json.dump(d, sys.stdout, indent=2, default=str)
        sys.stdout.write("\n")
        return
    typer.echo(f"name:        {d.get('name')}")
    typer.echo(f"code:        {d.get('code')}")
    typer.echo(f"type:        {d.get('type')}")
    typer.echo(f"releaseDate: {d.get('releaseDate')}")

    def emit(board: str):
        cards = d.get(board) or []
        if not cards:
            return
        typer.echo(f"\n{board} ({len(cards)} {'entry' if len(cards) == 1 else 'entries'}):")
        for c in cards[:show]:
            finish = "foil" if c.get("isFoil") else "nonfoil"
            sid = (c.get("identifiers") or {}).get("scryfallId", "—")
            typer.echo(
                f"  {c.get('count', 1):>2}x  ({c.get('setCode')}) {str(c.get('number')):>5}  "
                f"{(c.get('name') or '')[:40]:40}  {finish:7}  scryfall:{sid}"
            )
        if len(cards) > show:
            typer.echo(f"  … {len(cards) - show} more")

    emit("commander")
    emit("mainBoard")
    emit("sideBoard")
    emit("tokens")


@mtgjson_app.command("refresh")
def mtgjson_refresh(
    resource_path: str = typer.Argument(..., help="Resource path, e.g. FIC.json or DeckList.json."),
):
    """Delete the cached copy of ``resource_path`` so the next fetch re-downloads."""
    from . import mtgjson as mj
    mj.refresh(resource_path)
    typer.echo(f"refreshed: {resource_path}")


@mtgjson_app.command("check-stale")
def mtgjson_check_stale(
    resource_path: str = typer.Argument(..., help="Resource path, e.g. FIC.json or DeckList.json."),
):
    """Compare cached SHA-256 to MTGJSON's published .sha256 sidecar.

    Exits 0 if fresh, 1 if stale, 2 if not cached.
    """
    from . import mtgjson as mj
    try:
        stale = mj.is_stale(resource_path)
    except mj.MtgJsonError as e:
        typer.echo(f"absent ({e})", err=True)
        raise typer.Exit(2)
    if stale:
        typer.echo("stale")
        raise typer.Exit(1)
    typer.echo("fresh")


# ---------- db (snapshots, restore, integrity) ----------

@db_app.command("snapshot")
def db_snapshot_cmd(
    label: str = typer.Option(None, "--label", help="Suffix appended to the backup filename."),
):
    """Take a timestamped snapshot of the active DB next to the live file."""
    backup = db.snapshot(label=label)
    typer.echo(str(backup))


@db_app.command("snapshots")
def db_snapshots_cmd():
    """List local DB snapshots (newest first)."""
    snaps = db.list_snapshots()
    if not snaps:
        typer.echo("(no snapshots)", err=True)
        raise typer.Exit(0)
    for p in snaps:
        st = p.stat()
        size_mb = db.snapshot_size(p) / (1024 * 1024)
        when = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
        typer.echo(f"{when}  {size_mb:>6.2f} MB  {p}")


@db_app.command("prune")
def db_prune_cmd(
    keep: int = typer.Option(3, "--keep", min=1, help="How many of the newest snapshots to keep."),
    apply: bool = typer.Option(False, "--apply", help="Delete them (default: list only)."),
):
    """Delete old whole-DB snapshots in db/bak, keeping the newest --keep."""
    doomed, freed = db.prune_snapshots(keep=keep, apply=apply)
    for p in doomed:
        typer.echo(f"{'deleted' if apply else 'would delete'}  {p.name}")
    typer.echo(f"{'freed' if apply else 'would free'} {freed / (1024 ** 3):.2f} GB across {len(doomed)} snapshot(s)"
               + ("" if apply else " — re-run with --apply"))


@db_app.command("undo")
def db_undo_cmd(
    take: bool = typer.Option(False, "--take", help="Overwrite the restore point with your data now."),
    restore: bool = typer.Option(False, "--restore", help="Swap your data with the restore point."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Don't ask before restoring."),
):
    """The one restore point of your data (what the web app's Undo uses)."""
    from . import undo as undo_mod
    if take:
        undo_mod.take("manual (mm db undo --take)")
    info = undo_mod.info()
    if info is None:
        typer.echo("(no restore point yet — one is taken before the first change of each web session, or with --take)")
        raise typer.Exit(0)
    ch = info["changes"]
    typer.echo(f"restore point: {info['taken_at']} ({info['reason']})")
    typer.echo("restoring would change: " + (", ".join(f"{k} {v:+d}" for k, v in ch.items() if v) or "nothing"))
    if info["details"]:
        typer.echo("rows that differ: " + ", ".join(f"{d['label']} {d['rows']}" for d in info["details"]))
    if restore:
        if not yes and not interactive.confirm("Swap your data with this restore point?", flag="--yes"):
            typer.echo("not restored", err=True)
            raise typer.Exit(1)
        try:
            undo_mod.restore()
        except undo_mod.UndoError as e:
            typer.echo(str(e), err=True)
            raise typer.Exit(1)
        typer.echo("restored — run `mm db undo --restore` again to swap back")


@db_app.command("restore")
def db_restore_cmd(
    backup_path: Path = typer.Argument(..., help="Path to a snapshot file."),
):
    """Restore the active DB from a snapshot. Renames the current live DB to <live>.replaced-<ts>."""
    replaced = db.restore(backup_path)
    if replaced is not None:
        typer.echo(f"prior live DB moved to: {replaced}", err=True)
    typer.echo(f"restored from: {backup_path}")


@db_app.command("integrity")
def db_integrity_cmd():
    """Run PRAGMA integrity_check on the live DB (both files in the split layout). Exits non-zero if not 'ok'."""
    lay = db.layout()
    files = [db.db_path()] if lay.kind == "single" else [lay.catalog, lay.path]
    bad = False
    for f in files:
        result = db._check_integrity(f)
        typer.echo(result if lay.kind == "single" else f"{f}: {result}")
        bad = bad or result != "ok"
    if bad:
        raise typer.Exit(1)


@db_app.command("split")
def db_split_cmd(
    to: Path = typer.Option(..., "--to", help="Data dir to write catalog.db + users/<user>.db into."),
    user: str = typer.Option("owner", "--user", help="Name of the user file (users/<user>.db)."),
    force: bool = typer.Option(False, "--force", help="Replace existing target files."),
    as_json: bool = typer.Option(False, "--json", help="Print the report as JSON."),
):
    """Split the single DB into catalog.db + users/<user>.db (verified; the source is never changed).

    Source = the configured single file (MAGIC_MANAGER_DB, else db/magic_manager.db).
    Exit 0 = written and verified; 1 = failed (the copy didn't verify, or an error such as a
    full disk; temp files removed); 2 = refused (wrong version, targets exist, …; nothing written).
    """
    import sqlite3
    from . import split as split_mod
    say = None if as_json else (lambda m: typer.echo(m, err=True))
    try:
        report = split_mod.split(db.db_path(), to, user, force=force, progress=say)
        code = 0
    except split_mod.SplitRefused as e:
        typer.echo(f"refused: {e}", err=True)
        raise typer.Exit(2)
    except split_mod.SplitFailed as e:
        report, code = e.report, 1
    except (OSError, sqlite3.Error) as e:
        msg = f"{type(e).__name__}: {e}"
        typer.echo(json.dumps({"ok": False, "error": msg}) if as_json else f"error: {msg}", err=not as_json)
        raise typer.Exit(1)
    if as_json:
        typer.echo(json.dumps(report.to_dict(), indent=2))
    else:
        typer.echo(split_mod.format_report(report))
    raise typer.Exit(code)


@db_app.command("unlock")
def db_unlock_cmd(
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the confirmation prompt."),
):
    """Clear stale -wal/-shm sidecar files left by a run that died mid-write.

    Automates the ``rm -rf db/*.db-wal`` hand-fix. GUARDED: refuses if the DB is
    currently locked by a live process (a busy PRAGMA probe), so it can't corrupt
    an active write. Only removes the sidecars when the DB opens cleanly.
    """
    p = db.db_path()
    wal = p.with_name(p.name + "-wal")
    shm = p.with_name(p.name + "-shm")
    present = [f for f in (wal, shm) if f.exists()]
    if not present:
        typer.echo("No -wal/-shm sidecars present; nothing to unlock.")
        return

    # Guard: if another process holds the lock, a quick write probe raises
    # "database is locked" — refuse rather than risk clobbering a live write.
    import sqlite3
    try:
        probe = sqlite3.connect(str(p), timeout=0.5)
        probe.execute("BEGIN IMMEDIATE")
        probe.rollback()
        probe.close()
    except sqlite3.OperationalError as e:
        typer.echo(f"error: DB appears locked by another process ({e}); "
                   f"not touching sidecars.", err=True)
        raise typer.Exit(1)

    typer.echo("Stale sidecars to remove:")
    for f in present:
        typer.echo(f"  {f.name}")
    if not yes and not interactive.confirm("Remove them?", flag="--yes"):
        typer.echo("nothing removed", err=True)
        raise typer.Exit(1)
    # Checkpoint first so any durable WAL content folds into the main DB, then
    # the sidecars are safe to drop.
    with db.connect() as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    for f in present:
        if f.exists():
            f.unlink()
    typer.echo(f"Removed {len(present)} sidecar file(s).")


@audit_app.command("deck-inventory")
def audit_deck_inventory_cmd(
    fix: bool = typer.Option(False, "--fix", help="Delete orphan (empty) decks found."),
):
    """Report DB consistency issues between decks and inventory; ``--fix`` repairs
    the safe ones.

    Detects:
      - **orphan decks** — deck rows whose CURRENT version has zero
        ``deck_cards`` (e.g. an interrupted import before the atomicity fix).
        ``--fix`` deletes these (cascades to versions + stray rows) — automates
        the manual ``deck delete`` recovery.
      - **version-integrity** — decks with a NULL ``current_version_id`` or not
        exactly one ``is_current`` version (an SCD-2 invariant violation;
        report-only).
      - **over-assignment** — printings whose ``deck_assignments`` total exceeds
        the owned inventory quantity (report-only; never auto-changed).
      - **built decks short of their recipe** — ``built`` decks whose pledges
        don't cover the playable recipe, with how much free inventory could top
        up via ``mm deck compose`` (report-only; doesn't change the exit code).
    """
    with db.connect() as conn:
        # Orphan = the deck's CURRENT version (V18: deck_cards hangs off
        # deck_version_id) has no cards. LEFT JOIN on the current-version pointer.
        orphans = conn.execute(
            """
            SELECT d.slug, d.name
            FROM decks d
            LEFT JOIN deck_cards dc ON dc.deck_version_id = d.current_version_id
            WHERE dc.scryfall_id IS NULL
            ORDER BY d.slug
            """
        ).fetchall()
        # Version-integrity: NULL pointer, or a current-version count != 1.
        version_issues = conn.execute(
            """
            SELECT d.slug, d.name, d.current_version_id,
                   (SELECT COUNT(*) FROM deck_versions v
                    WHERE v.deck_id = d.deck_id AND v.is_current = 1) AS n_current
            FROM decks d
            WHERE d.current_version_id IS NULL
               OR (SELECT COUNT(*) FROM deck_versions v
                   WHERE v.deck_id = d.deck_id AND v.is_current = 1) != 1
            ORDER BY d.slug
            """
        ).fetchall()
        over = conn.execute(
            """
            SELECT da.scryfall_id, da.finish,
                   SUM(da.count) AS assigned,
                   COALESCE((SELECT quantity FROM inventory i
                             WHERE i.scryfall_id = da.scryfall_id
                               AND i.finish = da.finish), 0) AS owned
            FROM deck_assignments da
            GROUP BY da.scryfall_id, da.finish
            HAVING assigned > owned
            """
        ).fetchall()

    typer.echo(f"Orphan decks (0 cards): {len(orphans)}")
    for o in orphans:
        typer.echo(f"  {o['slug']}  ({o['name']})")
    typer.echo(f"Version-integrity issues: {len(version_issues)}")
    for v in version_issues:
        detail = ("no current version" if v["current_version_id"] is None
                  else f"{v['n_current']} current versions")
        typer.echo(f"  {v['slug']}  ({v['name']}) — {detail}")
    typer.echo(f"Over-assigned printings (assigned > owned): {len(over)}")
    if over:
        with db.connect() as conn:
            for o in over:
                # Explain WHEN inventory last dropped below the pledged count:
                # the most recent negative ledger delta for this printing, with
                # the method of the event that caused it.
                last_removal = conn.execute(
                    """
                    SELECT ie.at, ie.delta, ev.method, ev.label
                    FROM inventory_events ie
                    JOIN ingest_events ev ON ev.ingest_id = ie.ingest_id
                    WHERE ie.scryfall_id = ? AND ie.finish = ? AND ie.delta < 0
                    ORDER BY ie.at DESC LIMIT 1
                    """,
                    (o["scryfall_id"], o["finish"]),
                ).fetchone()
                typer.echo(
                    f"  {o['scryfall_id']} [{o['finish']}]  "
                    f"assigned {o['assigned']} > owned {o['owned']}"
                )
                if last_removal:
                    typer.echo(
                        f"      last removal: {last_removal['delta']} via "
                        f"{last_removal['method']} ({last_removal['label'] or '—'}) "
                        f"at {last_removal['at']}"
                    )

    short_decks = audit_mod.built_decks_short()
    typer.echo(f"Built decks short of their recipe: {len(short_decks)}")
    for d in short_decks:
        typer.echo(
            f"  {d['slug']}  pledged {d['pledged']} of {d['need']}; free inventory "
            f"covers {d['coverable']} of the {d['short']} missing — "
            f"`uv run mm deck compose {d['slug']}`"
        )

    if fix and orphans:
        for o in orphans:
            decks_mod.deck_delete(o["slug"])
        typer.echo(f"Fixed: deleted {len(orphans)} orphan deck(s).")
    elif orphans and not fix:
        typer.echo("Re-run with --fix to delete the orphan deck(s).")

    if over:
        # Over-assignment is a data-integrity smell but auto-fixing it (which
        # copies to keep?) needs human judgment — report only.
        raise typer.Exit(1)


@audit_app.command("ingest-ledger")
def audit_ingest_ledger_cmd(
    rebuild: bool = typer.Option(
        False, "--rebuild",
        help="Rebuild inventory from the ledger (SUM of deltas) if drift is found.",
    ),
    json_out: bool = typer.Option(False, "--json", help="Emit result as JSON."),
):
    """Prove the invariant ``inventory.quantity == SUM(inventory_events.delta)``.

    The ledger (``inventory_events``) is ground truth; ``inventory`` is a
    materialized cache. This reconciles the two and exits non-zero on any drift
    (so it can be wired into CI / a pre-commit check, like the migration
    rehearsal). ``--rebuild`` deterministically re-derives ``inventory`` from the
    ledger to repair drift.
    """
    from . import ingest as _ingest
    with db.connect() as conn:
        drift = _ingest.reconcile_inventory_ledger(conn)
        rebuilt = None
        if drift and rebuild:
            rebuilt = _ingest.rebuild_inventory_from_ledger(conn)
            drift = _ingest.reconcile_inventory_ledger(conn)  # re-check post-rebuild

    if json_out:
        json.dump({
            "in_sync": not drift,
            "drift_rows": drift,
            "rebuilt": rebuilt,
        }, sys.stdout, indent=2, default=str)
        sys.stdout.write("\n")
    else:
        if not drift:
            typer.echo("ingest-ledger: OK — inventory == SUM(ledger deltas).")
            if rebuilt:
                typer.echo(f"  (rebuilt {rebuilt['rebuilt_rows']} inventory row(s) from the ledger)")
        else:
            typer.echo(f"ingest-ledger: DRIFT — {len(drift)} printing(s) disagree:")
            for d in drift[:20]:
                typer.echo(
                    f"  {d['scryfall_id']} [{d['finish']}]  "
                    f"inventory {d['inventory_qty']} != ledger {d['ledger_qty']}"
                )
            if len(drift) > 20:
                typer.echo(f"  … +{len(drift) - 20} more")
            typer.echo("  Re-run with --rebuild to re-derive inventory from the ledger.")

    if drift:
        raise typer.Exit(1)


@audit_app.command("catalog-refs")
def audit_catalog_refs_cmd(
    json_out: bool = typer.Option(False, "--json", help="Emit result as JSON."),
):
    """List your rows (inventory, ledger, decks, wishlist, earmarks, purchases)
    whose printing is missing from the card catalog; exits 1 when any exist.

    Replaces the foreign keys into ``cards`` that V36 dropped so the catalog
    can live in its own file. Fix: re-sync the printings' sets (``mm set sync``).
    """
    from . import audit as _audit
    found = _audit.catalog_refs()
    bad = [f for f in found if f.rows]
    if json_out:
        json.dump({"ok": not bad, "tables": [
            {"table": f.table, "rows": f.rows, "scryfall_ids": f.scryfall_ids} for f in found
        ]}, sys.stdout, indent=2)
        sys.stdout.write("\n")
    elif not bad:
        typer.echo(f"catalog-refs: OK — every printing in {len(found)} table(s) is in the catalog.")
    else:
        typer.echo(f"catalog-refs: {sum(f.rows for f in bad)} row(s) point at printings missing from the catalog:")
        for f in bad:
            ids = ", ".join(f.scryfall_ids[:5]) + (f" … +{len(f.scryfall_ids) - 5} more" if len(f.scryfall_ids) > 5 else "")
            typer.echo(f"  {f.table}: {f.rows} row(s), {len(f.scryfall_ids)} printing(s): {ids}")
        typer.echo("  Re-sync those printings' sets (uv run mm set sync <code>) to put them back in the catalog.")
    if bad:
        raise typer.Exit(1)


@audit_app.command("provenance")
def audit_provenance_cmd(
    json_out: bool = typer.Option(False, "--json", help="Emit result as JSON."),
):
    """Report inventory provenance from the ledger: per-method copy breakdown
    and the size of the ``unattributed-backfill`` bucket (the honest
    "provenance unknown" residual from the one-off historical backfill).
    """
    with db.connect() as conn:
        by_method = conn.execute(
            """
            SELECT ev.method,
                   COUNT(DISTINCT ev.ingest_id) AS events,
                   COALESCE(SUM(ie.delta), 0) AS net_copies
            FROM ingest_events ev
            LEFT JOIN inventory_events ie ON ie.ingest_id = ev.ingest_id
            GROUP BY ev.method
            ORDER BY net_copies DESC
            """
        ).fetchall()
        total = conn.execute(
            "SELECT COALESCE(SUM(delta), 0) AS s FROM inventory_events"
        ).fetchone()["s"]
        unattributed = conn.execute(
            """
            SELECT COALESCE(SUM(ie.delta), 0) AS s
            FROM inventory_events ie
            JOIN ingest_events ev ON ev.ingest_id = ie.ingest_id
            WHERE ev.method = 'unattributed-backfill'
            """
        ).fetchone()["s"]

    rows = [{"method": r["method"], "events": r["events"],
             "net_copies": r["net_copies"]} for r in by_method]
    pct = (unattributed / total * 100) if total else 0.0

    if json_out:
        json.dump({
            "total_copies": total,
            "unattributed_copies": unattributed,
            "unattributed_pct": round(pct, 2),
            "by_method": rows,
        }, sys.stdout, indent=2, default=str)
        sys.stdout.write("\n")
        return

    typer.echo(f"Inventory provenance ({total} net copies across the ledger):")
    for r in rows:
        typer.echo(f"  {r['method']:<22} {r['net_copies']:>7} copies  "
                   f"({r['events']} event(s))")
    typer.echo(
        f"\nUnattributed (provenance unknown): {unattributed} copies "
        f"({pct:.1f}% of collection)."
    )


# ---------- intake (scan-loop REPL) ----------

@app.command("intake")
def intake_cmd(
    name_or_code: str = typer.Argument(...),
    only: list[str] = typer.Option(None, "--only"),
    include: list[str] = typer.Option(None, "--include"),
):
    """Scan-loop REPL: type ``<set>? <cn> [+N|=N] [f]`` per card, qty updates live.

    Bound to a resolved set family. Writes directly to the V2 ``inventory``
    table — no master-list seeding required (any card synced via
    ``mm set sync`` is fair game). The first set code you type becomes
    sticky; subsequent lines without a set use it. Each entry is a separate
    DB transaction — Ctrl-C is safe.

    Modes per line:
      - bare              → +1 (default)
      - +N                → increment by N
      - =N                → overwrite to exactly N (requires N >= 0)
      - trailing f / foil → this card is foil

    Other commands: u/undo, s <code>/set <code>, ?/help, q/quit.
    """
    interactive.require_terminal(
        "`mm intake` (a scan-loop REPL)",
        alternative="Use `mm inventory add-card 'SET CN [foil] [qty]' …` or pipe a block to `mm inventory import -`.",
    )
    try:
        r, codes = _resolve_codes(
            name_or_code, include_kinds=list(include or []), only=list(only or []),
        )
    except (LookupError, typer.BadParameter) as e:
        typer.echo(f"error: {e}", err=True); raise typer.Exit(2)
    intake_mod.run_repl(r)


# ---------- export ----------

@app.command("export")
def export_cmd(
    target: str = typer.Argument(..., help="moxfield | manapool | tcgplayer | cardkingdom | archidekt | plain | scryfall-json"),
    selector: str = typer.Argument(..., help="V2 selector, e.g. 'inventory', 'set:fca missing', 'wishlist:edh-staples'"),
    out: Path = typer.Option(None, "--out", help="Optional output path; otherwise prints to stdout."),
):
    """Materialize a V2 selector and emit a paste-ready block for the target service."""
    rows = _materialize_or_die(selector)
    if not rows:
        typer.echo(f"(selector matched 0 rows: {selector})", err=True)
        raise typer.Exit(1)
    text = exports.build(target, rows)

    typer.echo(f"# selector: {selector}", err=True)
    typer.echo(f"# target: {target}", err=True)
    typer.echo(f"# rows: {len(rows)}", err=True)
    if target == "tcgplayer":
        typer.echo("# NOTE: TCGplayer Mass Entry format is '1 Card Name [SETCODE] CN'.", err=True)
        typer.echo("#       Foil is set per-batch via the cart UI toggle, not per-line —", err=True)
        typer.echo("#       run twice with finish=nonfoil and finish=foil for a mixed cart.", err=True)
    elif target == "cardkingdom":
        typer.echo("# NOTE: Card Kingdom's Deck Builder takes 'qty name' only — pick each", err=True)
        typer.echo("#       edition/foil in its dropdowns after Find Cards.", err=True)

    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        typer.echo(f"wrote {out}", err=True)
    else:
        typer.echo(text, nl=False)


# ---------- input/ inspection (used by the slash command) ----------

@checklists_app.command("list")
def input_list(
    json_out: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
):
    """List every active inventory checklist in ``input/`` with a summary and
    duplicate-vs-prior-ingest flag.

    The ``/ingest-new-inventory-list`` slash command reads the JSON form of
    this output to drive its per-file conversation. Every file shows up
    even if its hash matches a prior successful ingest — those are flagged
    for the user to triage.
    """
    if not INPUT_DIR.exists():
        if json_out:
            json.dump({"input_dir": str(INPUT_DIR), "files": []}, sys.stdout, indent=2)
            sys.stdout.write("\n")
        else:
            typer.echo(f"(input dir {INPUT_DIR}/ does not exist)")
        return

    # Walk both supported formats. Don't recurse into processed/ — those are
    # immutable archives, not active intake docs. Skip Excel/LibreOffice
    # temp-lock sidecars (``~$<name>.xlsx``, ``.~lock.<name>#``) — they aren't
    # real workbooks; the user just has the file open in Excel.
    files: list[Path] = []
    skipped_lock_files: list[str] = []
    for pattern in ("*.xlsx", "*.md"):
        for p in INPUT_DIR.glob(pattern):
            if not p.is_file():
                continue
            if p.name.startswith("~$") or p.name.startswith(".~lock."):
                skipped_lock_files.append(p.name)
                continue
            files.append(p)
    files = sorted(files)
    if skipped_lock_files and not json_out:
        typer.echo(
            f"(skipped {len(skipped_lock_files)} Excel/LibreOffice lock file(s); "
            f"close the workbook in your editor if you intended to ingest it: "
            f"{', '.join(skipped_lock_files)})",
            err=True,
        )
    out_files: list[dict] = []
    for f in files:
        sha = _file_sha256(f)
        with db.connect() as conn:
            prior = ingest_mod.find_events_by_sha(conn, sha)
        prior_success = next((p for p in prior if p["status"] == "success"), None)
        prior_failed = next((p for p in prior if p["status"] == "failed"), None)
        try:
            summary = sets_mod.summarize_intake_file(f)
        except Exception as e:  # malformed XLSX shouldn't crash the listing
            summary = {"error": repr(e)}
        out_files.append({
            "path": str(f),
            "name": f.name,
            "sha256": sha,
            "size_bytes": f.stat().st_size,
            "summary": summary,
            "duplicate_of_log_id": prior_success["id"] if prior_success else None,
            "prior_success": prior_success,
            "prior_failed": prior_failed,
        })

    if json_out:
        json.dump({"input_dir": str(INPUT_DIR), "files": out_files}, sys.stdout, indent=2, default=str)
        sys.stdout.write("\n")
        return

    if not out_files:
        typer.echo(f"(no XLSX files in {INPUT_DIR}/)"); return
    for f in out_files:
        typer.echo(f"- {f['name']} ({f['size_bytes']} bytes, sha={f['sha256'][:12]}…)")
        s = f["summary"]
        if "error" in s:
            typer.echo(f"    parse error: {s['error']}")
            continue
        if s.get("kind") in ("precon", "jumpstart"):
            # Deck checklist: qty_normal/qty_foil don't apply — report the
            # keep/deconstruct shape instead.
            noun = "packs" if s["kind"] == "jumpstart" else "decks"
            typer.echo(f"    kind={s['kind']} (deck checklist)")
            typer.echo(
                f"    {s['rows_with_qty']}/{s['rows_total']} {noun} filled — "
                f"{s.get('decks_to_construct', 0)} to construct, "
                f"{s.get('loose_copies', 0)} loose copies, "
                f"value=${s['estimated_value']:.2f}"
            )
        else:
            rarity = ",".join(s.get("rarity_filter") or []) or "(none)"
            codes = ",".join(s.get("set_codes") or []) or "(none)"
            typer.echo(
                f"    anchor={s.get('anchor_code') or '?'} "
                f"set_codes={codes} rarity_filter={rarity}"
            )
            typer.echo(
                f"    rows_total={s['rows_total']} "
                f"rows_with_qty={s['rows_with_qty']} "
                f"total_qty={s['total_qty']} "
                f"value=${s['estimated_value']:.2f}"
            )
        if f["duplicate_of_log_id"]:
            ps = f["prior_success"]
            typer.echo(
                f"    ⚠ DUPLICATE: SHA matches log id {ps['id']} ingested at "
                f"{ps['at']} (likely a failed cleanup; pass --force to re-apply)"
            )
        if f["prior_failed"]:
            pf = f["prior_failed"]
            typer.echo(f"    ⚠ previously failed at {pf['at']}: {pf['error']}")


# ---------- earmark ----------

def _resolve_identity(set_code: str, name: str | None, *,
                      collector_number: str | None = None,
                      finish: str = "nonfoil") -> dict:
    """See :func:`earmarks.resolve_identity` (the shared checkpoint)."""
    return earmarks_mod.resolve_identity(set_code, name, collector_number=collector_number, finish=finish)


def _resolve_identity_args(set_code: str, name: str | None, cn: str | None, finish: str) -> dict:
    """CLI-arg guard over ``_resolve_identity``: needs ``--name`` (sealed) or ``--cn`` (single)."""
    if not name and not cn:
        raise ValueError("give --name for a sealed product or --cn for a single")
    return _resolve_identity(set_code, name, collector_number=cn, finish=finish)


@app.command("resolve-product")
def resolve_product_cmd(
    set_code: str = typer.Argument(..., help="Set code (e.g. afc, m15) or 'sld' for a Secret Lair drop."),
    name: str = typer.Option(None, "--name", "-n",
                             help="MTGJSON product name / SLD drop name (or a unique substring); "
                                  "for a single, the card name to cross-check."),
    url: str = typer.Option(None, "--url", "-u", help="Optional storefront URL to echo back (for provenance)."),
    cn: str = typer.Option(None, "--cn", help="Collector number → a SINGLE card printing instead of a sealed product."),
    finish: str = typer.Option("nonfoil", "--finish", help="nonfoil | foil (singles only)."),
):
    """Validate + canonicalize a sealed-product or SLD-drop identity, as JSON.

    The shared deterministic checkpoint for the agent-mediated "storefront URL →
    MTGJSON identity" step (see the resolve-storefront-product shared recipe). The
    agent proposes ``set_code`` + ``--name`` from a store page; this confirms it
    resolves and echoes the canonical identity (plus the URL if given) as JSON for
    feeding into `sealed-value` / batch / `earmark add`. Exits 2 if unresolved."""
    try:
        identity = _resolve_identity_args(set_code, name, cn, finish)
    except (LookupError, ValueError) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    if url:
        identity["url"] = url
        host = earmarks_mod.store_name_from_url(url)
        if host:
            identity["store"] = host
    json.dump(identity, sys.stdout, indent=2)
    sys.stdout.write("\n")


@earmark_app.command("add")
def earmark_add_cmd(
    set_code: str = typer.Argument(..., help="Set code the product belongs to (e.g. c19, acr)."),
    name: str = typer.Option(None, "--name", "-n",
                             help="MTGJSON product name (or a unique substring); for a single, "
                                  "the card name to cross-check."),
    url: str = typer.Option(..., "--url", "-u", help="Storefront product URL."),
    cn: str = typer.Option(None, "--cn", help="Collector number → earmark a SINGLE card printing instead of a sealed product."),
    finish: str = typer.Option("nonfoil", "--finish", help="nonfoil | foil (singles only)."),
    price: float = typer.Option(None, "--price", "-p", help="Store's asking price (snapshot)."),
    currency: str = typer.Option("USD", "--currency", help="Asking-price currency."),
    store: str = typer.Option(None, "--store", help="Store label (default: derived from URL host)."),
    notes: str = typer.Option(None, "--notes", help="Free-text note on this link."),
    json_out: bool = typer.Option(False, "--json", help="Emit the result as JSON."),
):
    """Earmark a sealed product, Secret Lair drop, or single card on a storefront.

    With ``--cn`` (+ ``--finish``) it earmarks a SINGLE printing (set + collector
    number + finish); ``--name`` then cross-checks the card name so a store's
    mislabeled set/CN is refused (exit 2) rather than stored.

    Validates ``name`` through the SAME shared checkpoint as ``mm resolve-product``
    (``_resolve_identity``) — a sealed product for a normal set, a Secret Lair drop
    for ``sld`` — exiting 2 if it doesn't resolve, since every earmark must be
    identity-resolvable for the review to value it. For an SLD drop the finish
    (foil/nonfoil, inferred from the name) is baked into the canonical name +
    ``subtype`` so the two editions collate as distinct rows and the review prices
    the right finish. Then upserts the product + this storefront link. Re-run with a
    different --url to add another store for the same product.
    """
    try:
        identity = _resolve_identity_args(set_code, name, cn, finish)
    except (LookupError, ValueError) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)

    is_single = identity["kind"] == "single"
    canonical_name = identity["name"]
    result = earmarks_mod.earmark_add(
        identity["set_code"], canonical_name, url,
        product_uuid=identity.get("uuid"),
        category=identity.get("category"),
        subtype=identity.get("subtype"),
        release_date=identity.get("release_date"),
        card_count=identity.get("card_count"),
        store_name=store,
        asking_price=price,
        currency=currency,
        link_notes=notes,
        kind="single" if is_single else "sealed",
        scryfall_id=identity.get("scryfall_id"),
        collector_number=identity.get("collector_number"),
        finish=identity.get("finish"),
    )
    if json_out:
        json.dump({**result, "product_name": canonical_name, "set_code": identity["set_code"],
                   "kind": "single" if is_single else "sealed"},
                  sys.stdout, indent=2)
        sys.stdout.write("\n")
        return
    px = f" @ {price:.2f} {currency}" if price is not None else ""
    typer.echo(f"{result['product_action']} product / {result['link_action']} link: "
               f"{canonical_name} ({identity['set_code']}){px}")


@earmark_card_app.command("add")
def earmark_card_add_cmd(
    card: str = typer.Argument(..., help="Card name, or any printing's scryfall_id."),
    set_code: str = typer.Option(None, "--set", help="Preferred printing's set code (with --cn)."),
    cn: str = typer.Option(None, "--cn", help="Preferred printing's collector number (with --set)."),
    foil: bool = typer.Option(False, "--foil", help="Prefer the foil finish (needs --set/--cn)."),
    reason: str = typer.Option(None, "--reason", help="collect | deck"),
    deck: str = typer.Option(None, "--deck", help="Slug of the deck it's earmarked for."),
    note: str = typer.Option(None, "--note", help="A short note."),
    json_out: bool = typer.Option(False, "--json", help="Emit as JSON."),
):
    """Earmark a card, or replace its earmark's details (re-adding sets every field)."""
    from . import card_earmarks

    try:
        sid = None
        if bool(set_code) != bool(cn):
            raise ValueError("a preferred printing needs both --set and --cn")
        if set_code:
            sid = card_earmarks.printing_ref(set_code, cn)
        e = card_earmarks.save(card, printing=sid, finish="foil" if foil else None,
                               reason=reason, deck=deck, note=note)
    except (LookupError, ValueError) as err:
        typer.echo(f"error: {err}", err=True)
        raise typer.Exit(2)
    if json_out:
        json.dump(e.to_json(), sys.stdout, indent=2)
        sys.stdout.write("\n")
        return
    typer.echo(f"Earmarked {e.name}" + (f" ({e.reason})" if e.reason else "") + (f" for {e.deck_slug}" if e.deck_slug else ""))


@earmark_card_app.command("ls")
def earmark_card_ls_cmd(
    reason: str = typer.Option(None, "--reason", help="Only collect | deck."),
    deck: str = typer.Option(None, "--deck", help="Only the cards earmarked for this deck slug."),
    json_out: bool = typer.Option(False, "--json", help="Emit as JSON."),
):
    """List earmarked cards, newest first, with copies owned / free."""
    from . import card_earmarks

    rows = card_earmarks.entries(card_earmarks.listing(reason=reason, deck=deck))
    if json_out:
        json.dump(rows, sys.stdout, indent=2, default=str)
        sys.stdout.write("\n")
        return
    if not rows:
        typer.echo("(no earmarked cards)")
        return
    for r in rows:
        e, p = r["earmark"], r["printing"]
        where = f"{p['set_code'].upper()} #{p['collector_number']}" if p else "—"
        extra = " · ".join(x for x in (e["reason"], e["deck_slug"] and f"deck {e['deck_slug']}", e["note"]) if x)
        typer.echo(f"{e['name']:<36} {where:<12} own {r['owned']} (free {r['free']})" + (f"  {extra}" if extra else ""))


@earmark_card_app.command("rm")
def earmark_card_rm_cmd(card: str = typer.Argument(..., help="Card name, or any printing's scryfall_id.")):
    """Remove a card's earmark."""
    from . import card_earmarks

    try:
        oid = card_earmarks.resolve_card(card)["oracle_id"]
    except LookupError as err:
        typer.echo(f"error: {err}", err=True)
        raise typer.Exit(2)
    typer.echo("Removed." if card_earmarks.remove(oid) else "It wasn't earmarked.")


@earmark_app.command("list")
def earmark_list_cmd(
    json_out: bool = typer.Option(False, "--json", help="Emit as JSON."),
):
    """List earmarked products and single cards and their storefront links (plain text).

    High-level facts + asking-price snapshots only. For live market/intrinsic
    valuation and the deal table, run the ``review-earmarked-products`` skill
    (``scripts/review_earmarks.py``)."""
    products = earmarks_mod.earmark_list()
    if json_out:
        json.dump([
            {
                "set_code": p.set_code, "product_name": p.product_name,
                "kind": p.kind, "collector_number": p.collector_number,
                "finish": p.finish, "scryfall_id": p.scryfall_id,
                "category": p.category, "release_date": p.release_date,
                "best_asking": p.best_asking,
                "links": [
                    {"store_name": l.store_name, "store_url": l.store_url,
                     "asking_price": l.asking_price, "currency": l.currency,
                     "captured_at": l.captured_at}
                    for l in p.links
                ],
            }
            for p in products
        ], sys.stdout, indent=2, default=str)
        sys.stdout.write("\n")
        return
    if not products:
        typer.echo("(no earmarked products)")
        return
    for p in products:
        best = f"${p.best_asking:.2f}" if p.best_asking is not None else "—"
        label = f"single · {p.finish}" if p.kind == "single" else (p.category or "?")
        typer.echo(f"{p.product_name}  ({p.set_code})  [{label}]  best {best}")
        for l in p.links:
            px = f"${l.asking_price:.2f} {l.currency}" if l.asking_price is not None else "—"
            typer.echo(f"    {(l.store_name or '?'):24} {px:>12}  {l.store_url}")


@earmark_app.command("rm-link")
def earmark_rm_link_cmd(
    url: str = typer.Argument(..., help="Storefront URL to remove."),
):
    """Remove one storefront link (the product goes too when it was its last link)."""
    result = earmarks_mod.earmark_remove_link(url)
    if not result["removed"]:
        typer.echo(f"(no earmark link for {url})", err=True)
        raise typer.Exit(2)
    typer.echo(f"removed link: {url}" + (" (last link — product no longer watched)" if result["product_removed"] else ""))


@earmark_app.command("rm-product")
def earmark_rm_product_cmd(
    set_code: str = typer.Argument(..., help="Set code."),
    name: str = typer.Argument(..., help="Exact MTGJSON product name."),
):
    """Remove a product and all its storefront links (cascade)."""
    result = earmarks_mod.earmark_remove_product(set_code, name)
    if not result["removed"]:
        typer.echo(f"(no earmarked product {name!r} in {set_code.lower()})", err=True)
        raise typer.Exit(2)
    typer.echo(f"removed product: {name} ({set_code.lower()})")


# ---------- EDHREC community signal ----------

def _run_edhrec_report(report_args: list[str]) -> None:
    """Relay to scripts/edhrec_report.py — the deterministic single source of
    truth for EDHREC report math + artifacts (thin-wrapper rule). Streams its
    markdown/JSON/XLSX output straight through and mirrors its exit code."""
    import subprocess
    script = Path(__file__).resolve().parent.parent.parent / "scripts" / "edhrec_report.py"
    proc = subprocess.run(["uv", "run", "python", str(script), *report_args])
    raise typer.Exit(proc.returncode)


# ---- mm functions: pure relays to scripts/function_*.py (argparse there is the
# single source of truth for options, so --help and every flag pass straight through)
_PASSTHROUGH = {"allow_extra_args": True, "ignore_unknown_options": True,
                "help_option_names": []}


def _run_function_script(name: str, args: list[str]) -> None:
    import subprocess
    script = Path(__file__).resolve().parents[2] / "scripts" / name
    raise typer.Exit(subprocess.run(["uv", "run", "python", str(script), *args]).returncode)


def _function_relay(sub: str, script: str, help_: str, *, prefix: tuple[str, ...] = ()) -> None:
    @functions_app.command(sub, help=help_, context_settings=_PASSTHROUGH)
    def _cmd(ctx: typer.Context) -> None:
        _run_function_script(script, [*prefix, *ctx.args])


_function_relay("list", "function_search.py", "List the catalog's functions and how many cards each tags.",
                prefix=("--list",))
_function_relay("tag", "function_tag.py", "What a card does: its functions with the matching text.")
_function_relay("search", "function_search.py", "Find cards by function (all, or --any).")
_function_relay("similar", "function_similar.py", "Cards that do the same things as a card.")
_function_relay("commander", "function_commander.py", "Cards of interest for a commander, by function.")
_function_relay("mine", "function_mine.py", "Mine the wording behind a function from the corpus.")
_function_relay("coverage", "function_coverage.py", "Check a family's coverage, golden examples and Scryfall parity.")
_function_relay("drift", "function_drift.py", "Compare today's card data with the baseline: new cards, errata, new wording.")


@contextmanager
def _function_store_errors():
    """Plain messages for `mm functions sync|status`: 2 = catalog, config or
    database setup, 3 = card data, 1 = the database itself."""
    import sqlite3
    from . import card_functions, config, layout
    try:
        yield
    except (card_functions.CatalogError, config.ConfigError, layout.LayoutError) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    except card_functions.SOURCE_ERRORS as e:
        typer.echo(f"error: couldn't read the card data: {e}", err=True)
        raise typer.Exit(card_functions.EXIT_SOURCE)
    except sqlite3.Error as e:
        typer.echo(f"error: the database couldn't be read or written: {e}", err=True)
        raise typer.Exit(1)


@functions_app.command("sync")
def functions_sync_cmd(
    refresh: bool = typer.Option(False, "--refresh", help="Check Scryfall for newer files and rebuild even if nothing changed."),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable result."),
):
    """Store what every card does, and refresh Scryfall's card and art tags with it
    (function groups use both). Whatever is already current is skipped."""
    import json
    from dataclasses import asdict
    from . import card_tag_sync
    with _function_store_errors():
        res = card_tag_sync.sync(refresh=refresh, progress=lambda m: typer.echo(m, err=True))
    if as_json:
        typer.echo(json.dumps(asdict(res)))
        return
    fns = res.functions
    typer.echo(f"Card functions {'already current' if fns.skipped else 'stored'}: "
               f"{fns.cards} cards · {fns.tags} tags · {fns.source}")
    for name, r in res.tags.items():
        typer.echo(f"Scryfall {name} tags {'already current' if r.skipped else 'synced'}: "
                   f"{r.tags} tags · {r.taggings} taggings · {r.source}")


@functions_app.command("status")
def functions_status_cmd(as_json: bool = typer.Option(False, "--json", help="Machine-readable result.")):
    """What the stored tags were built from, and whether the rules changed since."""
    import json
    from dataclasses import asdict
    from . import card_function_store
    with _function_store_errors():
        st = card_function_store.status()
    if as_json:
        typer.echo(json.dumps(asdict(st)))
    elif st.source is None:
        typer.echo("No card functions stored — run `uv run mm functions sync`.")
    else:
        typer.echo(f"{st.cards} cards · {st.tags} tags · {st.source}")
        if not st.rules_current:
            typer.echo("The rules changed since — run `uv run mm functions sync`.")


@edhrec_app.command("commander")
def edhrec_commander_cmd(
    card: str = typer.Argument(..., help="Commander card — name (\"Atraxa, Praetors' Voice\") or printing (\"SET CN\")."),
    top: int = typer.Option(25, "--top", help="Show at most N cards."),
    refresh: bool = typer.Option(False, "--refresh", help="Re-sync sets with stale (>7d) prices before pricing; default is local-first."),
    no_refresh: bool = typer.Option(False, "--no-refresh", hidden=True, help="(deprecated no-op; local-first is the default)"),
):
    """Workflow A: cards with the highest inclusion rate when CARD is the commander.

    Up-levels the printing to its oracle name, fetches EDHREC, and emits a
    markdown table (inclusion %, synergy, type, mana value, lowest USD) plus
    JSON + XLSX artifacts under output/edhrec/reports/.
    """
    args = ["commander", card, "--top", str(top)]
    if refresh:
        args.append("--refresh")
    _run_edhrec_report(args)


@edhrec_app.command("card")
def edhrec_card_cmd(
    card: str = typer.Argument(..., help="Card — name (\"Sol Ring\") or printing (\"SET CN\")."),
    top: int = typer.Option(25, "--top", help="Show at most N commanders."),
    refresh: bool = typer.Option(False, "--refresh", help="Re-sync sets with stale (>7d) prices before pricing; default is local-first."),
    no_refresh: bool = typer.Option(False, "--no-refresh", hidden=True, help="(deprecated no-op; local-first is the default)"),
):
    """Workflow B: the most common commanders that run CARD in the 99."""
    args = ["card", card, "--top", str(top)]
    if refresh:
        args.append("--refresh")
    _run_edhrec_report(args)


@edhrec_app.command("rankings")
def edhrec_rankings_cmd(
    scope: str = typer.Argument(..., help="commanders | cards | salt."),
    timeframe: str = typer.Option("week", "--timeframe", help="week | month | year (ignored for salt)."),
    top: int = typer.Option(50, "--top", help="Show at most N entries."),
    color: str = typer.Option(None, "--color", help="Filter commanders by color identity: "
                              "WUBRG letters ('wu'), a guild/shard/wedge name ('azorius','bant'), "
                              "'mono-red', 'five-color', or 'colorless'."),
    tag: str = typer.Option(None, "--tag", help="Filter commanders by creature type OR theme "
                            "(EDHREC serves both from one namespace): e.g. 'goblins', 'treasure'."),
    set_family: str = typer.Option(None, "--set", help="Filter commanders by set name/code "
                                   "(family-expanded, e.g. 'fin')."),
    refresh: bool = typer.Option(False, "--refresh", help="Re-sync sets with stale (>7d) prices before pricing; default is local-first."),
    no_refresh: bool = typer.Option(False, "--no-refresh", hidden=True, help="(deprecated no-op; local-first is the default)"),
):
    """Workflow C: rankings — top commanders/cards/salt, optionally filtered.

    Filters (--color / --tag / --set) narrow the COMMANDER ranking and are
    mutually exclusive. Colors, tags/creature-types, and sets each map to a
    dedicated EDHREC ranking page.
    """
    if scope not in ("commanders", "cards", "salt"):
        typer.echo(f"error: scope must be commanders|cards|salt, got {scope!r}", err=True)
        raise typer.Exit(2)
    filters = [f for f in (color, tag, set_family) if f]
    if len(filters) > 1:
        typer.echo("error: --color / --tag / --set are mutually exclusive.", err=True)
        raise typer.Exit(2)
    if filters and scope != "commanders":
        typer.echo(f"error: filters apply only to the 'commanders' scope, not {scope!r}.", err=True)
        raise typer.Exit(2)
    args = ["rankings", scope, "--timeframe", timeframe, "--top", str(top)]
    if color:
        args += ["--color", color]
    if tag:
        args += ["--tag", tag]
    if set_family:
        args += ["--set", set_family]
    if refresh:
        args.append("--refresh")
    _run_edhrec_report(args)


@edhrec_app.command("compare")
def edhrec_compare_cmd(
    commander_a: str = typer.Argument(..., help="First commander — name or printing (\"SET CN\")."),
    commander_b: str = typer.Argument(..., help="Second commander — name or printing (\"SET CN\")."),
    top: int = typer.Option(25, "--top", help="Rows per bucket table in the markdown."),
    sort: str = typer.Option("inclusion", "--sort",
                             help="Markdown bucket-table sort axis: inclusion | synergy | trend | delta."),
    refresh: bool = typer.Option(False, "--refresh", help="Re-sync sets with stale (>7d) prices before pricing; default is local-first."),
    no_refresh: bool = typer.Option(False, "--no-refresh", hidden=True, help="(deprecated no-op; local-first is the default)"),
):
    """Workflow D: compare two commanders' recommended-card rankings.

    Reads each commander's full EDHREC recommendation set (synced on demand if
    not cached), partitions the union into A-only / Both / B-only, and emits a
    markdown report (bucket tables + a biggest-disagreement table) plus JSON,
    XLSX, and an image-first filterable HTML gallery under output/edhrec/reports/.
    """
    if sort not in ("inclusion", "synergy", "trend", "delta"):
        typer.echo(f"error: --sort must be inclusion|synergy|trend|delta, got {sort!r}", err=True)
        raise typer.Exit(2)
    args = ["compare", commander_a, commander_b, "--top", str(top), "--sort", sort]
    if refresh:
        args.append("--refresh")
    _run_edhrec_report(args)


@edhrec_app.command("sync")
def edhrec_sync_cmd(
    card: str = typer.Argument(None, help="Single card to warm (name or 'SET CN'). Omit when using --selector/--family."),
    selector: str = typer.Option(None, "--selector", "-s", help="Bulk: a selector string, e.g. 'set:fin+related', "
                                 "'cards:t:legendary e:msh', 'deck:<slug>', 'inventory'."),
    family: str = typer.Option(None, "--family", help="Bulk sugar: comma-separated set anchors (e.g. 'fin,msh,ltr') "
                               "— unions each 'set:<code>+related'."),
    card_type: str = typer.Option(None, "--type", help="Bulk: filter materialized cards by a case-insensitive "
                                  "type_line substring (e.g. 'legendary creature', 'creature')."),
    no_resume: bool = typer.Option(False, "--no-resume", help="Bulk: re-fetch even names whose commander page is already cached."),
):
    """Fetch + persist EDHREC pages without a report (cache-warming).

    Symmetric ingest: always warms the card-in-the-99 page, and — when the card
    is commander-eligible — the commander page too (via the shared
    ``edhrec.sync_both`` gate). Warms edhrec_pages + the normalized tables.

    Single card (default): ``mm edhrec sync "Tifa Lockhart"``.
    Bulk (selector-driven, resumable): ``mm edhrec sync -s "set:fin+related" --type "legendary creature"``
    or the ``--family`` sugar: ``mm edhrec sync --family fin,msh,ltr --type "legendary creature"``.
    """
    from . import edhrec as edhrec_mod

    modes = [m for m in (card, selector, family) if m]
    if len(modes) != 1:
        typer.echo("error: provide exactly one of CARD (positional), --selector/-s, or --family.", err=True)
        raise typer.Exit(2)
    if card and (card_type or no_resume):
        typer.echo("error: --type / --no-resume apply to bulk mode (--selector/--family), not a single CARD.", err=True)
        raise typer.Exit(2)

    # ---- single-card mode (unchanged behavior) ----
    if card:
        res = edhrec_mod.sync_both(card)
        if res.commander is not None:
            typer.echo(f"synced commander {res.commander.name!r}: {len(res.commander.rows)} recommendation rows")
        elif res.eligible:
            typer.echo(f"  (commander-eligible, but EDHREC has no commander page for {res.name!r} yet)", err=True)
        else:
            typer.echo(f"  ({res.name!r} is not commander-eligible — card page only)", err=True)
        if res.card is not None:
            typer.echo(f"synced card {res.card.name!r}: {len(res.card.rows)} commander rows")
        else:
            typer.echo(f"  (no card page for {res.name!r})", err=True)
        return

    # ---- bulk mode: resolve names from the selector (or --family sugar) ----
    # A malformed selector must exit cleanly like every other selector command
    # (mirrors _materialize_or_die), not dump a raw traceback.
    try:
        if family:
            names = edhrec_mod.names_for_bulk(families=family.split(","), card_type=card_type)
            src = f"--family {family}"
        else:
            names = edhrec_mod.names_for_bulk(selector=selector, card_type=card_type)
            src = f"selector {selector!r}"
    except sel_mod.SelectorParseError as e:
        typer.echo(f"error: invalid selector: {e}", err=True)
        raise typer.Exit(2)
    except LookupError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)

    if not names:
        typer.echo(f"no cards matched {src}"
                   + (f" with type ~ {card_type!r}" if card_type else "") + ".", err=True)
        raise typer.Exit(1)

    type_note = f" (type ~ {card_type!r})" if card_type else ""
    typer.echo(f"{len(names)} cards from {src}{type_note} — warming EDHREC "
               f"(up to {2 * len(names)} pages through the rate-limiter).", err=True)

    def _progress(i: int, total: int, name: str, tag: str) -> None:
        typer.echo(f"[{i}/{total}] {name}  -> {tag}", err=True)

    res = edhrec_mod.sync_bulk(names, resume=not no_resume, progress=_progress)
    typer.echo(f"done: {res.ok} synced ({res.eligible} with commander page, "
               f"{res.card_only} card-only), {res.already} already cached, {res.failed} failed.")
    for name, err in res.failures:
        typer.echo(f"  FAILED {name}: {err}", err=True)


# ---------- collection (import/export via CSV + diff-review-and-approve) ----------

def _run_collection_sync(sync_args: list[str]) -> None:
    """Relay to scripts/collection_sync.py — the deterministic single source of
    truth for collection CSV read/diff/apply + artifacts (thin-wrapper rule).
    Streams its markdown/JSON output through and mirrors its exit code."""
    import subprocess
    script = Path(__file__).resolve().parent.parent.parent / "scripts" / "collection_sync.py"
    proc = subprocess.run(["uv", "run", "python", str(script), *sync_args])
    raise typer.Exit(proc.returncode)


@collection_app.command("import")
def collection_import_cmd(
    service: str = typer.Argument(..., help="Collection service: manabox, moxfield, archidekt, mtggoldfish, deckbox, dragonshield, tcgplayer, delverlens."),
    csv: str = typer.Argument(..., help="Path to the service's exported collection CSV."),
    mode: str = typer.Option("add", "--mode", help="add (additive) | modify (replace, absent untouched) "
                             "| overwrite (replace + zero rows absent from the CSV)."),
    apply: bool = typer.Option(False, "--apply", help="Write to inventory (default is a dry-run review)."),
    force: bool = typer.Option(False, "--force", help="Re-import an identical file (bypass the sha256 dedup)."),
    json_out: bool = typer.Option(False, "--json", help="Emit JSON instead of the markdown review."),
):
    """Import a collection CSV into local inventory, with a diff-review-and-approve step.

    Dry-run by default: reads the CSV, resolves it against Scryfall, diffs it
    against the current inventory, and writes a review artifact (XLSX + JSON)
    under output/collection-sync/diffs/. Re-run with --apply to write. The three
    modes mirror the inventory-checklist semantics (add/modify/overwrite).
    """
    args = ["import", service, csv, "--mode", mode]
    if apply:
        args.append("--apply")
    if force:
        args.append("--force")
    if json_out:
        args.append("--json")
    _run_collection_sync(args)


@collection_app.command("export")
def collection_export_cmd(
    service: str = typer.Argument(..., help="Collection service to render the inventory for."),
    against: str = typer.Option(None, "--against", help="Service CSV = the landing state to diff against "
                                "(e.g. a freshly-pulled collection export)."),
    mode: str = typer.Option("full", "--mode", help="full (entire inventory) | delta (only cards the "
                             "service is missing/wrong vs --against; requires --against)."),
    apply: bool = typer.Option(False, "--apply", help="Emit the reconciled CSV (default is a dry-run diff)."),
    json_out: bool = typer.Option(False, "--json", help="Emit JSON instead of the markdown review."),
):
    """Export the local inventory as a service-format collection CSV.

    Export NEVER writes the DB. Dry-run shows the diff vs the --against landing
    state (or empty); --apply emits the reconciled CSV under
    output/collection-sync/exports/. --mode delta emits only the added+changed
    rows (what to add/fix at the service) and requires --against.
    """
    args = ["export", service, "--mode", mode]
    if against:
        args += ["--against", against]
    if apply:
        args.append("--apply")
    if json_out:
        args.append("--json")
    _run_collection_sync(args)


@collection_app.command("diff")
def collection_diff_cmd(
    service: str = typer.Argument(..., help="Collection service."),
    csv: str = typer.Argument(..., help="Path to the service's collection CSV."),
    direction: str = typer.Option("import", "--direction", help="import (CSV vs inventory) | "
                                  "export (inventory vs CSV)."),
    json_out: bool = typer.Option(False, "--json"),
):
    """Read-only diff between a service CSV and the local inventory, in either
    direction. Writes the full diff artifact; never touches the DB."""
    args = ["diff", service, csv, "--direction", direction]
    if json_out:
        args.append("--json")
    _run_collection_sync(args)


# ---------- home server (Phase 3 §25.4 step 8; deploy/macos/, docs/home-server.md) ----------

host_app = typer.Typer(no_args_is_help=True,
                       help="Home-server operations on the hosted (split) data dir: the deploy hold, WAL, "
                            "permissions, Litestream replication, the weekly catalog backup, restore drills. "
                            "Called by deploy/macos/ (docs/home-server.md).")
app.add_typer(host_app, name="host")


def _host_data_dir(data_dir: Path | None) -> Path:
    if data_dir is not None:
        return data_dir
    if db.layout_kind() != "split":
        typer.echo("error: pass --data-dir, or run with MM_LAYOUT=split MM_DATA_DIR=<dir>", err=True)
        raise typer.Exit(2)
    return db.data_dir()


_DATA_DIR_OPT = typer.Option(None, "--data-dir", help="The hosted data dir (default: MM_DATA_DIR in the split layout).")


@host_app.command("deploy-check")
def host_deploy_check(
    ref: str = typer.Option("origin/main", "--ref", help="The git ref about to be deployed."),
    repo: Path = typer.Option(Path("."), "--repo", help="The app checkout (git) to read the ref from."),
    data_dir: Path | None = _DATA_DIR_OPT,
    as_json: bool = typer.Option(False, "--json", help="Print the decision as JSON."),
):
    """May auto-deploy roll out <ref>? Exit 0 = yes (every file is already at its schema
    version); 3 = HOLD (the catalog or a user file would need a migration — upgrade with
    deploy/macos/bin/upgrade.sh, which snapshots first); 2 = can't tell (treat as hold)."""
    from . import hostops
    d = _host_data_dir(data_dir)
    try:
        decision = hostops.hold_decision(hostops.code_version_at(ref, repo), hostops.data_versions(d))
    except hostops.HostOpsError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    if as_json:
        typer.echo(json.dumps({"hold": decision.hold, "message": decision.message, "code_version": decision.code_version,
                               "versions": decision.versions, "behind": decision.behind, "ahead": decision.ahead}))
    else:
        typer.echo(decision.message)
    raise typer.Exit(3 if decision.hold else 0)


@host_app.command("wal")
def host_wal(
    data_dir: Path | None = _DATA_DIR_OPT,
    apply: bool = typer.Option(False, "--apply", help="Turn WAL on (default: show what would change)."),
):
    """Put the catalog, auth.db and every user file in WAL mode (Litestream needs it).
    Run with the server and Litestream stopped; WAL then sticks to the files."""
    from . import hostops
    try:
        changes = hostops.set_wal(_host_data_dir(data_dir), apply=apply)
    except hostops.HostOpsError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    for c in changes:
        typer.echo(f"{c.path}: {c.before} → {c.after}")
    if not apply and any(c.before != "wal" for c in changes):
        typer.echo("dry run — pass --apply to change them")


@host_app.command("permissions")
def host_permissions(
    data_dir: Path | None = _DATA_DIR_OPT,
    apply: bool = typer.Option(False, "--apply", help="Fix them (default: show what would change)."),
):
    """Data dir 0700, its files 0600 (personal data and sign-in sessions)."""
    from . import hostops
    try:
        changes = hostops.secure_permissions(_host_data_dir(data_dir), apply=apply)
    except hostops.HostOpsError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    for c in changes:
        typer.echo(f"{c.path}: {c.before} → {c.after}")
    typer.echo(f"{len(changes)} change(s){'' if apply else ' — dry run, pass --apply'}" if changes else "ok: already private")


@host_app.command("litestream-config")
def host_litestream_config(
    data_dir: Path | None = _DATA_DIR_OPT,
    url: str | None = typer.Option(None, "--url", help="Offsite base URL (default MM_OFFSITE_URL)."),
    out: Path | None = typer.Option(None, "--out", help="Write here (default <data dir>/litestream.yml); '-' prints it."),
):
    """Write Litestream's config for the data dir (no credentials in it)."""
    from . import offsite
    d = _host_data_dir(data_dir)
    try:
        if out is not None and str(out) == "-":
            typer.echo(offsite.litestream_config(d, offsite.offsite_url(url)), nl=False)
            return
        typer.echo(str(offsite.write_config(d, offsite.offsite_url(url), out)))
    except (offsite.OffsiteError, ValueError) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)


@host_app.command("replicate")
def host_replicate(
    data_dir: Path | None = _DATA_DIR_OPT,
    exec_cmd: str | None = typer.Option(None, "--exec", help="Run this command under Litestream (it exits with it) — the container pattern."),
):
    """Run Litestream for the data dir: auth.db + every users/<id>.db, continuously, to
    MM_OFFSITE_URL with the server's credentials (environment or .env, never in the config).
    Replaces this process (launchd keeps it alive)."""
    from . import offsite
    try:
        offsite.replicate(_host_data_dir(data_dir), exec_cmd=exec_cmd)
    except (offsite.OffsiteError, ValueError) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)


@host_app.command("catalog-backup")
def host_catalog_backup(
    data_dir: Path | None = _DATA_DIR_OPT,
    keep: int = typer.Option(2, "--keep", min=1, help="Snapshots to keep offsite."),
    as_json: bool = typer.Option(False, "--json", help="Print the result as JSON."),
):
    """Weekly: VACUUM INTO a copy of catalog.db, gzip it, upload it to MM_OFFSITE_URL/catalog/,
    keep the newest --keep. Safe while the server runs."""
    from . import objectstore, offsite
    say = None if as_json else (lambda m: typer.echo(m, err=True))
    try:
        r = offsite.catalog_backup(_host_data_dir(data_dir), offsite.store(), keep=keep, progress=say)
    except (offsite.OffsiteError, objectstore.StoreError, ValueError, OSError) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(1)
    if as_json:
        typer.echo(json.dumps(r.to_dict()))
        return
    typer.echo(f"uploaded {r.key} ({r.size / 1e6:,.1f} MB gz, v{r.version}); kept {len(r.kept)}, deleted {len(r.deleted)}")


@host_app.command("prune-deleted")
def host_prune_deleted(
    data_dir: Path | None = _DATA_DIR_OPT,
    apply: bool = typer.Option(False, "--apply", help="Delete them (default: show the plan)."),
    as_json: bool = typer.Option(False, "--json", help="Print the plan as JSON."),
):
    """Age out the offsite replicas of deleted accounts: an id with no auth.db row and no
    local file is removed once its newest backup is older than the 30-day retention."""
    from . import objectstore, offsite
    try:
        plan = offsite.prune_deleted(_host_data_dir(data_dir), offsite.store(), apply=apply)
    except (offsite.OffsiteError, objectstore.StoreError, ValueError) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(1)
    if as_json:
        typer.echo(json.dumps(plan.to_dict()))
        return
    typer.echo(f"live replicas: {len(plan.live)}; waiting out retention: {len(plan.waiting)}; "
               f"{'deleted' if apply else 'would delete'}: {len(plan.deleted_ids)} account(s)"
               + ("" if apply or not plan.deleted_ids else " — pass --apply"))


@host_app.command("verify-replica")
def host_verify_replica(
    data_dir: Path | None = _DATA_DIR_OPT,
    as_json: bool = typer.Option(False, "--json", help="Print the report as JSON."),
):
    """Restore drill: restore auth.db + every user file from the offsite replica into a
    scratch dir and compare each table with the live file (+ integrity, ledger, catalog
    refs). Exit 0 = every restored file equals live. Run it when the app is quiet."""
    from . import objectstore, offsite
    say = None if as_json else (lambda m: typer.echo(m, err=True))
    try:
        r = offsite.verify_replicas(_host_data_dir(data_dir), progress=say)
    except (offsite.OffsiteError, objectstore.StoreError, ValueError) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    if as_json:
        typer.echo(json.dumps(r.to_dict()))
    else:
        for f in r.files:
            typer.echo(f"{'✓' if f.ok else '✗'} {f.name}: {f.detail}")
        typer.echo("REPLICA OK" if r.ok else "REPLICA CHECK FAILED")
    raise typer.Exit(0 if r.ok else 1)


@host_app.command("replica-lag")
def host_replica_lag(
    data_dir: Path | None = _DATA_DIR_OPT,
    threshold_min: int = typer.Option(30, "--threshold-min", min=1,
                                      help="Minutes a file may be written ahead of its newest offsite object."),
    as_json: bool = typer.Option(False, "--json", help="Print the report as JSON."),
):
    """Is the offsite replica keeping up? Compares each replicated file's last local write
    with its newest offsite object; exit 0 ok, 1 behind or never replicated, 2 couldn't check."""
    from datetime import timedelta

    from . import objectstore, offsite
    try:
        r = offsite.replica_lag(_host_data_dir(data_dir), offsite.store(), threshold=timedelta(minutes=threshold_min))
    except (offsite.OffsiteError, objectstore.StoreError, ValueError, OSError) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(2)
    if as_json:
        typer.echo(json.dumps(r.to_dict()))
    else:
        for f in r.files:
            if f.status == "missing":
                typer.echo(f"✗ {f.name}: never replicated")
            elif f.status == "behind":
                typer.echo(f"✗ {f.name}: replica {(f.lag_seconds or 0) // 60} min behind its last write")
            else:
                typer.echo(f"✓ {f.name}: replica {f.lag_seconds or 0}s behind" if f.lag_seconds is not None
                           else f"✓ {f.name}: new, not replicated yet")
        typer.echo("REPLICATION OK" if r.ok else "REPLICATION BEHIND")
    raise typer.Exit(0 if r.ok else 1)


@host_app.command("restore")
def host_restore(
    data_dir: Path = typer.Option(..., "--data-dir", help="A NEW, empty data dir to rebuild."),
    as_json: bool = typer.Option(False, "--json", help="Print the report as JSON."),
):
    """Disaster recovery / the vendor move: rebuild a hosted data dir from MM_OFFSITE_URL —
    auth.db, every account's file (deleted accounts stay deleted), the newest catalog
    snapshot — verified, WAL, private. Refuses a non-empty dir. Exit 0 ok, 1 failed, 2 refused."""
    from . import objectstore, offsite
    say = None if as_json else (lambda m: typer.echo(m, err=True))
    try:
        r = offsite.restore_all(data_dir, progress=say)
    except offsite.PullRefused as e:
        typer.echo(f"refused: {e}", err=True)
        raise typer.Exit(2)
    except (offsite.OffsiteError, objectstore.StoreError, ValueError, OSError) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(1)
    if as_json:
        typer.echo(json.dumps(r.to_dict()))
        return
    typer.echo(f"restored {r.data_dir}: auth.db, {len(r.users)} user file(s), catalog {r.catalog}"
               + (f"; skipped {len(r.skipped)} deleted account replica(s)" if r.skipped else ""))
    if r.missing:
        typer.echo(f"warning: no offsite copy for {len(r.missing)} account(s): {', '.join(r.missing)} — "
                   "they get an empty collection at sign-in", err=True)
    for w in r.warnings:
        typer.echo(f"warning: {w}", err=True)


@db_app.command("pull")
def db_pull_cmd(
    to: Path = typer.Option(..., "--to", help="LOCAL split data dir to restore into (never the hosted one)."),
    user: str = typer.Option(..., "--user", help="Your hosted user id (users/<id>.db; `mm auth users` on the server)."),
    source: str = typer.Option("r2", "--from", help="'r2' = MM_OFFSITE_URL, or an explicit s3://… / file://… URL."),
    catalog: str = typer.Option("remote", "--catalog", help="remote = the newest weekly catalog snapshot; keep = reuse <to>/catalog.db."),
    force: bool = typer.Option(False, "--force", help="Replace an existing copy (the old files move to <to>/replaced/)."),
    as_json: bool = typer.Option(False, "--json", help="Print the report as JSON."),
):
    """Re-pull a LOCAL COPY of your hosted collection from the offsite backup (read-only
    token), verified before it is swapped in. The hosted server stays the source of truth:
    what you change in the copy is NOT sent back. Exit 0 = pulled; 1 = failed (nothing
    swapped in); 2 = refused (nothing written)."""
    from . import objectstore, offsite
    say = None if as_json else (lambda m: typer.echo(m, err=True))
    try:
        r = offsite.pull(user, to, url=None if source == "r2" else source, catalog=catalog, force=force, progress=say)
    except offsite.PullRefused as e:
        typer.echo(f"refused: {e}", err=True)
        raise typer.Exit(2)
    except (offsite.OffsiteError, objectstore.StoreError, ValueError, OSError) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(1)
    if as_json:
        typer.echo(json.dumps({**r.to_dict(), "env": r.env()}))
        return
    typer.echo(f"pulled {r.user_db} (catalog: {r.catalog_source})"
               + (f"; the previous copy moved to {r.replaced}" if r.replaced else ""))
    typer.echo("  " + ", ".join(f"{t}={n}" for t, n in sorted(r.tables.items()) if n))
    for w in r.warnings:
        typer.echo(f"warning: {w}", err=True)
    typer.echo("This is a LOCAL COPY — not your real data. Changes made to it are not sent to the server.")
    typer.echo(f"Use it with:  {r.env()} uv run mm …")


# ---------- entry point ----------

if __name__ == "__main__":
    app()
