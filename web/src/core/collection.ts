// Collection view derivations: which printings show under the active filters,
// what counts as "missing", and which finish a buy-list line should name.
import type { CollectionCardOut } from './api';
import { doesFunctions } from './cardFunctions';
import { facetCounts, passes, type Facets } from './facets';

export type CollectionFilters = {
  show: readonly ('owned' | 'missing')[];
  /** Card-type traits the user unchecked (see TRAITS). Finish traits OR together
   *  (a printing shows while any of its finishes is checked, and owned/missing
   *  are judged on the checked finishes); any other excluded trait hides it. */
  exclude: readonly string[];
  q: string;
  /** Missing printings only of cards you own in no printing anywhere. */
  gaps?: boolean;
  /** Editing counts: list printings that never count as missing too, so they can be entered. */
  count?: boolean;
  /** Function groups to keep; ORed with `otIds` (one card-tag picker). */
  fn?: readonly string[];
  /** Only printings of cards you earmarked. */
  em?: boolean;
  /** Cards carrying the chosen oracle tags (resolved server-side to oracle ids); absent = no tag
   *  filter. A card shows when it matches ANY chosen function or tag. */
  otIds?: ReadonlySet<string>;
  /** Cards doing the chosen card functions (resolved server-side); absent = no function filter. */
  cfIds?: ReadonlySet<string>;
};

/** `fn` key for printings no function root covers. */
export const NO_FUNCTION = '_none';

const fnKeys = (c: CollectionCardOut): string[] => (c.functions?.length ? c.functions : [NO_FUNCTION]);

export type TraitGroup = 'Rarity' | 'Finish' | 'Treatment' | 'Chase';
type TraitDef = { key: string; label: string; group: TraitGroup };

/** Every filterable card-type trait, in display order (Rarity · Finish · Treatment · Chase). Keys are URL-stable. */
export const TRAITS: readonly TraitDef[] = [
  { key: 'rarity:mythic', label: 'Mythic', group: 'Rarity' },
  { key: 'rarity:rare', label: 'Rare', group: 'Rarity' },
  { key: 'rarity:uncommon', label: 'Uncommon', group: 'Rarity' },
  { key: 'rarity:common', label: 'Common', group: 'Rarity' },
  { key: 'rarity:special', label: 'Special / bonus', group: 'Rarity' },
  { key: 'finish:nonfoil', label: 'Nonfoil', group: 'Finish' },
  { key: 'finish:foil', label: 'Foil', group: 'Finish' },
  { key: 'finish:fancy', label: 'Fancy foil (surge, etched…)', group: 'Finish' },
  { key: 'treat:std', label: 'Standard frame', group: 'Treatment' },
  { key: 'treat:b', label: 'Borderless', group: 'Treatment' },
  { key: 'treat:shw', label: 'Showcase', group: 'Treatment' },
  { key: 'treat:ext', label: 'Extended art', group: 'Treatment' },
  { key: 'treat:fa', label: 'Full art', group: 'Treatment' },
  { key: 'treat:sm', label: 'Reskin', group: 'Treatment' },
  { key: 'treat:other', label: 'Other frame (gold/silver border…)', group: 'Treatment' },
  { key: 'chase:yes', label: 'Chase', group: 'Chase' },
  { key: 'chase:no', label: 'Not chase', group: 'Chase' },
];

/** Remember a fact per printing: payload rows never change, and the pickers' counts ask many times. */
function perCard<R>(read: (c: CollectionCardOut) => R): (c: CollectionCardOut) => R {
  const seen = new WeakMap<CollectionCardOut, R>();
  return (c) => {
    let v = seen.get(c);
    if (v === undefined) seen.set(c, v = read(c));
    return v;
  };
}

type InvFinish = 'nonfoil' | 'foil';
type FinishTrait = { trait: string; inv: InvFinish };

const isFancy = (c: CollectionCardOut) => (c.treatment ? c.treatment.split('|') : []).includes('ff');

/** A printing's finishes as picker traits. Its foil is "fancy" (surge, etched,
 *  galaxy…) when the treatment carries `ff`; inventory files both as foil. */
const finishTraits = perCard((c): FinishTrait[] =>
  c.finishes.map((f) =>
    f === 'nonfoil' ? { trait: 'finish:nonfoil', inv: 'nonfoil' } : { trait: isFancy(c) ? 'finish:fancy' : 'finish:foil', inv: 'foil' },
  ),
);

