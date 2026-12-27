"""Which printing stands for a card: the ONE exact / cheapest / generic rule.

A decklist names cards; its stored printing (``deck_cards.scryfall_id``) is kept
always, but it only *matters* when you say so. Policies:

* ``exact``    — the stored printing, nothing else (on-theme art, precons).
* ``cheapest`` — any printing will do; the cheapest one stands for the card.
* ``generic``  — any printing will do; the newest standard printing stands for it
  (what Scryfall shows by default).

A deck's policy is ``decks.printing_policy`` (NULL = :data:`DEFAULT_POLICY`,
cheapest; precons and Jumpstart packs are always exact) and one card can be
pinned with ``deck_cards.keep_exact``. A row that isn't exact is an
**any-printing** row: every copy you own of the card fills it, cheapest copies
first, so nicer versions stay free.

Everything that needs a stand-in printing asks here: :func:`picks` (which
printing), :func:`choices` (which owned copies, for Build / compose),
:func:`coverage` (how many cards you have) and :func:`shown` (what a saved
deck's rows display). Prices are local (``cards``).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Literal

from . import util

Policy = Literal["exact", "cheapest", "generic"]
POLICIES: tuple[Policy, ...] = ("cheapest", "generic", "exact")
DEFAULT_POLICY: Policy = "cheapest"      # a deck with no policy of its own

# Printings that aren't legal play copies, so never a cheaper stand-in for a real
# one: gold-bordered World Championship decks, the square-cornered / differently
# backed Collectors' Edition, International Edition and 30th Anniversary sets, and
# oversized or thick display cards. (Planes and schemes are oversized by nature, so
# their sets aren't listed.) Your copies of these fill a row only when it is exact.
_NOT_PLAY_SETS = (
    "ced", "cei", "30a",
    "ocmd", "pcmd", "ocm1", *(f"oc{y}" for y in range(13, 22)), "oafc", "oafr", "oclb", "omic", "ovoc",
    "o90p", "olep", "olgc", "ovnt", "phel",
)
NOT_PLAY_SQL = ("(COALESCE({a}border_color, '') = 'gold' OR COALESCE({a}promo_types, '') LIKE '%\"thick\"%' "
                "OR LOWER({a}set_code) IN (" + ",".join(f"'{s}'" for s in _NOT_PLAY_SETS) + "))")

_COLS = ("oracle_id, scryfall_id, set_code, collector_number, prices_usd, prices_usd_foil, finishes, "
         "border_color, frame_effects, promo_types, full_art, security_stamp, is_promo, is_reskin, released_at, "
         f"{NOT_PLAY_SQL.format(a='')} AS not_play")


@dataclass(frozen=True)
class Pick:
    """The printing standing for a card, in the finish its price is for."""
    scryfall_id: str
    finish: str              # nonfoil | foil
    usd: float | None


@dataclass(frozen=True)
class Choice:
    """How an any-printing row is filled: your copies of the card in the order to
    use them, and the printing left on the shopping list when they run out."""
    fallback: tuple[str, str]
    copies: tuple[tuple[str, str], ...]


# ---------- the policy of a deck / a row ----------

def validate(policy: str) -> Policy:
    if policy not in POLICIES:
        raise ValueError(f"invalid printing policy {policy!r}; expected one of {POLICIES}")
    return policy  # type: ignore[return-value]


def effective(stored: str | None, source_precon_file_name: str | None) -> Policy:
    """A deck's policy. A precon is a real product, so it is always exact."""
    if source_precon_file_name:
        return "exact"
    return validate(stored) if stored else DEFAULT_POLICY


# The same rule in SQL, for a ``decks`` alias ``d``.
EFFECTIVE_SQL = ("CASE WHEN d.source_precon_file_name IS NOT NULL THEN 'exact' "
                 f"ELSE COALESCE(d.printing_policy, '{DEFAULT_POLICY}') END")


def deck_policy(conn, deck_id: int) -> Policy:
    r = conn.execute("SELECT printing_policy, source_precon_file_name FROM decks WHERE deck_id = ?", (deck_id,)).fetchone()
    if r is None:
        raise LookupError(f"no deck {deck_id}")
    return effective(r[0], r[1])


# ---------- ranking printings ----------

