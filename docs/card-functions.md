# Card-function catalog

A taxonomy of what a card's text *does* — "triggers when an opponent
sacrifices", "lets you sacrifice on demand for free", "sacrifices itself" —
that works in both directions:

1. **Read a card, tag it.** `card_functions.tag(card)` returns every function
   the card performs, each with the clause or sentence that earned it.
2. **Find cards by function.** Each function carries Scryfall search terms;
   `parity` proves the query returns every card the local matchers tag.

Data: [`config/card_functions.toml`](../config/card_functions.toml). Engine:
`src/magic_manager/card_functions.py`. Corpus: Scryfall's `oracle_cards` bulk
file (one row per card, face text included; fetched once a day through the
Scryfall wrapper). It is independent of the 12 Tagger *function roots*
(`config/function_tags.toml`); Tagger is used here only to measure coverage.

## 1. Why a method, not a regex

A naive search misses cards. The Squall, SeeD Mercenary deck search that
started this found every one of these traps:

| Trap | Example | Rule |
|---|---|---|
| Reminder text mentions the word | Moonstone Eulogist's Blood token reminder | drop `( … )` before matching |
| Granted abilities live in quotes | Nazgûl Battle-Mace: `has "Whenever an opponent sacrifices…"` | quoted abilities are their own sentences (single quotes inside quotes too: Old-Growth Troll) |
| One trigger, several events | Syr Konrad: `dies, or … leaves your graveyard, …` | a trigger's condition runs to the first comma outside a list or `, or` chain |
| The card names itself | `Whenever you sacrifice Kingpin or another creature` | the card's full, face and short name → `CARDNAME` |
| Self-only triggers | Ordeal: `When you sacrifice this Aura` | per-function `exclude` with a reason; `this … or another` is kept |
| Old and new templates | `enters the battlefield` vs `enters` | folded to `enters` |
| Keyword-only behaviour | evoke, annihilator, casualty | `keyword` scope, plus the keyword word in a sentence (granted: `has casualty 2`) |
| Rules nuance | "Whenever you **play** a land" doesn't fire when a card is *put* onto the battlefield | recorded as an exclude or ignore with its reason |

So every function is authored from the real corpus and measured, not guessed.

## 2. Normalized text (what matchers see)

`normalize(card)` is the one rule; patterns are case-insensitive Python regex.

- **sentences** — every sentence of every face, quoted abilities split out (the
  host keeps a `"ABILITY"` placeholder).
- **clauses** — `(sentence, condition)` for each `Whenever` / `When` / `At`
  trigger, cut at the first comma not inside a serial list (`a creature,
  artifact, or land`) or an `, or` chain.
- **keywords** — Scryfall's `keywords`, lowercased.

A rule names its `scope`: `clause`, `sentence` or `keyword` (in the
wording check a keyword only explains a sentence that names it — a card's echo
never covers an unrelated sacrifice sentence). An `exclude`
applies to units of its own scope that it matches, so a card with a self-only trigger *and* a real
one still gets the tag.

## 3. The catalog

```toml
[[family]]                       # one per area; owns the probe
id = "sacrifice"
probe = 'sacrific'               # broad recall regex
ignore = [{ scope = "sentence", pattern = '…', reason = "…" }]

[[function]]
id = "sacrifice.trigger.opponent"   # <family>.<group>.<leaf>
label = "Triggers when an opponent sacrifices"
role = "payoff"                  # payoff | enabler | outlet | group
match = [{ scope = "clause", pattern = '…' }]
exclude = [{ scope = "clause", pattern = '…', reason = "…" }]
implies = ["…"]                  # a tag here also means these
scryfall = ['o:/opponents? sacrifices?/']   # OR'd; the search side
tagger = ["opponent-sacrifice-matters"]     # Tagger slugs to cross-check
tagger_known_misses = { "Card" = "why it is not this function" }
pairs_with = ["sacrifice.forces"]           # synergy edges (enabler ↔ payoff)
[function.examples]
must = ["…"]                     # golden: must be tagged
must_not = ["…"]                 # golden: must not be tagged
```

A tag also tags its declared ancestors and its `implies` targets (a "whenever a
player sacrifices" trigger also fires when *you* sacrifice; a symmetric edict
also makes opponents sacrifice). The evidence's `via` names the source.

### Functions so far

| Family | Group | Functions |
|---|---|---|
| sacrifice | trigger (payoff) | `you`, `opponent`, `any_player` (implies both), `this_turn`, `self` (when it is sacrificed) |
| | outlet | `activated` (+ `.free`), `spell_cost`, `optional`, `required` |
| | forces (enabler) | `each_player` (implies `opponent`), `opponent`, `target_player`, `punisher` |
| | self (enabler) | `activated` (Treasure-style, fetch lands), `drawback` (end step, upkeep, evoke, echo, blitz …) |

Next families (see docs/future-work.md): dies, graveyard (leave / enter
from), land (landfall, land to graveyard).

## 4. Method: authoring or extending a function

1. **Mine.** `uv run python scripts/function_mine.py --probe '<broad regex>'`
   (or `--family F` once it exists) clusters every hit by wording shape — the
   trigger condition plus the piece holding the hit, with numbers, mana,
   object words and names folded — with an example card each.
2. **Write rules** for the shapes that are the function; give each shape that
   isn't an `ignore` (family) or `exclude` (function) with its reason.
3. **Golden examples** from the mined clusters: typical cards, edge cases, and
   near-misses as `must_not`. Rebuild the offline fixture:
   `uv run python scripts/function_fixture.py`.
4. **Coverage.** `uv run python scripts/function_coverage.py --family F` until
   clean (exit 0; 1 = needs attention, 2 = bad catalog/invocation, 3 = a data
   source couldn't be read, nothing checked): zero unexplained shapes, every
   golden example right, every Tagger miss fixed or listed in
   `tagger_known_misses`, every listed Tagger slug still exists. An exclude
   says what a sentence is *not*; a sentence that only an exclude matched, on a
   card with no tag in that family, counts as unexplained. A Tagger slug is checked
   against everything the functions that list it catch together (Tagger's tags
   are broader than one function).
5. **Parity.** `… --scryfall` runs each function's query (rate-limited,
   cached): *missing from query* must be zero. Query-only cards are expected —
   Scryfall's `o:` text still contains reminder text and can't tell a
   self-only trigger apart.
6. Read the precision sample in the report (seeded) and fix anything that
   doesn't belong.

## 5. Scryfall query notes

- Terms are OR'd and suffixed with `game:paper -t:token -t:emblem` (the same
  corpus `corpus()` reads).
- Scryfall regex `o:/…/` matches oracle text including reminder text; `~`
  stands for the card's name in `o:"…"` (use a quoted term for that).
- Prefer broad terms (`o:/opponents? sacrifices?/`): the local matchers are
  the precision side.