/** Inventory finishes of `c` whose finish trait is still checked. */
function allowedFinishes(c: CollectionCardOut, excluded: ReadonlySet<string>): InvFinish[] {
  return finishTraits(c).filter((f) => !excluded.has(f.trait)).map((f) => f.inv);
}

/** Non-finish trait keys a printing carries (one rarity, ≥1 treatment, one chase key). */
export const traitsOf = perCard((c): string[] => {
  const rarity = ['mythic', 'rare', 'uncommon', 'common'].includes(c.rarity) ? c.rarity : 'special';
  const all = c.treatment ? c.treatment.split('|') : [];
  const codes = all.filter((t) => t !== 'ff');
  const treat = codes.length ? codes.map((t) => `treat:${t}`) : c.standard_frame || all.length ? ['treat:std'] : ['treat:other'];
  return [`rarity:${rarity}`, ...treat, c.is_chase ? 'chase:yes' : 'chase:no'];
});

const ownedIn = (c: CollectionCardOut, fins: readonly InvFinish[]) =>
  [...new Set(fins)].reduce((s, f) => s + (c.owned[f] ?? 0), 0);

/** A printing is missing when you own none of it in any checked finish (surge-foil-only
 *  printings never are: `never_missing`, decided on the server). */
export function isMissing(c: CollectionCardOut, exclude: readonly string[]): boolean {
  const fins = allowedFinishes(c, new Set(exclude));
  return !c.never_missing && fins.length > 0 && ownedIn(c, fins) === 0;
}

/** Printings listed as missing only because counts are being edited (`never_missing`, none owned). */
export function onlyWhileCounting(cards: readonly CollectionCardOut[], exclude: readonly string[]): number {
  return cards.filter((c) => c.never_missing && ownedCopies(c, exclude) === 0).length;
}

/** Copies held in the checked finishes. */
function ownedCopies(c: CollectionCardOut, exclude: readonly string[]): number {
  return ownedIn(c, allowedFinishes(c, new Set(exclude)));
}

type CollectionFacet = 'em' | 'q' | 'tags' | 'functions' | 'rarity' | 'treatment' | 'chase' | 'finish' | 'show';

const FACET_GROUP: Record<'rarity' | 'treatment' | 'chase', TraitGroup> = { rarity: 'Rarity', treatment: 'Treatment', chase: 'Chase' };

/** One predicate per collection filter (see `core/facets`). Each trait group hides a
 *  printing that carries one of ITS excluded traits; together they equal "any excluded trait". */
/** Where a printing lands for the Show filter, judged on its checked finishes: owned,
 *  missing, or neither (no checked finish; never counts as missing; or, counting gaps, owned in another printing). */
function showState(c: CollectionCardOut, excluded: ReadonlySet<string>, f: Pick<CollectionFilters, 'gaps' | 'count'>): 'owned' | 'missing' | null {
  const fins = allowedFinishes(c, excluded);
  if (!fins.length) return null;
  if (ownedIn(c, fins) > 0) return 'owned';
  if (c.never_missing && !f.count) return null;
  return f.gaps && (c.card_owned ?? 0) > 0 ? null : 'missing';
}

function collectionFacets(f: CollectionFilters): Facets<CollectionCardOut, CollectionFacet> {
  const q = f.q.trim().toLowerCase();
  const wantOwned = f.show.includes('owned');
  const wantMissing = f.show.includes('missing');
  const excluded = new Set(f.exclude);
  const fn = new Set(f.fn ?? []);
  const groupKeep = (g: TraitGroup) => {
    const keys = new Set(traitsIn(g).map((t) => t.key));
    const ex = new Set([...excluded].filter((k) => keys.has(k)));
    return (c: CollectionCardOut) => !ex.size || !traitsOf(c).some((t) => ex.has(t));
  };
  const rarity = groupKeep(FACET_GROUP.rarity), treatment = groupKeep(FACET_GROUP.treatment), chase = groupKeep(FACET_GROUP.chase);
  return {
    em: (c) => !f.em || !!c.earmarked,
    q: (c) => !q || c.name.toLowerCase().includes(q),
    // Functions and card tags are one picker: any chosen function OR tag keeps a card.
    tags: (c) => (!fn.size && !f.otIds)
      || (fn.size > 0 && fnKeys(c).some((k) => fn.has(k)))
      || (!!f.otIds && c.oracle_id != null && f.otIds.has(c.oracle_id)),
    functions: (c) => doesFunctions(c.oracle_id, f.cfIds),
    rarity, treatment, chase,
    finish: (c) => allowedFinishes(c, excluded).length > 0,
    show: (c) => {
      const st = showState(c, excluded, f);
      return (wantOwned && st === 'owned') || (wantMissing && st === 'missing');
    },
  };
}

