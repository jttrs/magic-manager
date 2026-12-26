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


_TAG_NAMES = {"oracle": "Scryfall's card tags", "art": "Scryfall's art tags"}


def sync(*, refresh: bool = False, progress: Callable[[str], None] | None = None) -> CardTagSync:
    """Sync each part, skipped when already current. A part that can't read its
    data doesn't stop the others: they are stored, then a ``ScryfallError`` names
    what failed. Each failure is also said through ``progress`` as it happens."""
    say = progress or (lambda _m: None)
    parts: list[tuple[str, str, Callable]] = [
        (kind, _TAG_NAMES[kind],
         lambda kind=kind: scryfall_tags.sync_kinds([kind], refresh=refresh, progress=say)[kind])
        for kind in scryfall_tags.KINDS]
    parts.append(("functions", "Card functions", lambda: card_function_store.sync(refresh=refresh, progress=say)))
    done, failed = {}, {}
    for key, name, run in parts:
        try:
            done[key] = run()
        except card_functions.SOURCE_ERRORS as e:
            failed[name] = e
            say(f"{name} couldn't be synced.")
    if failed:
        why = "; ".join(f"{name} couldn't be synced: {e}" for name, e in failed.items())
        rest = " (the rest is up to date; run it again for what failed)" if done else ""
        raise scryfall.ScryfallError(why + rest) from next(iter(failed.values()))
    return CardTagSync(done.pop("functions"), done)