def is_play_copy(card) -> bool:
    """Python twin of ``NOT_PLAY_SQL`` for a Scryfall card."""
    return (card.get("border_color") != "gold" and "thick" not in (card.get("promo_types") or [])
            and (card.get("set") or "").lower() not in _NOT_PLAY_SETS)


def _standard_tier(row) -> tuple:
    """Earlier tiers dominate: physical before digital-only; plain frame before any
    treatment; a nonfoil-available printing before foil-only; non-reskin before
    reskin (UB renames); non-promo before promo."""
    from . import selectors, treatments  # local: avoid import cycles

    return (
        1 if selectors._is_digital_only(dict(row)) else 0,
        0 if treatments.is_standard_frame(row) else 1,
        0 if "nonfoil" in util.decode_json_list(row["finishes"]) else 1,
        1 if row["is_reskin"] else 0,
        1 if row["is_promo"] else 0,
    )


def oldest_standard_key(row) -> tuple:
    """"The chronologically-first STANDARD printing" (unknown dates last, then CN)."""
    return (*_standard_tier(row), row["released_at"] is None, row["released_at"] or "",
            util.cn_sort_key(row["collector_number"]))


def newest_standard_key(row) -> tuple:
    """The newest STANDARD play copy (unknown dates last, then CN)."""
    day = int((row["released_at"] or "0").replace("-", "") or 0)
    return (row["not_play"], *_standard_tier(row), -day, util.cn_sort_key(row["collector_number"]))


def cheapest_price(row, finish: str | None = None) -> tuple[float | None, str]:
    """A printing's lower price and the finish it is for (nonfoil on a tie), or its
    price in ``finish``. An unpriced printing answers with a finish it exists in."""
    if finish:
        return row["prices_usd_foil" if finish == "foil" else "prices_usd"], finish
    nf, ff = row["prices_usd"], row["prices_usd_foil"]
    if nf is None and ff is None:
        fins = util.decode_json_list(row["finishes"])
        return None, "foil" if fins and "nonfoil" not in fins else "nonfoil"
    if nf is not None and (ff is None or nf <= ff):
        return float(nf), "nonfoil"
    return float(ff), "foil"


def _cheapest(rows: list, finish: str | None) -> object:
    """Cheapest play copy; a reskin (another name on the card) only when nothing
    else is priced; an unpriced card falls back to its newest standard printing."""
    def key(r):
        usd, _ = cheapest_price(r, finish)
        return (r["not_play"], usd is None, 1 if r["is_reskin"] else 0, usd or 0.0)

    keys = [key(r) for r in rows]
    best = min(keys)
    ties = [r for r, k in zip(rows, keys) if k == best]
    return ties[0] if len(ties) == 1 else min(ties, key=newest_standard_key)


def picks_by_oracle(conn, oracle_ids: Iterable[str], policy: Policy, *, finish: str | None = None) -> dict[str, Pick]:
    """The printing standing for each card under ``cheapest`` or ``generic``, among
    those that come in ``finish`` when given (cards with none locally are omitted)."""
    if validate(policy) == "exact":
        raise ValueError("an exact card is its own printing — there is nothing to pick")
    ids = list(dict.fromkeys(o for o in oracle_ids if o))
    groups: dict[str, list] = {}
    for part in util.chunks(ids):
        for r in conn.execute(f"SELECT {_COLS} FROM cards WHERE oracle_id IN ({','.join('?' * len(part))}) "
                              "AND is_token = 0", part):
            if finish is None or finish in util.decode_json_list(r["finishes"]):
                groups.setdefault(r["oracle_id"], []).append(r)
    out: dict[str, Pick] = {}
    for oid, rows in groups.items():
        r = _cheapest(rows, finish) if policy == "cheapest" else min(rows, key=newest_standard_key)
        usd, fin = cheapest_price(r, finish)
        out[oid] = Pick(r["scryfall_id"], fin, usd)
    return out