export function filterCollection(cards: readonly CollectionCardOut[], f: CollectionFilters): CollectionCardOut[] {
  const facets = collectionFacets(f);
  return cards.filter((c) => passes(c, facets));
}

/** Every trait key a printing carries, finishes included. */
const carriedTraits = perCard((c): string[] => [...traitsOf(c), ...finishTraits(c).map((f) => f.trait)]);

const groupOf = new Map(TRAITS.map((t) => [t.key, t.group]));

/** Every way to check traits back on so `c` might show, smallest first: its unchecked
 *  rarity/treatment/chase traits always, with each choice of its unchecked finishes —
 *  Owned/Missing is judged on the checked finishes, so which ones matters. */
function lifts(c: CollectionCardOut, excluded: ReadonlySet<string>): string[][] {
  const must = [...new Set(traitsOf(c))].filter((t) => excluded.has(t));
  const fins = [...new Set(finishTraits(c).map((f) => f.trait))].filter((t) => excluded.has(t));
  const choices = fins.reduce<string[][]>((sets, t) => [...sets, ...sets.map((s) => [...s, t])], [[]]);
  return choices.toSorted((a, b) => a.length - b.length).map((s) => [...must, ...s].toSorted());
}

/**
 * Exclusions with just enough lifted that a printing satisfying `want` shows. Nothing
 * changes when one already does, or when no printing could (the name search rules them
 * all out, say). Otherwise the printings hidden by the FEWEST trait groups come back, so
 * a filter that isn't in the way (Chase, say) keeps your choice. `picking` is the picker
 * being used: its other options are only checked back on when nothing else would do.
 */
function reveal(cards: readonly CollectionCardOut[], f: CollectionFilters, want: (c: CollectionCardOut) => boolean, picking?: TraitGroup): string[] {
  const base = [...f.exclude];
  const wanted = cards.filter(want);
  const facets = collectionFacets(f);
  if (wanted.some((c) => passes(c, facets))) return base;
  const excluded = new Set(base);
  const without = (keys: ReadonlySet<string>) => base.filter((k) => !keys.has(k));
  // Printings hidden by the same traits share one lifted filter.
  const lifted = new Map<string, { keys: ReadonlySet<string>; facets: Facets<CollectionCardOut, CollectionFacet> }>();
  let least = Infinity;
  let sets = new Set<ReadonlySet<string>>();
  for (const c of wanted) {
    for (const keys of lifts(c, excluded)) {
      const groups = new Set(keys.map((k) => groupOf.get(k)));
      const cost = groups.size + (picking && groups.has(picking) ? TRAITS.length : 0);
      if (cost > least) break;
      const id = keys.join();
      let l = lifted.get(id);
      if (!l) {
        const set = new Set(keys);
        lifted.set(id, l = { keys: set, facets: collectionFacets({ ...f, exclude: without(set) }) });
      }
      if (!passes(c, l.facets)) continue;
      if (cost < least) { least = cost; sets = new Set(); }
      sets.add(l.keys);
      break;
    }
  }
  const all = without(new Set([...sets].flatMap((s) => [...s])));
  const [first] = sets;
  if (!first) return base;
  // Together, two printings' finishes can turn each other from missing to owned; one alone always shows.
  const together = collectionFacets({ ...f, exclude: all });
  return wanted.some((c) => passes(c, together)) ? all : without(first);
}

/** With neither Owned nor Missing on, the other filters are judged on both. */
const eitherShow = (show: CollectionFilters['show']): ('owned' | 'missing')[] => (show.length ? [...show] : ['owned', 'missing']);

export type CollectionCounts = {
  show: { owned: number; missing: number };
  /** Every trait worth listing (rarity, finish, treatment, chase) → how many printings
   *  show with it checked. One the other filters hide is still listed, unchecked. */
  traits: Map<string, number>;
  /** Traits to draw checked: those some printing on the sheet carries. */
  checked: ReadonlySet<string>;
  fn: Map<string, number>;
};

