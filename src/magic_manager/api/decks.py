"""Decks surface of the typed API: every playable deck recipe (card pools such as
land packs, scene boxes and most Secret Lair drops are excluded) with its source and
ownership, and one deck's cards with exact printings + owned / pledged / free.

Adapts :mod:`magic_manager.deck_view` (the engine). Card printings reuse the
add-cards ``PrintingOut`` so a deck's cards drop straight into the add-cards
review step ("add this deck / these cards to my collection").
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from .. import addcards, deck_edit, deck_view, printing_policy, recipes
from .ingest import DeckSourceOut, PrintingOut
from .ids import DeckFileName, SetCode
from .jobs import Artifact, JobResult, JobSpec, ProgressEvent, ProgressFn, register


PrintingPolicy = printing_policy.Policy
_POLICY_DOC = ("Which printing stands for the deck's cards: exact = the stored printings; cheapest = any printing, shown at the "
               "cheapest; generic = any printing, shown at the newest standard one. Precons are always exact.")


class DeckSummaryOut(BaseModel):
    slug: str
    name: str
    format: str | None
    deck_type: str = Field(description="What kind of deck: the game format (Commander, Standard, Pauper, Jumpstart…), else the precon product family (Starter / intro, Secret Lair, Land pack…).")
    state: Literal["built", "deconstructed"] = Field(description="'built' when at least one copy is built, else 'deconstructed'.")
    built: int = Field(description="Copies of this recipe kept assembled (cards pledged).")
    slugs: list[str] = Field(description="Every deck row that is a copy of this recipe; `slug` is the representative (a built copy first).")
    origin: Literal["precon", "import", "custom"] = Field(description="precon = MTGJSON product; import = deck-builder URL; custom = hand-built.")
    source: str | None = Field(description="Deck builder for imports (moxfield, archidekt…); precon product type for precons.")
    author: str | None
    set_code: str | None
    set_name: str | None
    released: str | None = Field(description="Product release date (precons) or set release date; ISO.")
    cards: int = Field(description="Card count excluding tokens.")
    value_usd: float = Field(description="Sum of non-token cards at their finish's price.")
    pledged_pct: float = Field(description="Share of non-token card copies currently pledged to this deck (0–100).")
    image_uri: str | None = Field(description="Representative art: the commander, else the priciest card.")
    commanders: list[str] = Field(description="The deck's commander names (two for partners); empty without one.")
    printing_policy: PrintingPolicy = Field(description=_POLICY_DOC)
    file_name: str | None = Field(None, description="MTGJSON deck fileName for precon copies; None for imports / hand-built decks.")


class RecipeOut(BaseModel):
    """One deck recipe: a deck you track (precon copies grouped) or a catalog
    precon / Jumpstart pack you don't own."""
    key: str = Field(description="Your deck's slug, or `fn:<fileName>` for a catalog recipe you don't own.")
    slug: str | None = Field(description="A deck row to open (a built copy first); None when you own no copy.")
    slugs: list[str]
    file_name: str | None = Field(description="MTGJSON deck fileName (precons and Jumpstart packs).")
    name: str
    origin: Literal["precon", "import", "custom"] = Field(description="Where the recipe comes from: a Wizards product (precon or Jumpstart pack), an imported deck, or one you built. Jumpstart is a deck_type, not an origin.")
    deck_type: str = Field(description="Game format or precon product family (see DeckSummaryOut.deck_type).")
    product_type: str | None = Field(description="MTGJSON product type (Commander Deck, Jumpstart…).")
    source: str | None
    author: str | None
    set_code: str | None
    set_name: str | None
    released: str | None
    built: int = Field(description="Copies kept assembled.")
    loose: int = Field(description="Copies broken down (cards loose in your collection).")
    ownership: Literal["built", "loose", "none"]
    pledged_pct: float
    read: bool = Field(description="False = a catalog recipe whose card list hasn't been read yet (run decks.read_recipes); its card facts are unknown.")
    cards: int | None
    value_usd: float | None
    image_uri: str | None
    color: str | None = Field(description="WUBRG letters of the recipe's cards; 'C' = colorless.")
    commanders: list[str] = Field(description="Commander names (two for partners); empty without one, or while the recipe isn't read.")
    have: int | None = Field(description="Recipe cards your free copies cover (each recipe on its own).")
    short: int | None = Field(description="Recipe cards you have no free copy for.")
    status: Literal["build", "close", "far"] | None


