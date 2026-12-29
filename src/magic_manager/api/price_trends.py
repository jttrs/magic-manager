"""Price-history surface of the typed API: one printing's prices, and how the
copies you own moved.

Thin adapter over :mod:`magic_manager.price_trends` — no arithmetic here.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from .. import price_trends

WindowIn = Literal["90d", "1y", "all"]
PrintingIn = Literal["this", "any"]


class DayPriceOut(BaseModel):
    day: str = Field(description="YYYY-MM-DD")
    usd: float


class CardPriceSeriesOut(BaseModel):
    finish: Literal["nonfoil", "foil"]
    points: list[DayPriceOut] = Field(description="Oldest first.")


class CardPricesOut(BaseModel):
    scryfall_id: str
    series: list[CardPriceSeriesOut] = Field(description="Empty when no price has been stored for this printing.")
    presale_dropped: bool = Field(description="Prices from before a printing's release exist and were left out.")
    printings: int = Field(description="How many printings the prices come from (1 for this printing).")


def card(scryfall_id: str, printing: PrintingIn = "this") -> CardPricesOut:
    r = price_trends.card_series(scryfall_id, any_printing=printing == "any")
    return CardPricesOut(scryfall_id=scryfall_id, presale_dropped=r.presale_dropped, printings=r.printings, series=[
        CardPriceSeriesOut(finish=finish, points=[DayPriceOut(day=d, usd=v) for d, v in points])
        for finish, points in r.series.items()])


class CollectionTrendOut(BaseModel):
    start: str
    end: str
    start_moved: bool = Field(description="The window opens later than asked: before `start`, most of these cards had no price.")
    printings: int = Field(description="Owned printings (each finish counted) in these families.")
    followed: int = Field(description="Those priced at both ends; every figure is over these, at the copies owned now.")
    points: list[DayPriceOut] = Field(description="Total value at the start, each week, and at the end. Empty when nothing can be followed.")
    change_usd: float
    change_pct: float | None = Field(description="Fraction: 0.05 = up 5%.")
    up: int
    down: int
    flat: int


def collection(families: list[str], window: WindowIn) -> CollectionTrendOut:
    r = price_trends.trend("inventory", owned=True, since=window,
                           items=price_trends.family_basket(families), settle_start=True)
    t = r.total
    points = {r.start_day: t.start_value, **dict(r.weekly), r.end_day: t.end_value} if t.priced else {}
    return CollectionTrendOut(
        start=r.start_day, end=r.end_day, start_moved=r.start_moved, printings=t.items, followed=t.priced,
        points=[DayPriceOut(day=d, usd=round(v, 2)) for d, v in sorted(points.items())],
        change_usd=round(t.change_usd, 2), change_pct=t.change_pct, up=t.up, down=t.down, flat=t.flat)
