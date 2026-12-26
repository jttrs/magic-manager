"""The card-tag sync job: Scryfall's card and art tags plus card functions.

Thin adapter over :mod:`magic_manager.card_tag_sync` — no engine logic here.
"""
from __future__ import annotations

from dataclasses import asdict

from pydantic import BaseModel, Field

from .. import card_tag_sync
from .jobs import Artifact, JobResult, JobSpec, ProgressEvent, ProgressFn, register


class SyncCardTagsInput(BaseModel):
    """Refresh the stored card tags, art tags and card functions."""
    refresh: bool = Field(False, description="Check for newer Scryfall files and rebuild even if nothing changed.")


def _run_sync(inp: SyncCardTagsInput, progress: ProgressFn) -> JobResult:
    steps = 0

    def _say(msg: str) -> None:
        nonlocal steps
        steps += 1
        progress(ProgressEvent(steps, None, msg))

    res = card_tag_sync.sync(refresh=inp.refresh, progress=_say)
    parts = [(f"{res.functions.cards:,} cards with functions", res.functions.skipped),
             *((f"{r.tags:,} {'card' if kind == 'oracle' else kind} tags", r.skipped) for kind, r in res.tags.items())]
    return JobResult(
        summary=" · ".join(f"{what} ({'already current' if skipped else 'synced'})" for what, skipped in parts),
        artifacts=[Artifact(kind="json", label="result", data=asdict(res))])


SYNC_CARD_TAGS = register(JobSpec(
    name="cards.sync_tags",
    title="Sync card tags",
    description="Download Scryfall's daily card and art tags, and work out what every card does from its rules text.",
    input_model=SyncCardTagsInput,
    run=_run_sync,
    scope="catalog",
))