/** Option counts for every collection control: what you would see if you picked it. */
export function collectionCounts(cards: readonly CollectionCardOut[], f: CollectionFilters): CollectionCounts {
  const facets = collectionFacets(f);
  const show = { owned: 0, missing: 0 };
  const excluded = new Set(f.exclude);
  for (const c of cards) {
    if (!passes(c, facets, 'show')) continue;
    const st = showState(c, excluded, f);
    if (st) show[st]++;
  }
  // Switched off and hidden by the card types: count what switching it on brings back.
  for (const s of ['owned', 'missing'] as const) {
    if (show[s] || f.show.includes(s)) continue;
    const alone: CollectionFilters = { ...f, show: [s] };
    show[s] = filterCollection(cards, { ...alone, exclude: reveal(cards, alone, () => true) }).length;
  }
  const checked = new Set<string>();
  for (const c of cards) {
    if (!passes(c, facets)) continue;
    for (const t of carriedTraits(c)) if (!excluded.has(t)) checked.add(t);
  }
  // Listed: every trait some printing carries under the filters that aren't card types.
  const open = collectionFacets({ ...f, show: eitherShow(f.show), exclude: [] });
  const listed = new Set<string>(checked);
  for (const c of cards) if (passes(c, open)) for (const t of carriedTraits(c)) listed.add(t);
  // Each trait option is counted with only ITS OWN exclusion lifted: the printings that
  // would show if you ticked it (for a checked option, exactly the ones shown). Lifting
  // a whole group would miscount multi-valued groups (Finish, Treatment) — and Show
  // judges owned/missing on the checked finishes, so other finish exclusions must stay.
  const traits = new Map<string, number>();
  // Only printings the non-card-type filters could ever show (Show is judged per finish, so it stays in `count`).
  const { q, tags, functions, em } = facets;
  const pool = cards.filter((c) => q(c) && tags(c) && functions(c) && em(c));
  for (const t of TRAITS) {
    const carriers = pool.filter((c) => carriedTraits(c).includes(t.key));
    const count = (g: CollectionFilters) => {
      const fs = collectionFacets(g);
      return carriers.reduce((n, c) => n + (passes(c, fs) ? 1 : 0), 0);
    };
    let n = count({ ...f, exclude: f.exclude.filter((k) => k !== t.key) });
    // Hidden by another filter: ticking it moves that filter too, so count after the move.
    // (An unchecked option is always on offer, so it can be undone: it needs a true count too.)
    if (!n && carriers.length && (listed.has(t.key) || excluded.has(t.key))) {
      const on = [...checked].filter((k) => groupOf.get(k) === t.group);
      n = count({ ...f, ...pickTraits(pool, f, t.group, on, [...on, t.key], [...new Set([...listed, ...excluded])]) });
    }
    if (n || listed.has(t.key)) traits.set(t.key, n);
  }
  // Functions narrow what the card types leave; when those leave nothing, picking one brings cards back.
  const fnBase: CollectionFilters = { ...f, show: eitherShow(f.show) };
  const fnFacets = collectionFacets({ ...fnBase, exclude: reveal(cards, { ...fnBase, fn: [], otIds: undefined }, () => true) });
  return { show, traits, checked, fn: facetCounts(cards, fnFacets, 'tags', fnKeys) };
}

type TraitPick = { exclude: string[]; show: ('owned' | 'missing')[] };

/**
 * Change one card-type picker from the options drawn checked (`from`) to `to`.
 * Unchecking hides just that option. Checking always shows it: when the other filters
 * hide every such printing, they move to let it through (the card types first; Owned and
 * Missing both turn on only if nothing you checked can show without that) — and options of
 * this picker that only LOOKED unchecked (nothing of theirs was showing) are unchecked for
 * real, so you get what you ticked and nothing else. When no printing could show at all
 * (the name search rules them out, say), the option is only cleared.
 */
export function pickTraits(
  cards: readonly CollectionCardOut[], f: CollectionFilters, group: TraitGroup,
  from: readonly string[], to: readonly string[], listed: readonly string[],
): TraitPick {
  const mine = listed.filter((k) => groupOf.get(k) === group);
  const added = to.filter((k) => !from.includes(k));
  const off = to.length ? from.filter((k) => !to.includes(k)) : mine;
  const cleared: TraitPick = { exclude: [...new Set([...f.exclude.filter((k) => !added.includes(k)), ...off])], show: [...f.show] };
  if (!added.length) return cleared;
  const shownBy = (p: TraitPick) => new Set(filterCollection(cards, { ...f, ...p }).flatMap(carriedTraits));
  const attempt = (show: TraitPick['show']): TraitPick | null => {
    let { exclude } = cleared;
    const shown = shownBy({ exclude, show });
    // (With both Owned and Missing off nothing was showing, so every pick counts as hidden.)
    const hidden = f.show.length ? added.filter((k) => !shown.has(k)) : added;
    if (!hidden.length) return { exclude, show };
    exclude = [...new Set([...exclude, ...mine.filter((k) => !to.includes(k))])];
    const kept = hidden.map((k) => new Set(reveal(cards, { ...f, show, exclude }, (c) => carriedTraits(c).includes(k), group)));
    exclude = exclude.filter((k) => kept.every((s) => s.has(k)));
    const now = shownBy({ exclude, show });
    return added.some((k) => now.has(k)) ? { exclude, show } : null;
  };
  return attempt(eitherShow(f.show)) ?? (f.show.length === 1 ? attempt(eitherShow([])) : null) ?? cleared;
}

