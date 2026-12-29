"""Card surface of the typed API: one printing's holdings for the card inspector.

Adapts :func:`magic_manager.provenance.card_holdings` — owned / pledged / free per
finish, the built decks holding pledged copies and
copies owned in other printings of the same card.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from .. import addcards, card_floor, db, inventory, printing_policy, provenance
from .ingest import PrintingOut

Finish = Literal["nonfoil", "foil"]


class DeckPledgeOut(BaseModel):
    slug: str
    name: str
    finish: Finish
    count: int


class HoldingsOut(BaseModel):
    scryfall_id: str
    owned: dict[str, int] = Field(description="finish -> owned copies")
    pledged: dict[str, int] = Field(description="finish -> copies pledged to built decks")
    free: dict[str, int] = Field(description="finish -> owned copies no deck has pledged")
    decks: list[DeckPledgeOut]
    other_printings_owned: int = Field(description="Copies of the same card owned in other printings (all finishes).")


def holdings(scryfall_id: str) -> HoldingsOut:
    h = provenance.card_holdings(scryfall_id)
    return HoldingsOut(
        scryfall_id=h.scryfall_id, owned=h.owned, pledged=h.pledged, free=h.free,
        decks=[DeckPledgeOut(**vars(d)) for d in h.decks],
        other_printings_owned=h.other_printings_owned,
    )


class FaceOut(BaseModel):
    name: str
    image: str | None = None


class FacesOut(BaseModel):
    scryfall_id: str
    layout: str | None = None
    faces: list[FaceOut] = Field(description="One entry, or two (front, back) for two-image layouts.")


def faces(scryfall_id: str) -> FacesOut:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT name, image_uri, back_image_uri, layout FROM cards WHERE scryfall_id = ?",
            (scryfall_id,)).fetchone()
    if row is None:
        raise LookupError(f"unknown printing {scryfall_id!r}")
    name, image, back, layout = row["name"], row["image_uri"], row["back_image_uri"], row["layout"]
    if back:
        front_name, sep, back_name = name.partition(" // ")
        if not sep:  # a back image without a "Front // Back" name: both faces carry the name
            front_name = back_name = name
        out = [FaceOut(name=front_name, image=image), FaceOut(name=back_name, image=back)]
    else:
        out = [FaceOut(name=name, image=image)]
    return FacesOut(scryfall_id=scryfall_id, layout=layout, faces=out)


class PrintingsOut(BaseModel):
    scryfall_id: str
    printings: list[PrintingOut] = Field(description="Every paper printing of the card, this one included, newest first.")
    unread: int = Field(description="Printings that exist but couldn't be read from Scryfall just now.")


def printings(scryfall_id: str) -> PrintingsOut:
    found, unread = addcards.card_printings(scryfall_id)
    return PrintingsOut(scryfall_id=scryfall_id, printings=[PrintingOut(**p) for p in found], unread=unread)


class FloorOut(BaseModel):
    usd: float
    set_code: str | None = None
    collector_number: str | None = None
    scryfall_id: str | None = None


class PrintingFloorOut(BaseModel):
    scryfall_id: str
    oracle_id: str | None = None
    name: str
    nonfoil: FloorOut | None = Field(None, description="The card's cheapest nonfoil printing.")
    foil: FloorOut | None = Field(None, description="The card's cheapest foil printing.")


class FloorsIn(BaseModel):
    scryfall_ids: list[str] = Field(min_length=1, max_length=500)
    live: bool = Field(False, description="Check every set on Scryfall (else locally synced prices).")


class FloorsOut(BaseModel):
    live: bool
    floors: list[PrintingFloorOut] = Field(description="One per known printing id (unknown ids are omitted).")


def _floor(f: card_floor.Floor | None) -> FloorOut | None:
    if f is None or f.usd is None:
        return None
    return FloorOut(usd=f.usd, set_code=f.set_code, collector_number=f.collector_number, scryfall_id=f.scryfall_id)


def floors(body: FloorsIn) -> FloorsOut:
    """The cheapest printing of the card behind each printing id, per finish."""
    got = card_floor.printing_floors(body.scryfall_ids, live=body.live)
    return FloorsOut(live=body.live, floors=[
        PrintingFloorOut(scryfall_id=p.scryfall_id, oracle_id=p.oracle_id, name=p.name,
                         nonfoil=_floor(p.nonfoil), foil=_floor(p.foil)) for p in got.values()])


class PicksIn(BaseModel):
    scryfall_ids: list[str] = Field(min_length=1, max_length=1000)
    policy: Literal["cheapest", "generic"] = Field(description="cheapest = the cheapest printing; generic = the newest standard one.")


class PickOut(BaseModel):
    printing: PrintingOut = Field(description="The printing standing for the card.")
    finish: Finish = Field(description="The finish its price is for.")
    owned: int = Field(description="Copies of the card you own, every printing.")
    free: int = Field(description="Owned copies no deck has pledged, every printing.")


class PicksOut(BaseModel):
    policy: str
    picks: dict[str, PickOut] = Field(description="Asked printing id -> its stand-in (tokens and unknown ids are omitted).")


def picks(body: PicksIn) -> PicksOut:
    """The printing standing for the card behind each printing id (``printing_policy``)."""
    with db.connect() as conn:
        got = printing_policy.picks(conn, body.scryfall_ids, body.policy)
        card = printing_policy.oracles(conn, got)
        have = inventory.card_quantities(card.values(), conn=conn)
    pr = addcards.printings_for_ids({p.scryfall_id for p in got.values()})
    return PicksOut(policy=body.policy, picks={
        sid: PickOut(printing=pr[p.scryfall_id], finish=p.finish,
                     owned=have.get(card[sid], (0, 0))[0], free=have.get(card[sid], (0, 0))[1])
        for sid, p in got.items() if p.scryfall_id in pr})