def oracles(conn, scryfall_ids: Iterable[str], *, play_only: bool = False) -> dict[str, str]:
    """``{scryfall_id: oracle_id}`` of real cards; tokens and printings without an
    oracle id are left out, so they always stay exact. ``play_only``: play copies only."""
    only = f"AND NOT {NOT_PLAY_SQL.format(a='')}" if play_only else ""
    out: dict[str, str] = {}
    for part in util.chunks(list(dict.fromkeys(scryfall_ids))):
        out.update((r[0], r[1]) for r in conn.execute(
            f"SELECT scryfall_id, oracle_id FROM cards WHERE scryfall_id IN ({','.join('?' * len(part))}) "
            f"AND oracle_id IS NOT NULL AND is_token = 0 {only}", part))
    return out


def picks(conn, scryfall_ids: Iterable[str], policy: Policy) -> dict[str, Pick]:
    """The stand-in for the card behind each printing; ``{}`` when ``policy`` is
    exact (every printing stands for itself)."""
    if validate(policy) == "exact":
        return {}
    by_sid = oracles(conn, scryfall_ids)
    best = picks_by_oracle(conn, by_sid.values(), policy)
    return {sid: best[oid] for sid, oid in by_sid.items() if oid in best}


# ---------- filling any-printing rows from your cards ----------

def owned_copies(conn, oracle_ids: Iterable[str]) -> dict[str, list[tuple[str, str]]]:
    """Every ``(printing, finish)`` you own of each card as a play copy, cheapest first
    (unpriced last: an unknown price may be a valuable one)."""
    found: dict[str, list[tuple]] = {}
    for part in util.chunks(list(dict.fromkeys(oracle_ids))):
        for oid, sid, fin, usd in conn.execute(
            f"""SELECT c.oracle_id, i.scryfall_id, i.finish,
                       CASE WHEN i.finish = 'foil' THEN c.prices_usd_foil ELSE c.prices_usd END
                FROM inventory i JOIN cards c ON c.scryfall_id = i.scryfall_id
                WHERE i.quantity > 0 AND NOT {NOT_PLAY_SQL.format(a='c.')}
                  AND c.oracle_id IN ({','.join('?' * len(part))})""", part):
            found.setdefault(oid, []).append((usd is None, usd or 0.0, fin != "nonfoil", sid, fin))
    return {oid: [(t[3], t[4]) for t in sorted(rows)] for oid, rows in found.items()}


def choices(conn, cards, policy: Policy) -> dict[str, Choice]:
    """``{stored printing: Choice}`` for the any-printing rows of ``cards``
    (duck-typed: ``scryfall_id``, ``keep_exact``). Rows not in it are exact."""
    if validate(policy) == "exact":
        return {}
    by_sid = oracles(conn, (c.scryfall_id for c in cards if not c.keep_exact))
    best = picks_by_oracle(conn, by_sid.values(), policy)
    mine = owned_copies(conn, by_sid.values())
    return {sid: Choice((best[oid].scryfall_id, best[oid].finish), tuple(mine.get(oid, ())))
            for sid, oid in by_sid.items() if oid in best}


def allocate(rows: Iterable[tuple[bool, str | None, int, int]], pool: dict[str, int]) -> list[int]:
    """The free copies each row can draw on — the ONE rule for sharing a card between
    rows. ``rows`` are ``(any_printing, card, need, free copies of its own printing)``;
    ``pool`` is the free play copies per card (so an exact row on a printing that isn't
    one passes no card). Exact rows claim their printing first;
    any-printing rows then share what is left of the card in order, so no copy is
    counted twice. The answer may exceed the need (it is what's on hand)."""
    rows, left = list(rows), dict(pool)
    out = [0] * len(rows)
    for i, (anyp, card, need, own) in sorted(enumerate(rows), key=lambda r: bool(r[1][0] and r[1][1])):
        out[i] = max(0, left.get(card, 0)) if anyp and card else own
        if card in left:
            left[card] -= min(need, out[i])
    return out


def coverage(need: dict[tuple[str, bool], int], oracle_of: dict[str, str],
             free: dict[str, int], free_by_oracle: dict[str, int], not_play: Iterable[str] = ()) -> tuple[int, int]:
    """``(have, short)`` for ``{(printing, any_printing): copies}`` (:func:`allocate`).
    ``not_play``: printings that aren't play copies — not in the pool an exact row draws down."""
    odd = set(not_play)
    got = allocate([(anyp, oracle_of.get(sid) if anyp or sid not in odd else None, n, free.get(sid, 0)) for (sid, anyp), n in need.items()], free_by_oracle)
    have = sum(min(n, g) for n, g in zip(need.values(), got))
    return have, sum(need.values()) - have