/** Exclusions after Owned/Missing changes: switching one on always brings its cards back. */
export function pickShow(cards: readonly CollectionCardOut[], f: CollectionFilters, show: CollectionFilters['show']): string[] {
  const added = show.filter((s) => !f.show.includes(s));
  return added.length ? reveal(cards, { ...f, show: added }, () => true) : [...f.exclude];
}

/** Filters after picking a function or tag: when nothing at all was showing, the card
 *  types (and Ownership) open up so the pick has cards to narrow. */
export function pickTags(cards: readonly CollectionCardOut[], f: CollectionFilters): TraitPick {
  const show = eitherShow(f.show);
  return { exclude: reveal(cards, { ...f, show }, () => true), show };
}

/** Σ market price of a buy list (each printing at the finish its line names). */
export function buyTotal(cards: readonly CollectionCardOut[], exclude: readonly string[]): number {
  return cards.reduce((s, c) => s + ((buyFinish(c, exclude) === 'foil' ? c.price_usd_foil : c.price_usd) ?? 0), 0);
}

/** Finish a buy line names for a missing printing: nonfoil when it's checked, else foil. */
export function buyFinish(c: CollectionCardOut, exclude: readonly string[]): InvFinish {
  const fins = allowedFinishes(c, new Set(exclude));
  return fins.includes('nonfoil') || !fins.length && c.finishes.includes('nonfoil') ? 'nonfoil' : 'foil';
}

export type CollectionStats = {
  printings: number; owned: number; copies: number; missing: number; missingUsd: number;
  /** Missing printings with no price (counted as $0 in missingUsd, so it's a lower bound). */
  missingUnpriced: number;
  /** Distinct missing cards (by oracle) and Σ each one's cheapest missing printing shown. */
  missingCards: number; missingCardsUsd: number;
  /** Missing cards with no priced printing (counted as $0 in missingCardsUsd). */
  missingCardsUnpriced: number;
};

export function collectionStats(cards: readonly CollectionCardOut[], exclude: readonly string[]): CollectionStats {
  let owned = 0, copies = 0, missing = 0, missingUsd = 0, missingUnpriced = 0;
  // Per card: its cheapest PRICED missing printing (null while all are unpriced).
  const cheapest = new Map<string, number | null>();
  for (const c of cards) {
    const n = ownedCopies(c, exclude);
    if (n > 0) { owned++; copies += n; }
    if (isMissing(c, exclude)) {
      missing++;
      const p = (buyFinish(c, exclude) === 'foil' ? c.price_usd_foil : c.price_usd) ?? null;
      missingUsd += p ?? 0;
      if (p == null) missingUnpriced++;
      const k = c.oracle_id ?? c.scryfall_id;
      const prev = cheapest.get(k) ?? null;
      cheapest.set(k, p == null ? prev : Math.min(prev ?? Infinity, p));
    }
  }
  const missingCardsUsd = [...cheapest.values()].reduce<number>((s, p) => s + (p ?? 0), 0);
  const missingCardsUnpriced = [...cheapest.values()].filter((p) => p == null).length;
  return { printings: cards.length, owned, copies, missing, missingUsd, missingUnpriced, missingCards: cheapest.size, missingCardsUsd, missingCardsUnpriced };
}

/** Trait keys of one group. */
export const traitsIn = (group: TraitGroup) => TRAITS.filter((t) => t.group === group);

/** Replace a group's exclusions so exactly `included` of its keys stay checked. */
export function setGroupIncluded(exclude: readonly string[], group: TraitGroup, included: readonly string[]): string[] {
  const keys = traitsIn(group).map((t) => t.key);
  return [...exclude.filter((k) => !keys.includes(k)), ...keys.filter((k) => !included.includes(k))];
}
