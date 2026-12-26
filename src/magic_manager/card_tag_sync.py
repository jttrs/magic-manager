"""One refresh of everything the app knows about what a card does: Scryfall
Tagger's card and art tags (:mod:`scryfall_tags`) and the card functions read
from rules text (:mod:`card_function_store`).

Function groups draw on both, so a new set needs both; syncing only one leaves
its cards out of groups without a word.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from . import card_function_store, card_functions, scryfall, scryfall_tags


@dataclass(frozen=True)
class CardTagSync:
    functions: card_function_store.SyncResult
    tags: dict[str, scryfall_tags.SyncResult]    # kind (oracle | art) -> result


def sync(*, refresh: bool = False, progress: Callable[[str], None] | None = None) -> CardTagSync:
    """Sync both, each skipped when already current. When one can't read its data
    the other is still stored, then a ``ScryfallError`` names the one that failed."""
    failed: dict[str, Exception] = {}
    tags = functions = None
    try:
        tags = scryfall_tags.sync_kinds(refresh=refresh, progress=progress)
    except card_functions.SOURCE_ERRORS as e:
        failed["Scryfall's card and art tags"] = e
    try:
        functions = card_function_store.sync(refresh=refresh, progress=progress)
    except card_functions.SOURCE_ERRORS as e:
        failed["Card functions"] = e
    if tags is None or functions is None:
        why = "; ".join(f"{what} couldn't be synced: {e}" for what, e in failed.items())
        rest = "" if len(failed) == 2 else " (the rest is up to date; run it again for this part)"
        raise scryfall.ScryfallError(why + rest) from next(iter(failed.values()))
    return CardTagSync(functions, tags)