class RecipesOut(BaseModel):
    close_short: int = Field(recipes.CLOSE_SHORT, description="A recipe this many cards short or fewer is 'close'.")
    recipes: list[RecipeOut]


class DeckCardOut(BaseModel):
    printing: PrintingOut = Field(description="The stored printing (what a save writes back).")
    shown: PrintingOut | None = Field(None, description="Set when any printing fills this row: the one standing for it "
                                                        "(a pledged copy, else the policy's pick). None = the stored printing itself.")
    shown_finish: Literal["nonfoil", "foil"] | None = None
    keep_exact: bool = Field(False, description="Pinned to its stored printing whatever the deck's policy.")
    owned: int = Field(description="Copies you own that could fill this row (every printing when `shown` is set).")
    board: Literal["main", "side", "commander", "companion", "maybe", "token"]
    finish: Literal["nonfoil", "foil", "either"]
    count: int
    type_line: str | None
    cmc: float | None
    color_identity: list[str]
    pledged_here: int = Field(description="Copies pledged to THIS deck (any finish; every printing when `shown` is set).")
    free: int = Field(description="Copies you own that no deck has pledged (any finish; every printing when `shown` is set).")


class DeckDetailOut(BaseModel):
    deck: DeckSummaryOut
    cards: list[DeckCardOut]
    version_id: int = Field(description="Current version; pass back as expected_version_id when saving.")
    editable: bool = Field(description="False for precons (read-only recipes): copy the deck to edit it.")


class SwapLineOut(BaseModel):
    printing: PrintingOut
    finish: Literal["nonfoil", "foil"]
    qty: int


class SwapOut(BaseModel):
    pull: list[SwapLineOut] = Field(description="Copies to take out of the built deck (they return to the free pool).")
    sleeve: list[SwapLineOut] = Field(description="Free copies to put into the built deck (pledged).")
    short: list[SwapLineOut] = Field(description="Copies the deck needs that you don't have free.")


class BuildPlanOut(BaseModel):
    target: str | None = Field(description="The copy a build would assemble; null when every copy is built.")
    need: int
    covered: int = Field(description="Copies of `need` you have free.")
    short: list[SwapLineOut]
    buildable: bool = Field(description="False when nothing is free and nothing is pledged — a Build would be refused.")


class BuildIn(BaseModel):
    allow_shortfall: bool = Field(False, description="Pledge what's free even if some cards are missing.")


class ActionOut(BaseModel):
    slug: str
    summary: str


class ImportIn(BaseModel):
    deck: DeckSourceOut
    force: bool = Field(False, description="Replace the cards of a deck already imported from this source.")
    ingest_id: int | None = Field(None, description="The Add cards commit that just added this deck's cards: a new deck is linked to it, "
                                                    "so reverting that import removes the deck too.")


class ImportOut(BaseModel):
    slug: str
    duplicate: bool = Field(description="Already imported from this source; `slug` is the existing deck.")
    summary: str


class NewDeckIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    format: str = "commander"
    commander: str | None = Field(None, description="scryfall_id of the commander to seed.")


class CopyIn(BaseModel):
    name: str | None = Field(None, max_length=120)


class DraftCardIn(BaseModel):
    scryfall_id: str
    board: Literal["main", "side", "commander", "companion", "maybe", "token"]
    finish: Literal["nonfoil", "foil", "either"]
    count: int = Field(ge=0, le=999)
    keep_exact: bool = Field(False, description="Pin this card to its printing.")


class DraftIn(BaseModel):
    cards: list[DraftCardIn]


class PreviewIn(DraftIn):
    printing_policy: PrintingPolicy | None = Field(None, description="Judge the draft under this policy; None = the deck's.")


class SaveIn(PreviewIn):
    expected_version_id: int
    name: str | None = Field(None, max_length=120)


class ChangeOut(BaseModel):
    printing: PrintingOut
    board: str
    finish: str
    before: int
    after: int
    pinned: bool | None = Field(description="The row's new keep-exact state when that changed, else None.")


