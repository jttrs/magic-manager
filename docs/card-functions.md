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
Scryfall wrapper). Most of the app's *function groups* (Ramp, Removal, … —
`config/function_tags.toml`) are defined by these ids, so renaming or removing one
means updating that file (a test checks), and a group naming a new id stays on its
Tagger tags until the next `mm functions sync`. In this catalog Tagger only measures coverage.

## 1. Why a method, not a regex

A naive search misses cards. The Squall, SeeD Mercenary deck search that
started this found every one of these traps:

| Trap | Example | Rule |
|---|---|---|
| Reminder text mentions the word | Moonstone Eulogist's Blood token reminder | drop `( … )` before matching |
| Granted abilities live in quotes | Nazgûl Battle-Mace: `has "Whenever an opponent sacrifices…"` | quoted abilities are their own sentences (single quotes inside quotes too: Old-Growth Troll) |
| One trigger, several events | Syr Konrad: `dies, or … leaves your graveyard, …` | a trigger's condition runs to the first comma outside a list or `, or` chain |
| The card names itself | `Whenever you sacrifice Kingpin or another creature` | the card's full, face and short name → `CARDNAME` (not before "target": the card Exile says "Exile target …") |
| Legends use a shorter name | `Zurgo has indestructible`, `Captain Kirk enters`, but Sliver Queen's `Sliver creature token` | a legend's opening words, or its title and surname → `CARDNAME`, only where they stand alone as a name (not `a Sliver card`, `Nissa's Chosen`, a keyword such as Flash Thompson's flash) |
| Self-only triggers | Ordeal: `When you sacrifice this Aura` | per-function `exclude` with a reason; `this … or another` is kept |
| Old and new templates | `enters the battlefield` vs `enters` | folded to `enters` |
| Keyword-only behaviour | evoke, annihilator, casualty | `keyword` scope, plus the keyword word in a sentence (granted: `has casualty 2`) |
| Rules nuance | "Whenever you **play** a land" doesn't fire when a card is *put* onto the battlefield | a separate function (`land.play_trigger`), not landfall |
| One function, two sentences | Ghouls' Night Out: `…cards in graveyards…` then `Put them onto the battlefield` | `text` scope: the whole face, one sentence per line |
| Land types, not "land" | Farseek: `a Plains, Island, Swamp, or Mountain card`; Baru: `Whenever a Forest enters` | name the basic and common land types beside `land` |
| Lowercase triggers | `has "…" and whenever a creature you control dies, …` | `whenever` / `when` start a clause in any case |
| Adjective runs | `another nontoken, nonartifact creature you control dies` | a comma before `non-…` stays inside the condition |

So every function is authored from the real corpus and measured, not guessed.

## 2. Normalized text (what matchers see)

`normalize(card)` is the one rule; patterns are case-insensitive Python regex.

- **sentences** — every sentence of every face, quoted abilities split out (the
  host keeps a `"ABILITY"` placeholder).
- **clauses** — `(sentence, condition)` for each `Whenever` / `When` / `At`
  trigger (any case), cut at the first comma not inside a serial list (`a
  creature, artifact, or land`), an `, or` chain or a `non-…` adjective run.
- **text** — the whole face, one sentence per line, for a function stated
  across sentences (`[^\n]*\n` steps one sentence).
- **keywords** — Scryfall's `keywords`, lowercased (card-wide).

Each **face** of a multi-face card is judged on its own: its sentences, its
whole text and its own type line (`card_faces`). A rule never joins one face's
sentence to the other's, and a creature // land card is judged as a creature on
its creature face only.

A rule names its `scope`: `clause`, `sentence`, `keyword` or `text` (in the
wording check a keyword only explains a sentence that names it — a card's echo
never covers an unrelated sacrifice sentence — and a `text` match only explains
the sentences it spans). An `exclude`
applies to units of its own scope that it matches, so a card with a self-only trigger *and* a real
one still gets the tag.

## 3. The catalog

```toml
[[family]]                       # one per area; owns the probe
id = "sacrifice"
probe = 'sacrific'               # broad recall regex
# example = a real card that ONLY this ignore explains (its golden; required)
ignore = [{ scope = "sentence", pattern = '…', example = "Card", reason = "…" }]

[[function]]
id = "sacrifice.trigger.opponent"   # <family>.<group>.<leaf>
label = "Triggers when an opponent sacrifices"
role = "payoff"                  # payoff | enabler | outlet | group
match = [{ scope = "clause", pattern = '…' }]
exclude = [{ scope = "clause", pattern = '…', reason = "…" }]
# any match / exclude / ignore rule may add type = '…': a regex over the
# face's type line (case-insensitive, like every pattern) that must also match, e.g.
# type = '^(?!.*\bland\b).*\bcreature\b' for a mana creature
implies = ["…"]                  # a tag here also means these
scryfall = ['o:/opponents? sacrifices?/']   # OR'd; the search side
tagger = ["opponent-sacrifice-matters"]     # Tagger slugs to cross-check
tagger_known_misses = { "Card" = "why it is not this function" }   # or a table, below
pairs_with = ["sacrifice.forces"]           # synergy edges (enabler ↔ payoff)
[function.examples]
must = ["…"]                     # golden: must be tagged
must_not = ["…"]                 # golden: must not be tagged
```

Long lists of known misses go in one table per function at the end of the
file, each reason quoting the card's wording:

```toml
[tagger_known_misses."land.put.search"]
"Growth Charm" = "its modes name other cards (\"• Rampant Growth\") — no searchable wording of its own"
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
| dies | trigger (payoff) | `yours`, `opponent`, `any` (implies both), `self` (+ undying, persist, modular, afterlife …), `attached`, `damaged` (a creature dealt damage this turn), `delayed` ("when that creature dies this turn" on a creature the card marks), `this_turn` (morbid; cards "put there from the battlefield this turn"; gravestorm), `doubler` |
| graveyard | leave (payoff) | `yours`, `opponent`, `this_turn`, `enters_from`, `cast_from` |
| | return (enabler) | `battlefield` (+ `.small`, mana value ≤ N — Squall; cards "in/of" an opponent's graveyard), `hand`, `library` (incl. shuffling a graveyard with other zones into a library), `search` |
| | self | `return` (unearth, dredge …), `cast` (flashback, escape …), `ability` (works while in the graveyard) |
| | other | `cast_from`, `exile.cost` (delve, escape, collect evidence), `exile.yours`, `exile.hate` (incl. a whole graveyard: "exile all opponents' graveyards", cards "in" a graveyard), `copy` |
| land | landfall (payoff) | `yours`, `opponent`, `any` (implies both), `this_turn`, `doubler` |
| | play | `play_trigger` (*plays* a land — not landfall), `play.extra`, `play.from_graveyard`, `play.from_elsewhere` |
| | put (enabler) | `from_hand`, `search` (+ `.fetch`; Lander tokens count), `from_graveyard`, `revealed` |
| | to graveyard | `to_graveyard` |
| tokens | create (enabler) | `creature` (+ amass, afterlife, fabricate, mobilize, recruit, endure, living weapon …; symmetric effects that can give you the token — "each player creates", "each player who …", "whenever a player …, that player creates"), `noncreature` (Treasure, Clue, Food, Role … + investigate, incubate), `copy` (+ populate, embalm, encore, myriad, offspring …) |
| | trigger (payoff) | `created` (a token enters / you create one), `leaves` |
| | matters (payoff) | `anthem`, `count`, `affects` (targets, untaps, replaces or triggers on your tokens) |
| | doubler | `double` (twice / plus one / copy each token) |
| counters | place (enabler) | `self` (+ adapt, evolve, outlast, explore, connive, endure, undying …), `others` (+ bolster, backup, mentor, support, amass, incubate, Mutagen tokens …) |
| | payoff | `trigger` (counters are put on), `matters` (with counters on it, for each counter) |
| | outlet / other | `remove` (a cost), `move` (counters of any kind, incl. a leaving creature's counters onto another), `double`, `proliferate` (+ "another counter of each kind") |
| removal | target (enabler) | `destroy`, `exile` (not blink, which returns it), `damage` (burn that can hit a creature, incl. "choose target …, then … damage to that creature"), `shrink` (-N/-N, +N/-N, -1/-1 counters), `bounce` (to hand, or tuck onto or into a library; airbend), `lock` (an Aura, or a lasting effect, that leaves it in play but useless — can't attack or block, doesn't untap, loses its abilities: Pacifism, Claustrophobia, Darksteel Mutation; Dungeon Geists while it stays in play), `fight` (fight and bite), `combat` (kills what it blocks or is blocked by — Basilisks, Cockatrice, Wall of Tears) — each incl. auras that act on the creature they enchant and "each opponent exiles/returns one they control" |
| | wipe (enabler) | `destroy`, `exile`, `damage`, `shrink`, `bounce` — all or each (or each one an opponent controls), incl. overload |
| draw | you (enabler) | `one` (a card, incl. cycling, blitz, "target/each player draws a card"), `many` (two or more, X, that many, a card for each), `engine` (a recurring trigger or an ability that doesn't use the card up), `clue` (investigate, Clue tokens), `monarch` (you become the monarch) |
| | other enablers | `loot` (draw then discard, discard then draw — incl. across two sentences and an additional-cost discard —, connive, learn, recruit, Blood tokens), `wheel` (a hand discarded, shuffled or exiled — or any number of cards from it — then a new one drawn), `others` (another player draws: target/each opponent, a controller or owner, gift a card, an opponent becomes the monarch) |
| | matters (payoff) | `you` (whenever you draw, your second/third card, cards drawn this turn), `replace` (a replacement on your draws: draw two instead, look first), `opponent` (whenever an opponent draws, cards opponents drew this turn) |
| ramp | mana (enabler) | `creature` (mana dorks), `rock` (mana artifacts), `other` (enchantments, planeswalkers, battles) — each a mana ability with a cost, incl. the mana half one sentence later; `extra` (doublers: twice as much, an additional mana when tapped), `trigger` (mana from a trigger, saga chapter, firebending), `untap` (untap lands), `treasure` (Treasure, Gold, Powerstone), `spawn` (Eldrazi Spawn/Scion) |
| | ritual | `ritual` (an instant or sorcery that adds mana, incl. "at the beginning of your next main phase") |
| | land (enabler) | `put` (a land onto the battlefield: search, reveal, from a graveyard, Lander / land tokens; fetch-two lands count, a one-land fetchland doesn't), `extra` (extra land drops, lands from hand onto the battlefield) |
| | reduce | `reduce` (other spells or abilities cost {N} less; not self-discounts or taxes) |
| counter | spell (enabler) | `any` (any target spell, no tax — incl. "counter all other spells" and a counter of any target spell that resolves after a vote, a flip or a reveal), `tax` ("unless its controller pays" mana, life or a card), `narrow` (a type, colour, mana value, or a spell that targets something, however it resolves), `lock` (a permanent that counters spells as they're cast: Chalice, Nullstone Gargoyle, Ice Cave), `bounce` (a spell returned, tucked or exiled — "exile any number of target spells" — without being countered) |
| | ability (enabler) | `ability` (activated or triggered abilities, incl. "each spell and ability … counter it") |
| | matters (payoff) | `matters` (a spell or ability you control counters, or would counter, a spell) |
| protect | give (enabler) | `untargetable` (hexproof, shroud, ward, protection from; counters or taxes what targets them; Royal Role), `indestructible` (+ regenerate, shield counters, umbra armor, "would be destroyed … instead"), `phase` — for your other permanents, a target, or what it enchants or equips |
| | self (enabler) | `untargetable`, `indestructible`, `phase` — the same three for the card itself |
| | you (enabler) | `you` (you have hexproof or protection, can't lose the game or life, your life total can't change) |
| | prevent (enabler) | `fog` (all combat damage, or all damage to your side, for a turn), `shield` (damage to you, a target or your permanents), `self`, `source` (one creature or source: Maze of Ith), `redirect` (dealt to something else instead) |
| | uncounterable (enabler) | `self` (can't be countered, split second), `spells` (your other spells) |
| tutor | find (enabler) | `any`, `creature` (or a creature type, Wizardcycling, transfigure), `artifact` (Equipment, Vehicle …), `enchantment` (Aura, Shrine …), `spell` (instant, sorcery, Lesson …), `permanent` (planeswalker, battle, any permanent), `land` (landcycling, Lander tokens), `named` (by name, copies of itself, partner with), `limited` (any type, by mana value, colour or keyword; transmute) |
| | to (enabler) | `hand`, `top`, `battlefield` (nonland — lands are `land.put.search`), `graveyard`, `exile` — where the card found goes |
| | other enablers | `wish` (from outside the game, learn), `opponent` (search an opponent's library: Bribery, Jester's Cap), `strip` (every copy from graveyard, hand and library: Surgical Extraction), `hate` (stops or takes over searches) |
| | matters (payoff) | `matters` (a library is searched or shuffled; cards that act while you search) |
| blink | others (enabler) | `now` (exile and return at once: Cloudshift), `delayed` (at the next end step, upkeep or combat, a bank that gives the cards back, or your own permanent exiled until this leaves) |
| | self (enabler) | `self` (exiles itself and comes back: Aetherling, Norin) |
| | rebuy (enabler) | `permanent` (your permanents back to hand, as an effect or a cost; ninjutsu, sneak, web-slinging), `land` (bounce lands, land-return costs) |
| | enter triggers (enabler) | `double` (Panharmonicon), `stop` (Torpor Orb) |
| | matters (payoff) | `matters` (your permanents leave, are exiled from the battlefield, or enter from exile; revolt, void) |
| discard | opponent (enabler) | `theirs` (they choose: Mind Rot), `pick` (you see the hand and choose: Duress), `random` (Hymn to Tourach), `unless` (discard or something worse: Torment of Hailfire) |
| | each (enabler) | `each` (every player, you included: Windfall, Necrogen Mists) |
| | you (outlet / enabler) | `free` (the whole cost is discarding: Wild Mongrel), `paid` (with mana or tapping), `cast` (additional, alternative and keyword costs; jump-start, retrace), `effect` (loots, rummages, connive, Blood tokens, dumping your hand) |
| | matters (payoff) | `you` (Surly Badgersaur), `opponent` (Waste Not), `self` (madness, mayhem, "when you discard this card") |
| | empty (payoff) | `you` (hellbent), `opponent` (an opponent has no cards in hand, or can't discard) |
| mill | enablers | `opponent` (opponents or a target player mill: Ruin Crab, Mind Funeral), `each`, `you` (Stitcher's Supplier, dredge), `exile` (exiles from an opponent's library: Ulamog), `surveil`, `dig` (look or reveal, the rest to your graveyard: Grisly Salvage; explore, manifest dread) |
| | matters (payoff) | `yours` (cards reaching your graveyard: Sidisi), `opponent` (Bloodchief Ascension, "eight or more cards in their graveyard", Bruvac), `surveil` (surveil or explore triggers), `self` (Narcomoeba, Gaea's Blessing) |
| | empty (payoff) | `empty` (Laboratory Maniac, Thassa's Oracle) |
| lifegain | enablers | `gain` (you, or a player you target), `gain.engine` (a source you can use again and again: Soul Warden, Campfire), `drain` (another player loses life or takes damage and you gain: Gray Merchant, Lightning Helix, extort), `food`, `set` (sets, doubles or swaps life totals), `more` (Rhox Faithmender), `stop` (can't gain, or loses instead), `others` (Swords to Plowshares) |
| | lifelink (enabler) | `lifelink.self`, `lifelink.give` (other creatures, spells or tokens) |
| | payoffs | `matters` (whenever you gain, gained this turn), `total` (a high life total: Serra Ascendant) |
| evasion | self (enabler) | the card itself: `self.flying`, `self.menace`, `self.trample`, `self.hard` (fear, intimidate, shadow, skulk, horsemanship, landwalk, or only some creatures can block it), `self.unblockable` (also damage "as though it weren't blocked") |
| | give (enabler) | the same five for other creatures: `give.flying`, `give.menace` (and suspect), `give.trample` (and Monster Roles), `give.hard` (and the Ring tempting you), `give.unblockable` |
| | enablers | `tokens` (creature tokens with an evasion keyword), `falter` (creatures can't block: Falter, Goblin Heelcutter) |
| | matters (payoff) | `matters` (creatures with flying, trample or the like; attacks and isn't blocked) |
| haste | self (enabler) | the card itself: `self.has` (printed, gained or a haste counter), `self.mechanic` (dash, blitz, riot, unearth, suspend on a creature) |
| | give (enabler) | `give.team` (all your creatures, or all of one kind: Hammer of Purphoros), `give.one` (a target, enchanted or equipped creature, or an animated land, including earthbend and awaken: Boots of Speed), `give.stolen` (gain control, then haste: Traitorous Instinct), `give.entering` (a creature it returns, puts into play or lets you cast, or another that enters: Ogre Battledriver), `give.abilities` ("as though it had haste": Thousand-Year Elixir) |
| | tokens (enabler) | `tokens` (hasty creature tokens, and encore) |
| | matters (payoff) | `matters` (creatures with haste, or creatures that attack or deal damage the turn they arrive) |
| anthem | static (payoff) | `static.all` (your creatures get +N/+N while it's in play: Glorious Anthem), `static.kind` (only one kind of them, by type, colour, attacking, legendary, flying: Goblin Chieftain) |
| | turn (payoff) | `turn.all` (your creatures get +N/+N for a turn: Overrun), `turn.kind` (one kind of them, including attacking creatures and battle cry: Trumpet Blast) |
| | other (payoff) | `shared` (all creatures, or all of a kind, whoever controls them: Crusade), `base` (sets your creatures' base power: Mirror Entity), `double` (doubles their power: Unnatural Growth), `keyword` (your team has first strike, double strike, vigilance, deathtouch or reach: Serra's Blessing) |
| burn | damage (enabler) | `damage.target` (any target, or a player you choose: Lightning Bolt, Lava Spike), `damage.each` (each opponent or every player: Guttersnipe, Earthquake), `damage.that` (a player it names — the defending player, "that player", a permanent's controller: Sulfuric Vortex, Smash to Smithereens) |
| | lose life (enabler) | `lose.target` (Sign in Blood), `lose.each` (Corpse Knight, Gray Merchant, extort, Wicked Roles), `lose.that` (Bitter Downfall, afflict) |
| | enablers | `engine` (any of these on a recurring trigger, or an ability that doesn't use the card up: Prodigal Sorcerer; not a trigger that lasts one turn, an exhaust or power-up ability, or one that sacrifices the card), `more` (extra, double or triple damage or life loss: Torbran, Fiery Emancipation, Wound Reflection) |
| | matters (payoff) | `matters` (an opponent loses life or is dealt damage, or did this turn; bloodthirst, spectacle, speed: Exquisite Blood) |

`pairs_with` links enablers to payoffs across families: outlets and edicts →
dies triggers, self-sacrifice → graveyard returns, land to graveyard → land
recursion, token makers → token payoffs and sacrifice outlets, counter
placement → counter payoffs, doublers and proliferate, removal that kills
(destroy, damage, -X/-X, fight, combat, and their wipes) → dies triggers. The commander report
(§6) follows these edges.

Tagger cross-check for tokens and counters: Tagger's tags span several of our
leaves (`gains-p1-p1-counters` = "this creature gets counters", including "each
creature you control"), so their slugs sit on the group (`tokens.create`,
`counters.place`) or on every function they span. `synergy-token` is not
used: it mixes populate, Clue/Food payoffs and nontoken wipes.

Removal: effects on your own permanents (blink, a cost, a drawback), damage
to players only, moving cards in a graveyard or exile, and back-references to
a permanent the card already chose (a kicker's extra -2/-2) are family
`ignore`s; edicts are `sacrifice.forces`. An ignore only explains a probe hit
for the coverage report — `tag()` never reads it — so where a match rule can
also reach that shape, the rule carries its own guard or `exclude` (graveyard
targets and blink returns in `exile`, prevention and damage to your own
creatures in `damage`, your own creatures shrinking in `wipe.shrink`), each
pinned by a `must_not` golden. Tagger's `removal` is a parent with
no direct taggings and `spot-removal` is far broader than removal, so the
cross-check uses the leaf slugs (`removal-destroy`, `removal-exile`,
`removal-bounce`, `removal-tuck`, `removal-toughness`, `removal-fight`,
`burn-creature`) on both groups, plus `sweeper` on `removal.wipe` and on
`sacrifice.forces` (edict wipes).

Burn: a card that can hit a creature or a player ("any target") is both
`removal.target.damage` and `burn.damage.target`; a drain is both
`lifegain.drain` and `burn.lose`. Combat damage, your own life loss, damage
to you, and damage that is prevented, redirected or replaced are family
`ignore`s. Known gaps, listed as Tagger misses: a permanent handed to an
opponent that damages its controller (Jinxed Idol), a life payment ("unless
that player pays 3 life"), cards that name another card, and effects that set a
player's life total (Magister Sphinx). Tagger's
`burn-player`, `burn-player-each`, `burn-any` and `opponent-loses-life` overlap, so
all four sit on every `burn.damage` function and the last also on `burn.lose`.

Locking down (`removal.target.lock`): Tagger's `pacifism` also holds effects on
every creature (Light of Day) and stolen creatures; those are known misses.

Draw: "target player" and "each player" draw count as you drawing too
(`draw.you.one`/`many`) and as `draw.others`, since the target is usually you
and a symmetric draw feeds you. Impulse (look at or exile the top and put
or play it) isn't drawing. Replacements on another player's draws, draw hate
("can't draw more than one card"), the draw step as timing, and
back-references ("for each card drawn this way") are family `ignore`s.
Tagger's `pure-draw` sits on `draw.you` (Clues and cycling are under it,
so they're `draw.you.clue` and a cycling keyword rule); `loot` + `rummage` on
`draw.loot`; `wheel-symmetrical`, `wheel-one-sided`, `miniwheel` on
`draw.wheel`; `force-draw` on `draw.others`; `repeatable-clues` on
`draw.you.clue`; `draw-matters` on the payoff group and
`second-draw-matters` on `draw.matters.you`. `draw.you.one`, `many` and `engine` carry no slug: Tagger's
`cantrip`, `burst-draw` and `repeatable-pure-draw` judge the whole card (a
draw in the sentence after a trigger, impulse as burst draw, the monarch as
repeatable), which a one-sentence rule can't see; the parent's check
covers recall.

Ramp: mana beyond your land drop. A pure land's own mana ability isn't ramp
(every land taps for mana), nor are mana for another player (group hug,
`Eladamri's Vineyard`), a land to hand or the top of the library (selection),
a card cheating in one of several permanent types ("creature or land card"),
the opponent's Treasure or land as compensation (`An Offer You Can't
Refuse`), a self-discount ("this spell costs {2} less"), a tax, and the mana
ability an instant or sorcery grants a land or token (the spell is judged on
its own effect) — family `ignore`s. The mana permanents split by type with a
rule `type` condition: the same wording is a mana creature, rock or other
permanent by its type line, and a ritual is an instant or sorcery whose mana
comes from no ability or trigger. Tagger's `mana-producer`, `mana-dork` and
`mana-rock` sit on `ramp.mana` (`mana-dork` / `mana-rock` also on their
leaves), `mana-increaser` on `ramp.mana.extra`, `ritual` on `ramp.ritual`,
`land-ramp` + `extra-land` on `ramp.land` (and each on its leaf),
`cost-reducer` on `ramp.reduce`; Treasure, Spawn and untap live under
`ramp.mana` so Tagger's `mana-producer` counts them.

Counterspells: putting a spell or ability off the stack. "Can't be
countered" is protection, not countering, and so are ward-like triggers
("whenever this becomes the target of a spell, counter it unless…"); a card
that counters itself or your own spells (Temporal Extortion, Grandmother
Goby, Blood Funnel), a payoff for your own spells being countered, and
"…counter that spell instead" upgrades are family `ignore`s. Tagger's
`counterspell`, `counterspell-soft`, `counterspell-automatic` sit on
`counter.spell` and their leaves `any`, `tax`, `lock`; its type and colour
tags (`counterspell-creature` …) on `narrow`; `counterspell-ability` on
`ability`; `counterspell-bounce` and `-tuck` on `bounce` (Tagger also puts
Remand-style counters there, which we keep under `any`); `synergy-counterspell`
on `matters`. A lock on one kind of spell (Nullstone Gargoyle) is `lock`, not
`narrow`.

Protection: split by who is kept safe (`give`, `self`, `you`) and how. Blinking
a creature to save it is the `blink` family. Family `ignore`s: taking protection away,
a token made with the keyword, phasing out an opponent's permanent, damage a
card's own source would deal (a drawback), and "the same is true for hexproof,
…" keyword lists. An ability granted in quotes (`Creatures you control have
"Ward {2}"`) is the next line of the text, so the `give` rules read across the
line and the `self` rules for keyword lines, regeneration, ward-like
triggers and damage prevention refuse a line that follows `"ABILITY".`
Tagger's
`gives-*` tags sit on `give`, `ward` on `self.untargetable`,
`gives-player-*` on `you`, `damage-prevention` on `prevent`, `fog` on its leaf
and `gives-uncounterable` on `uncounterable.spells`. Its `gains-*`,
`regenerates-self` and `damage-prevention-self` also hold cards that protect
others, and `protects-*` holds blink, so they aren't used.

Tutors: two axes, so a card usually has one `find` and one `to` tag
(Enlightened Tutor: artifact, enchantment, top). Only your own search counts,
or one each player or a target player makes; a search given to an opponent as
compensation (Path to Exile, Ghost Quarter) is a family `ignore`, as is "if
you search your library this way". "That creature's controller may search"
counts: those cards go on your own creatures (Pattern of Rebirth). A
destination may stand in a later sentence of the same ability, never in a new
trigger, saga chapter, mode or cost line. Looking at the top few cards is not a
search. A creature type is any capitalized word before "card" that isn't an
artifact, enchantment, land or spell type, matched case-sensitively
(`(?-i:[A-Z][a-z]+)`). Tagger's `tutor-<type>` tags sit on the matching
`find` leaf, `tutor-to-<zone>` on the `to` leaf, and both also on
`tutor.opponent`, since Tagger doesn't separate whose library it is;
`tutor-card` is shared by `any` and `limited` (transmute).

Blink: a target "creature" counts even when the card doesn't say "you
control" (Flickerwisp), since you can aim it at your own; one that names an
opponent's doesn't. Family `ignore`s: coming back transformed (sagas, the
Origins planeswalkers), coming back from the graveyard, and exile that lasts
until the card leaves (Oblivion Ring is `removal.target.exile`) — unless it
exiles your own (Worldgorger Dragon), which is `delayed`, signed off in the
baseline. `matters` wants a zone: "put into exile" with no "from the
battlefield" or "you control" (Stonebinder's Familiar) isn't tagged. Tagger's
`flicker-*` tags sit on `blink.others`, `flicker-slow` and
`flicker-creature` also on `blink.self`, `alternate-cost-bounce` on
`blink.rebuy`, `hate-etb` on `blink.stop` and `leaves-battlefield-trigger` on
`blink.matters`.

Discard: "discards" (third person) is another player, "discard" is you, which is
how the two sides are told apart. "Target player draws, then discards" (Careful
Consideration) counts as your own loot. Family `ignore`s: a card that discards
itself as its own cost (channel), ward costs, and wording
that only counts the cards just discarded. Exile from hand (Brain Maggot),
hand-size counting (Nyxathid) and "put into a graveyard from anywhere" triggers
(Syr Konrad) aren't discard; they're listed as Tagger known misses.

Mill: "mills" is another player, "mill" is you, as with discard. Keywords whose
milling is only in reminder text count: rad counters (by who gets them), dredge,
explore, Map tokens, manifest dread and "empower Jace" (surveil). Family
`ignore`s: exile-instead replacements, cards moved from exile, searching a card
into the graveyard (`tutor.to.graveyard`), and wording that only counts the
cards just milled. Exiling from your own library is not mill.

Lifegain: "gains" is another player, "gain" is you, and "target player gains"
counts as yours, since you can aim it at yourself. Food, lifelink and extort
gain life only through reminder text, so each has its own function rather than
`gain`. Low-life cards ("5 or less life") and damage that can't kill you
(`protect.you`) aren't lifegain.

Evasion: `self` is the card, `give` is anything else, including a land or
artifact it animates; a card that animates itself is `self`. "Can't be blocked by
more than one creature" doesn't count, since one blocker still stops it, and
neither does "can't attack or block", which is removal. Protection from creatures
or players is left to `protect`. Cards that hit, count or exclude fliers without
rewarding yours (Earthquake, Moat) are an `ignore`. Tokens another player gets
(Swan Song) don't count. An ability a card grants in quotes ("Enchanted creature
has 'This creature gains flying'") is `give`, not `self`. Rewards for unblocked
attackers are `matters`, but Ninjutsu and Sneak aren't tagged: their need for an
unblocked attacker is only in reminder text.

Haste: `self` is the card, `give` is anything else, and one card can be both.
Dash, blitz, riot, unearth and suspend give haste only through reminder text, so
they have their own function, `self.mechanic`; suspend and unearth count only on
creatures. Earthbend and awaken animate a land the same way, so they are
`give.one`. A card that grants one of these (Henzie, Rhythm of the Wild) is `give`,
except suspend, which mostly delays a card (Jhoira of the Ghitu) and is an `ignore`.
A pronoun ("It gains haste") follows what it refers to: a stolen creature, one
just put into play, a token, a target, or the card. Checking for haste without
rewarding it, "can't be blocked except by creatures with haste" (evasion), and
counters on creatures that entered this turn are `ignore`s.

**Anthem** is a buff for a group you don't have to target. Oracle text marks it
with a plural verb ("creatures you control get") or "each … gets"; a single
creature "gets". `kind` is any limit on which of your creatures count: a type, a
colour, tokens, attacking, equipped, "with flying". "Attacking creatures get" is
`turn.kind` even without "you control", since you use it on your own attack.
`shared` helps opponents' creatures too, and includes radiance and blocking
creatures. A follow-up sentence ("Untap all creatures you control. They gain…")
counts when the sentence before it names your team. Overload counts, since it
replaces "target" with "each". Flying, trample, haste, lifelink, indestructible and
the like given to a team stay with their own families. Buffs for creatures you
target, for a soulbond pair or for tokens the card just made, a power boost paid
for in toughness for everyone (Flowstone Slide), and base power set on opponents or
on everyone (Humility) are `ignore`s. Turning
artifacts, lands or enchantments into creatures (Starfield of Nyx) isn't `base`.

## 4. Method: authoring or extending a function

1. **Mine.** `uv run python scripts/function_mine.py --probe '<broad regex>'`
   (or `--family F` once it exists) clusters every hit by wording shape — the
   trigger condition plus the piece holding the hit, with numbers, mana,
   object words and names folded — with an example card each.
2. **Write rules** for the shapes that are the function; give each shape that
   isn't an `ignore` (family) or `exclude` (function) with its reason.
3. **Golden examples** from the mined clusters: typical cards, edge cases, and
   near-misses as `must_not`. Every `exclude` needs a `must_not` card that it
   alone keeps out (`test_every_exclude_is_pinned_by_a_golden` drops each
   exclude in turn); an exclude no real card reaches is dead — delete it.
   Likewise every top-level `|` branch of a match rule needs a `must` card
   it matches on its own, in a sentence no exclude of the function rejects
   (`test_every_match_alternative_has_a_golden`), so a
   branch that stops matching can't hide behind its siblings; a branch no
   real card reaches is dead — delete it. And every family `ignore` names an
   `example`: a card with a sentence only that ignore explains
   (`test_every_ignore_is_pinned_by_its_example`, and coverage on the real
   corpus), so a dead or fully shadowed ignore can't stay.
   Rebuild the offline fixture: `uv run python scripts/function_fixture.py`.
4. **Coverage.** `uv run python scripts/function_coverage.py --family F` until
   clean (exit 0; 1 = needs attention, 2 = bad catalog/invocation, 3 = a data
   source couldn't be read, nothing checked): zero unexplained shapes, every
   golden example right, every Tagger miss fixed or listed in
   `tagger_known_misses`, every listed Tagger slug still exists. An exclude
   says what a sentence is *not*; a sentence that only an exclude matched, on a
   card with no tag in that family, counts as unexplained. A Tagger slug is checked
   against everything the functions that list it catch together (Tagger's tags
   are broader than one function). A Tagger miss whose every probe hit is a
   family `ignore` counts as explained but is listed by name in the report —
   check those cards: the function's real wording may be outside the probe.
   The listed slugs only check what a function already claims; to find
   wording the probe never sees, compare the corpus against Tagger tags *not*
   listed anywhere that mostly overlap one function, and read the cards they
   hold that the family doesn't catch.
   Then read **Tagged only on wording a family ignore describes** (the
   report's *On ignored wording* column, unsigned + signed off): tags whose
   every match overlaps an ignore's match in the same sentence. `tag()` never reads ignores, so this is
   where a rule reaching a shape its family calls "not this function" shows up
   (a token doubler as a Treasure maker, a die roll as a death trigger). Each
   is a leak — guard the rule or add an `exclude` with a `must_not` golden — or
   an intended overlap (a fight spell's "target creature you control").
   **Read every row.** Each stays listed, and `drift` fails, until it is signed
   off in the baseline (`--update-baseline --accept-overlaps`, §7).
5. **Parity.** `… --scryfall` runs each function's query (rate-limited,
   cached): *missing from query* must be zero. Query-only cards are expected —
   Scryfall's `o:` text still contains reminder text and can't tell a
   self-only trigger apart.
6. Read the precision sample in the report (seeded) and fix anything that
   doesn't belong.

### Leaks seen before — check a new family for these

The first seven families shipped with about 80 wrongly tagged cards. Nearly all
were already in the overlap list, which nobody had to act on; hence the
sign-off. The wording that caused them:

- **A trigger is not the effect.** "Whenever you sacrifice a Food, …" doesn't
  make you sacrifice. For `enabler` and `outlet` functions the engine skips a
  sentence match that sits wholly inside the opening when / whenever / if
  condition, an "if" after the trigger included (`_effect_matches`). A match
  that starts in the trigger and ends in the effect still counts, so don't let
  `[^.]*` run from a verb to a zone: "Whenever you *cast a spell*, return this
  card *from your graveyard*" casts nothing from the graveyard. A rule that
  wants the condition itself matches through its comma
  (`graveyard.self.ability`). Text-scope and keyword rules are not covered:
  Scryfall lists *Explore* on cards that only react to exploring, so prefer a
  sentence rule when the word is always in the text.
- **"It" may come from the library.** "…graveyard. Search your library for a
  card, put it onto the battlefield" returns nothing from the graveyard
  (Knight of the Reliquary, Necropotence).
- **A quoted ability belongs to whoever is granted it.** `Other creatures you
  control have "ABILITY".` is followed by the ability as a line of its own,
  which reads like the card's keyword (Winter, Cursed Rider).
- **Nested repeats hang.** `(?:\S+ ?){1,4}, ` inside `(…)*` backtracks for
  minutes on one long sentence: separate the words with a literal space.
- **A per-face type needs a DFC query.** Scryfall's `-t:creature` drops a
  double-faced card whose other face is a creature: add an `is:dfc` term.
- **An ignore is not a guard.** `tag()` never reads ignores, so a shape you
  ignore must also be kept out of every match rule that can reach it.
- **The answer is a sentence or two later.** A blink's "Return that card to the
  battlefield" can follow after an unrelated sentence (Identity Thief), and
  "create ten of those tokens" needs the earlier sentence to say which.
- **`[^.]*` crosses into the next clause.** "Deals combat damage to a player, …
  target creature" is not damage to a creature (Skullsnatcher).
- **`[\w-]+` doesn't match an apostrophe.** "Exile all opponents' graveyards"
  slipped past a word-count guard; use `[^\s.]+`.
- **Lists hide the noun.** "Target creature, enchantment, or land card" is a
  card in a graveyard or hand, though "card" is far from "target".
- **Whose is it?** Check "you control" / "you own" on every target, and who the
  "they" in "they create a token" is.
- **"Targets" is a verb too.** "A spell that targets this creature, each
  opponent loses 1 life" isn't a target opponent (Tormented Hero): match
  `target`, not `targets?`, before a player.
- **A new function needs its wording in the family's `probe`.** Otherwise
  mining and drift can't see what it misses (lockdown wording, at first).
- **An effect can sit sentences after its trigger.** "Whenever …, put a counter
  on it. Then it deals 2 damage to each opponent" repeats just the same
  (Thundering Raiju): read it with a text rule.
- **"Exile target" may be a spell.** "Exile target spell" is a counterspell,
  not removal (Spell Queller).
- **An ability granted to a land isn't the card's.** "Target land gains
  "{T}: Add {G}"" doesn't make the creature a mana dork (Rakish Revelers).
- **"This way" isn't "this card".** "If a creature enters this way, it enters
  with a counter" is about the other creature (Recommission).

## 5. Scryfall query notes

- Terms are OR'd and suffixed with `game:paper -t:token -t:emblem` (the same
  corpus `corpus()` reads). The bulk file holds ONE printing per card, for
  about 1,060 paper cards an online-only one (Lotus Petal, the original dual
  lands), so `is_paper` also keeps a card that Vintage or Commander lists as
  legal, restricted or banned. Those rows carry no paper price.
- Scryfall regex `o:/…/` matches oracle text including reminder text; `~`
  stands for the card's name in `o:"…"` (use a quoted term for that).
- Scryfall's `~` misses some shorter legend names (`Sacrifice Lander`, `Captain
  Burnham`) that `normalize` reads as the card. Where a function depends on one, add a
  `(t:legendary o:/… [a-z]/)` term.
- Scryfall refuses (HTTP 400) a query with more than **6 regexes**, at any
  length, so parity runs a function's terms in batches of ≤ 6 regexes and ≤ 500
  characters (`scryfall_queries`) and unions the results. One term may hold at
  most 6 regexes (a catalog error otherwise).
- A regex too complex for Scryfall (long alternations such as
  `(your|a|an opponent's|…|defending player's)`) is **silently ignored**:
  alone it matches every card, OR'd with other terms it adds nothing. Parity
  counts each term alone first; a total above `IGNORED_QUERY_TOTAL` is reported
  as an ignored term and fails coverage. Write `[^.]*` instead of long
  determiner lists — the local matchers are the precision side.
- Scryfall regexes are case-insensitive, `[a-z]` included; `\s` is not
  supported; `or` inside `/…/` is literal text.
- Prefer broad terms (`o:/opponents? sacrifices?/`): the local matchers are
  the precision side.
- `kw:` takes a word or a quoted phrase (`kw:"living weapon"`), never a
  regex: `kw:/…/` is silently ignored.
- Scryfall doesn't index every card's face text: Who // What // When //
  Where // Why matches no `o:` search, so `counter.spell.narrow` names it
  (`!"…"`) with a comment saying why.

## 6. Use cases

All offline (the cached `oracle_cards` bulk file) and available as
`mm functions <sub> …`, a pure relay to `scripts/function_<sub>.py` (argparse
there owns the options; `--json` prints only JSON, `--bulk PATH` reads a local
corpus). Each writes markdown + JSON to `output/card-functions/reports/`. The
engine helpers are `load_tagged`, `search`, `similar` and `commander_interest`
in `card_functions.py`; shared plumbing is `scripts/function_common.py`.

- **List the catalog** — `uv run mm functions list`: every function, its role
  and how many cards it tags (the ids `search` takes).
- **What does a card do** — `uv run mm functions tag "Tergrid, God of Fright"`:
  direct functions (with the matching clause) first, then inherited ones
  (`via <id>`).
- **Find cards by function** — `uv run mm functions search dies.trigger.opponent --ci b --limit 20 --scryfall`.
  ALL listed functions, or `--any`; `--ci`, `--commander-legal`, `--mv-max`,
  `--type`; most played (EDHREC rank) first; `--scryfall` appends each
  function's Scryfall query and link.
- **Similar cards** — `uv run mm functions similar "Viscera Seer" --limit 15`.
  Score = weighted Jaccard over the two cards' functions: a function the
  card's own text earns weighs 1.0, one it only inherits (a group, or an
  `implies` target) 0.5, so sharing a leaf beats sharing only its group.
  `Shares` / `Lacks` are the target's direct functions the card has / lacks.
- **A commander's cards of interest** — `uv run mm functions commander "Squall, SeeD Mercenary" --per-function 10`.
  One section per function the commander performs (**same** — more of what it
  does) and per function linked by `pairs_with` in *either* direction
  (**payoff** — pays off what it does; **enabler** — feeds what it does; an
  edge to a group covers its members). Cards are limited to the commander's
  colour identity and Commander-legal (plus `--mv-max` / `--type`). A card in
  several sections is listed first, a group and its member counting once.

### Stored tags

`uv run mm functions sync` (Jobs → *Sync card tags*) refreshes Scryfall's card and
art tags, which some function groups use, then tags every card and stores the result
in the catalog table `card_function_tags` (V40): one row per card and function, with parent and
implied functions as `direct = 0`. It takes about a minute, and skips
whatever is already current. If one half can't be read, the other is still stored and
the error names the one to run again. `mm functions status` shows
what is stored and says when the rules have changed since. Run a sync after
editing the catalog. The scripts above don't read the table: they tag the card
file themselves, so authoring never sees stale tags.

### In the web app

The *Card functions* picker (`components/FunctionPicker.tsx`) reads the stored
tags. In Collection it filters the sheet (`cf` = function ids, `cfm` = any | all).
In the deck editor's Search it lists every card that does the chosen functions and
fits the deck (its format, its commander's colours), your unused cards first; in
Suggestions it narrows the EDHREC picks. Jobs → *Sync card tags* refreshes
the tags. It is separate from *Card tags*, which are Scryfall Tagger's.

The card inspector's *Similar cards* section lists cards that do the same things
(`function_search.similar_to`, `GET /api/cards/{id}/similar`): the same score as
`mm functions similar`, computed over the stored tags. Ties go by card type, then
colours, mana value and popularity.

Explore's *Cards from: Rules text* (one card, As commander) is the commander report as a
page (`function_search.for_commander`, `GET /api/card-functions/commander`), over the
stored tags and with the same `commander_links`. It differs from the CLI report where a
page needs it to: a linked group covers its members (no section of their own), functions
with the same name in two families are one section, narrow functions come first, and
*Best fits* weighs each function by how few cards have it, so a common keyword such as
flying counts little.

## 7. Drift: new sets and errata

A committed baseline, `reference/card-functions/baseline.json.gz`, records what
the catalog saw in one corpus: the catalog's fingerprint, every card it tags
or a family probe hits (name, a hash of the text the tagger reads, its own
functions), per family the wording shapes the catalog left unexplained, and the
signed-off overlaps (card → functions tagged only on wording an ignore
describes, §4 step 4).
A probe hits a card when it matches one line of its face text. `uv run mm functions drift`
compares today's `oracle_cards` bulk file with it and lists:

- **New cards** — tracked now, not in the baseline (a new set).
- **Errata** — the text changed (including a card that is no longer tracked).
- **Retagged** — same text, different functions: expected after a catalog edit,
  otherwise a normalizer change.
- **Gone from the corpus** — baseline cards no longer printed.
- **New wording** — per family, shapes the baseline never saw. Only
  *unexplained* never-seen shapes count; a new shape the catalog already
  explains or ignores is fine.
- **Tagged on ignored wording, not signed off** — overlaps nobody has read yet,
  from a catalog edit or a new card.

Exit codes: 0 no drift; 1 something to review; 2 bad invocation or no/old
baseline (a corrupt or old-format file names `--update-baseline`); 3 the
corpus couldn't be read. `--json` prints the full, untruncated
lists; `--limit N` caps rows per section in the markdown.

Workflow: run drift, review each item (`mm functions tag`, `mine --family F
--status unexplained`), change the catalog (§4), run coverage (with
`--scryfall`), then `uv run mm functions drift --update-baseline`. That
command compares first: retagged cards (a catalog edit) are written and the tags
lost and gained per function are listed (read them), but new
cards, errata, gone cards and new wording are refused (exit 1) unless
`--accept-drift` says you reviewed them, and unsigned overlaps are refused
unless `--accept-overlaps` says you read each one (errata end a sign-off). A missing, corrupt or
old-format baseline is rewritten, with every overlap to sign off again. The file is rewritten only when its content
changes. Never update the baseline just to make drift pass. The baseline changes whenever the
catalog changes (the fingerprint is in it), so a catalog PR refreshes it in the
same PR. Skills: `card-functions-drift` and `card-functions-author`.
