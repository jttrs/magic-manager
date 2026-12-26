"""Card functions in the typed API: the catalog with counts, the cards behind a
choice, the ones that fit a deck being edited, the cards similar to one,
the cards that suit a commander, and the job that refreshes the stored tags. Adapts ``function_search`` / ``card_function_store`` — no logic here."""
from __future__ import annotations

from dataclasses import asdict
from typing import Literal

from pydantic import BaseModel, Field

from .. import card_function_store, function_search
from ..deck_edit import DraftCard
from .decks import DraftCardIn
from .ingest import PrintingOut
from .jobs import Artifact, JobResult, JobSpec, ProgressEvent, ProgressFn, register

MatchIn = Literal["any", "all"]
OwnIn = Literal["all", "owned", "unused"]


class CardFunctionOut(BaseModel):
    id: str
    label: str
    about: str
    depth: int = Field(description="How many functions sit above it (0 = top of its family).")
    cards: int = Field(description="Cards in all of Magic that do this.")
    owned: int = Field(description="Different cards you own that do this.")


class FunctionFamilyOut(BaseModel):
    id: str
    label: str
    functions: list[CardFunctionOut]


class CardFunctionsOut(BaseModel):
    synced: bool = Field(description="False until the tags are stored (job `functions.sync`).")
    families: list[FunctionFamilyOut]


class FunctionCardsOut(BaseModel):
    functions: list[str] = Field(description="The requested functions that exist (unknown ids are left out).")
    oracle_ids: list[str] = Field(description="Cards doing any / all of them, sorted.")


class DeckFunctionsIn(BaseModel):
    cards: list[DraftCardIn] = Field(description="The unsaved draft.")
    functions: list[str] = Field(min_length=1, max_length=50)
    match: MatchIn = "any"
    q: str = Field("", max_length=100, description="Narrow by card name.")
    unused_only: bool = False
    limit: int = Field(100, ge=1, le=1000)


class DeckFunctionCardOut(BaseModel):
    printing: PrintingOut
    owned: int = Field(description="Copies owned across every printing of the card.")
    free: int = Field(description="Owned copies no built deck has pledged, across printings.")
    inclusion_pct: float | None = Field(description="Share of this commander's decks running it, when known.")


class DeckFunctionsOut(BaseModel):
    functions: list[str] = Field(description="The requested functions that exist.")
    rule: str = Field(description="What was filtered on, in words.")
    total: int = Field(description="Every match, past the limit too.")
    cards: list[DeckFunctionCardOut]


def catalog() -> CardFunctionsOut:
    return CardFunctionsOut.model_validate(function_search.catalog())


def cards(ids: list[str], match: MatchIn = "any") -> FunctionCardsOut:
    known, oids = function_search.cards_with(ids, match)
    return FunctionCardsOut(functions=known, oracle_ids=sorted(oids))


def for_deck(slug: str, body: DeckFunctionsIn) -> DeckFunctionsOut:
    draft = [DraftCard(c.scryfall_id, c.board, c.finish, c.count) for c in body.cards]
    return DeckFunctionsOut.model_validate(function_search.for_deck(
        slug, draft, body.functions, match=body.match, q=body.q, unused_only=body.unused_only, limit=body.limit))


class SimilarCardOut(BaseModel):
    printing: PrintingOut
    owned: int = Field(description="Copies owned across every printing of the card.")
    free: int = Field(description="Owned copies no built deck has pledged, across printings.")
    same: bool = Field(description="Does exactly what the card does, no more and no less.")
    shared: list[str] = Field(description="Which of `functions` it does (labels).")


class SimilarCardsOut(BaseModel):
    synced: bool = Field(description="False until the tags are stored (job `functions.sync`).")
    functions: list[str] = Field(description="What the card does (labels); empty when no catalogued function covers it.")
    more: bool = Field(description="There are more than were asked for.")
    cards: list[SimilarCardOut]


def similar(scryfall_id: str, owned_only: bool = False, limit: int = 6) -> SimilarCardsOut:
    return SimilarCardsOut.model_validate(function_search.similar_to(scryfall_id, owned_only=owned_only, limit=limit))


class CommanderFunctionOut(BaseModel):
    id: str
    label: str
    on: bool = Field(description="False when the request skipped it.")


class CommanderCardOut(BaseModel):
    printing: PrintingOut
    owned: int = Field(description="Copies owned across every printing of the card.")
    free: int = Field(description="Owned copies no built deck has pledged, across printings.")
    inclusion_pct: float | None = Field(description="Share of this commander's decks running it, when known.")
    does: list[str] = Field(description="Which of the listed functions it does (labels).")


class CommanderPageOut(BaseModel):
    total: int = Field(description="Every card that matches, also past the limit.")
    cards: list[str] = Field(description="Oracle ids, in order; look them up in the response's `cards`.")


class CommanderSectionOut(CommanderPageOut):
    id: str
    label: str
    about: str
    relation: Literal["same", "payoff", "enabler"]
    because: list[str] = Field(description="The commander's functions that lead here (labels).")


class CommanderCardsOut(BaseModel):
    synced: bool = Field(description="False until the tags are stored (job `functions.sync`).")
    name: str
    rule: str = Field(description="The deck rule the cards follow, in words.")
    functions: list[CommanderFunctionOut] = Field(description="What the commander does; empty when no function covers it.")
    best: CommanderPageOut = Field(description="Cards doing two or more of these things, best first.")
    sections: list[CommanderSectionOut]
    cards: dict[str, CommanderCardOut] = Field(description="Every listed card, by oracle id.")


def for_commander(name: str, skip: list[str], only: list[str], own: OwnIn, q: str, limit: int) -> CommanderCardsOut:
    return CommanderCardsOut.model_validate(
        function_search.for_commander(name, skip=skip, only=only, own=own, q=q, limit=limit))


class SyncFunctionsInput(BaseModel):
    """Tag every card by what its text does and store the result."""
    refresh: bool = Field(False, description="Check for a newer card file and rebuild even if nothing changed.")


def _run_sync(inp: SyncFunctionsInput, progress: ProgressFn) -> JobResult:
    steps = 0

    def _say(msg: str) -> None:
        nonlocal steps
        steps += 1
        progress(ProgressEvent(steps, None, msg))

    r = card_function_store.sync(refresh=inp.refresh, progress=_say)
    return JobResult(summary=f"{r.cards:,} cards · {r.tags:,} functions {'already current' if r.skipped else 'stored'}",
                     artifacts=[Artifact(kind="json", label="result", data=asdict(r))])


SYNC_FUNCTIONS = register(JobSpec(
    name="functions.sync",
    title="Sync card functions",
    description="Read every card's text from Scryfall's daily card file and store what each card does.",
    input_model=SyncFunctionsInput,
    run=_run_sync,
    scope="catalog",
))