class PreviewOut(BaseModel):
    built: bool
    changes: list[ChangeOut]
    swap: SwapOut | None = Field(description="Physical swap list; only for a built deck.")


class SaveOut(PreviewOut):
    version_number: int | None = Field(description="New version number; null when nothing changed.")
    pulled: int
    sleeved: int


class ViolationOut(BaseModel):
    code: str
    severity: Literal["error", "warning", "info"]
    message: str
    cards: list[str]


class LegalityOut(BaseModel):
    format: str
    legal: bool
    checked_count: int
    violations: list[ViolationOut]


class BracketOut(BaseModel):
    suggested_bracket: int | None = Field(description="Floor (1–4) from Wizards' bracket criteria; None without a commander. Never authoritative.")
    game_changer_count: int
    game_changers: list[str]
    mass_land_denial: list[str]
    extra_turns: list[str]
    two_card_combos: int
    rationale: list[str]
    stale_data: bool
    spellbook_available: bool


class CheckIn(DraftIn):
    combos: bool = Field(False, description="Also ask Commander Spellbook for two-card combos (network).")


class CheckOut(BaseModel):
    format: str | None = Field(description="Format checked; None when the deck has no format (legality not checked).")
    legality: LegalityOut
    bracket: BracketOut | None


class SuggestionOut(BaseModel):
    printing: PrintingOut
    inclusion_pct: float | None
    synergy: float | None
    tags: list[str]
    owned: int = Field(description="Copies owned across every printing of the card.")
    free: int = Field(description="Owned copies no built deck has pledged, across printings.")


class SuggestionsOut(BaseModel):
    commander: str
    cards: list[SuggestionOut]


class RecipeDetailOut(BaseModel):
    recipe: RecipeOut
    ready: bool = Field(description="False = the card list hasn't been read yet; run the decks.read_recipes job.")
    cards: list[DeckCardOut]
    unknown: list[str] = Field(default_factory=list, description="Card names whose printing isn't in the local catalog.")


def recipe_list() -> RecipesOut:
    return RecipesOut(recipes=[RecipeOut(**r) for r in recipes.catalog()])


def recipe_detail(file_name: str) -> RecipeDetailOut:
    d = recipes.recipe(file_name)
    return RecipeDetailOut(recipe=RecipeOut(**d["recipe"]), ready=d["ready"],
                           cards=[DeckCardOut(**c) for c in d["cards"]], unknown=d["unknown"])


# ---------- job: read recipes' card lists ----------

class ReadRecipesInput(BaseModel):
    file_names: list[DeckFileName] = Field(default_factory=list, max_length=500, description="MTGJSON deck fileNames to read.")
    set: SetCode | None = Field(None, description="Read every catalog recipe in this set (code).")


def _run_read(inp: ReadRecipesInput, progress: ProgressFn) -> JobResult:
    names = list(dict.fromkeys(inp.file_names))
    if inp.set:
        names += [fn for fn in recipes.file_names_for_set(inp.set) if fn not in names]
    if not names:
        raise ValueError("Nothing to read: pass file_names or a set with deck recipes.")

    def tick(done: int, total: int, msg: str) -> None:
        progress(ProgressEvent(done=done, total=total, message=msg))

    n = recipes.ensure_read(names, progress=tick)
    return JobResult(summary=f"Read {n} deck recipe{'s' if n != 1 else ''}",
                     artifacts=[Artifact(kind="json", label="recipes", data={"file_names": names})])


READ_RECIPES = register(JobSpec(
    name="decks.read_recipes",
    title="Read deck recipes",
    description="Fetch deck recipes' card lists (MTGJSON), fill card sets with no local prices, and Jumpstart front cards.",
    input_model=ReadRecipesInput,
    run=_run_read,
    scope="shared",
))


def summaries() -> list[DeckSummaryOut]:
    return [DeckSummaryOut(**d) for d in deck_view.deck_summaries()]


def detail(slug: str) -> DeckDetailOut:
    d = deck_view.deck_detail(slug)
    return DeckDetailOut(deck=DeckSummaryOut(**d["deck"]), cards=[DeckCardOut(**c) for c in d["cards"]],
                         version_id=d["version_id"], editable=d["editable"])