# ---------- what a saved deck shows ----------

RowKey = tuple[int, str, str, str]        # (deck_id, stored printing, board, finish)


def shown(conn, deck_ids: Iterable[int] | None = None) -> dict[RowKey, tuple[tuple[Pick, int], ...]]:
    """What each any-printing row of the decks' current lists really is: its copies split
    into ``(Pick, copies)`` parts, most copies first. Copies pledged to the deck count as
    the printing they are; the rest stand on the policy's pick. A row not in it (exact,
    pinned, a token) is its stored printing. The first part is the row's face."""
    where, params = "", []
    if deck_ids is not None:
        params = list(deck_ids)
        where = f"AND d.deck_id IN ({','.join('?' * len(params))})"
    rows = conn.execute(
        f"""SELECT d.deck_id, dc.scryfall_id, dc.board, dc.finish, dc.count, dc.keep_exact, c.oracle_id,
                   {EFFECTIVE_SQL} AS policy
            FROM decks d
            JOIN deck_cards dc ON dc.deck_version_id = d.current_version_id
            JOIN cards c ON c.scryfall_id = dc.scryfall_id
            WHERE dc.board != 'token' AND c.oracle_id IS NOT NULL AND c.is_token = 0
              AND {EFFECTIVE_SQL} != 'exact' {where}""", params).fetchall()
    loose = [r for r in rows if not r["keep_exact"]]
    if not loose:
        return {}
    best = {p: picks_by_oracle(conn, (r["oracle_id"] for r in loose if r["policy"] == p), p)
            for p in {r["policy"] for r in loose}}
    held = _held(conn, {r["deck_id"] for r in loose})
    out: dict[RowKey, tuple[tuple[Pick, int], ...]] = {}
    # A Build never fills the maybeboard, so it draws last; pinned rows take their own printing first.
    for r in sorted(rows, key=lambda r: (r["board"] == "maybe", not r["keep_exact"])) if held else loose:
        pledged = held.get((r["deck_id"], r["oracle_id"]))
        if r["keep_exact"]:
            _take(pledged or [], r, own_only=True)
            continue
        parts = _take(pledged, r) if pledged else []
        left = r["count"] - sum(n for _p, n in parts)
        pick = best[r["policy"]].get(r["oracle_id"])
        if left and pick:
            parts.append((pick, left))
        if parts:
            out[(r["deck_id"], r["scryfall_id"], r["board"], r["finish"])] = tuple(
                parts if len(parts) == 1 else sorted(parts, key=lambda p: -p[1]))
    return out


def _held(conn, deck_ids: set[int]) -> dict[tuple[int, str], list[list]]:
    """``{(deck, card): [[Pick, copies], …]}`` pledged to the decks, cheapest first."""
    out: dict[tuple[int, str], list[list]] = {}
    for part in util.chunks(sorted(deck_ids)):
        for r in conn.execute(
            f"""SELECT a.deck_id, a.scryfall_id, a.finish, a.count, c.oracle_id,
                       CASE WHEN a.finish = 'foil' THEN c.prices_usd_foil ELSE c.prices_usd END AS usd
                FROM deck_assignments a JOIN cards c ON c.scryfall_id = a.scryfall_id
                WHERE a.count > 0 AND a.deck_id IN ({','.join('?' * len(part))})
                ORDER BY usd IS NULL, usd, a.scryfall_id, a.finish DESC""", part):
            out.setdefault((r["deck_id"], r["oracle_id"]), []).append(
                [Pick(r["scryfall_id"], r["finish"], r["usd"]), r["count"]])
    return out


def _take(held: list[list], row, *, own_only: bool = False) -> list[tuple[Pick, int]]:
    """Draw a row's copies out of ``held``: its stored printing first, then the rest."""
    def own(h) -> bool:
        return h[0].scryfall_id == row["scryfall_id"] and row["finish"] in ("either", h[0].finish)

    left, parts = row["count"], []
    for h in [h for h in held if own(h)] + ([] if own_only else [h for h in held if not own(h)]):
        n = min(left, h[1])
        if n:
            parts.append((h[0], n))
            h[1] -= n
            left -= n
    return parts