def _n(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _lines(rows: list[dict]) -> list[SwapLineOut]:
    pr = addcards.printings_for_ids(r["scryfall_id"] for r in rows)
    return [SwapLineOut(printing=pr[r["scryfall_id"]], finish=r["finish"], qty=r["qty"])
            for r in rows if r["scryfall_id"] in pr]


def _swap(sw: dict | None) -> SwapOut | None:
    return None if sw is None else SwapOut(pull=_lines(sw["pull"]), sleeve=_lines(sw["sleeve"]), short=_lines(sw["short"]))


def _draft(cards: list[DraftCardIn]) -> list[deck_edit.DraftCard]:
    return [deck_edit.DraftCard(c.scryfall_id, c.board, c.finish, c.count, c.keep_exact) for c in cards]


def import_deck(body: ImportIn) -> ImportOut:
    r = deck_edit.import_payload(body.deck.model_dump(), force=body.force, ingest_id=body.ingest_id)
    if r["duplicate"]:
        return ImportOut(slug=r["slug"], duplicate=True, summary="Already in your decks")
    miss = f" · {r['not_found']} cards not found" if r["not_found"] else ""
    swap = f" · {_n(r['swapped'], 'card')} came in as another printing" if r["swapped"] else ""
    return ImportOut(slug=r["slug"], duplicate=False, summary=f"Decklist saved{miss}{swap}")


def build_plan(slug: str) -> BuildPlanOut:
    p = deck_edit.build_plan(slug)
    return BuildPlanOut(target=p["target"], need=p["need"], covered=p["covered"], short=_lines(p["short"]), buildable=p["buildable"])


def build(slug: str, body: BuildIn) -> ActionOut:
    r = deck_edit.build(slug, allow_shortfall=body.allow_shortfall)
    short = sum(s["qty"] for s in r["short"])
    return ActionOut(slug=r["slug"], summary=f"Built — {_n(r['sleeved'], 'card')} pledged" + (f", {short} still missing" if short else ""))


def break_down(slug: str) -> ActionOut:
    r = deck_edit.break_down(slug)
    return ActionOut(slug=r["slug"], summary=f"Broken down — {_n(r['pulled'], 'card')} back in your collection")


def create(body: NewDeckIn) -> ActionOut:
    slug = deck_edit.create_deck(body.name, format=body.format, commander=body.commander)
    return ActionOut(slug=slug, summary=f"Created {body.name}")


def copy(slug: str, body: CopyIn) -> ActionOut:
    new = deck_edit.copy_recipe(slug, name=body.name)
    return ActionOut(slug=new, summary="Copied — edit your copy freely")


def _changes(rows: list[dict]) -> list[ChangeOut]:
    pr = addcards.printings_for_ids(r["scryfall_id"] for r in rows)
    return [ChangeOut(printing=pr[r["scryfall_id"]], board=r["board"], finish=r["finish"], before=r["before"], after=r["after"], pinned=r["pinned"])
            for r in rows if r["scryfall_id"] in pr]


def preview(slug: str, body: PreviewIn) -> PreviewOut:
    p = deck_edit.preview(slug, _draft(body.cards), policy=body.printing_policy)
    return PreviewOut(built=p["built"], changes=_changes(p["changes"]), swap=_swap(p["swap"]))


def save(slug: str, body: SaveIn) -> SaveOut:
    r = deck_edit.save(slug, _draft(body.cards), expected_version_id=body.expected_version_id, name=body.name,
                       policy=body.printing_policy)
    return SaveOut(built=r["built"], changes=_changes(r["changes"]), swap=_swap(r["swap"]),
                   version_number=r["version_number"], pulled=r["pulled"], sleeved=r["sleeved"])


def check(slug: str, body: CheckIn) -> CheckOut:
    r = deck_edit.check(slug, _draft(body.cards), combos=body.combos)
    return CheckOut(format=r["format"], legality=LegalityOut(**r["legality"]),
                    bracket=BracketOut(**r["bracket"]) if r["bracket"] else None)


def suggestions(commander: str) -> SuggestionsOut:
    r = deck_edit.suggestions(commander)
    return SuggestionsOut(commander=r["commander"], cards=[SuggestionOut(**c) for c in r["cards"]])
