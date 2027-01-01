// The ONE card view-model every guide component renders. Each domain view maps
// into it with a pure function, so card-diff and commander-compare share every
// component (tile, row, grid, preview) and differ only in their mapper.
import type { CollectionCardOut, CompareCardOut, DeckLineOut, FamilySummaryOut, PrintingOut } from './api';
import { bucketInclusion } from './compare';
import { typeGroup } from './cardFacts';

export { TYPE_GROUPS } from './cardFacts';

export type GuideCard = {
  key: string;
  /** The exact printing shown (inspector fetches its holdings); null when unknown. */
  scryfallId?: string | null;
  /** That printing's own finishes, when known (the inspector's preferred-finish choice). */
  finishes?: readonly string[];
  name: string;
  image: string | null;
  href: string | null;
  setCode: string | null;
  cn: string | null;
  rarity: string | null;
  finish: string | null;
  price: number | null;
  /** Primary metric shown in the guide line (e.g. inclusion %). */
  pct: number | null;
  /** Two-sided inclusion (compare 'both' bucket). */
  bars: { a: number | null; b: number | null } | null;
  group: string;
  /** Sort/section facts shared by every view. */
  cmc: number | null;
  colors: string[];
  typeGroup: string;
  /** The printing's own release date. */
  released: string | null;
  /** Collection only: the set's name, the family's anchor code and the family's
   *  release date (its anchor set's), so a family sorts as one unit. */
  setName?: string | null;
  family?: string | null;
  familyReleased?: string | null;
  /** Owned copies per finish (collection); null when ownership isn't shown. */
  owned: Partial<Record<'nonfoil' | 'foil', number>> | null;
  /** True when the printing is a gap under the active missing basis. */
  missing: boolean;
  /** Short facts printed in the guide line, never over the art (e.g. Chase, Borderless). */
  tags: string[];
  /** The card as a plain-list line (`qty name`); store formats come from the server's exports engine. */
  lines: { plain: string };
  /** Function groups the card is in, display labels. */
  functions?: string[];
  /** Top Scryfall Tagger oracle tags, display labels (hover preview only). */
  oracleTags?: string[];
  /** Short guide-line annotation, e.g. "also: Removal, Lifegain". */
  note?: string | null;
  /** Scene/poster run this printing belongs to (collection) and its order; see core/scenes.ts. */
  scene?: string | null;
  sceneRank?: number | null;
  /** Partner pairing ("Kraum // Tymna"): the second card, drawn behind the first.
   *  The pair's own `scryfallId`/`setCode`/`cn` are the FIRST card's printing. */
  partner?: { name: string; image: string | null; href: string | null; scryfallId: string | null; setCode: string | null; cn: string | null } | null;
  /** Mana cost (Scryfall `{2}{U}{R}`); the first card's for a pair. */
  manaCost?: string | null;
  /** Inspector facts. */
  typeLine?: string | null;
  prices?: { nonfoil: number | null; foil: number | null };
};

const RARITY_LETTER: Record<string, string> = {
  common: 'C', uncommon: 'U', rare: 'R', mythic: 'M', special: 'S', bonus: 'B',
};
export const rarityLetter = (r: string | null): string => (r ? RARITY_LETTER[r] ?? r[0].toUpperCase() : '');

/** `fnLabels` maps function root keys → display labels (from the compare payload). */
export function fromCompare(c: CompareCardOut, fnLabels: Readonly<Record<string, string>> = {}): GuideCard {
  return {
    key: c.oracle_id ?? `slug:${c.slug}`,
    scryfallId: c.scryfall_id,
    name: c.name,
    image: c.image_uri,
    href: c.scryfall_url,
    setCode: c.set_code?.toUpperCase() ?? null,
    cn: c.collector_number,
    rarity: c.rarity,
    finish: null,
    price: c.lowest_usd,
    pct: bucketInclusion(c) >= 0 ? bucketInclusion(c) : null,
    bars: c.bucket === 'both' ? { a: c.a_pct, b: c.b_pct } : null,
    group: typeGroup(c.type_line),
    cmc: c.cmc,
    colors: c.color_identity ?? [],
    typeGroup: typeGroup(c.type_line),
    released: null,
    owned: null,
    missing: false,
    tags: [],
    lines: { plain: `1 ${c.name}` },
    functions: (c.functions ?? []).map((k) => fnLabels[k] ?? k),
    oracleTags: (c.oracle_tags ?? []).map((t) => t.label),
    note: null,
    typeLine: c.type_line,
    prices: { nonfoil: c.lowest_usd, foil: c.lowest_usd_foil },
  };
}

const TREATMENT_LABEL: Record<string, string> = {
  b: 'Borderless', fa: 'Full art', shw: 'Showcase', ext: 'Ext. art', sm: 'Reskin', ff: 'Fancy foil',
};
export const treatmentLabels = (codes: string): string[] =>
  codes ? codes.split('|').map((c) => TREATMENT_LABEL[c] ?? c) : [];

/** The tag a Collection printing of an earmarked card carries (shown like Chase). */
export const EARMARKED_TAG = 'Earmarked';

/** Per-family facts the Collection mapper attaches (see `familyFacts`). */
export type FamilyFacts = { released: ReadonlyMap<string, string | null>; setNames: ReadonlyMap<string, string> };

/** Family code → release date and set code (lower case) → name, from the payload's families. */
export function familyFacts(families: readonly FamilySummaryOut[]): FamilyFacts {
  return {
    released: new Map(families.map((f) => [f.code, f.family_released_at ?? null])),
    setNames: new Map(families.flatMap((f) => (f.sets ?? []).map((x) => [x.code.toLowerCase(), x.name] as const))),
  };
}

/** Families in the order their first card appears in `sorted` (the guide's
 *  family heads follow a family-level sort such as release date). */
export function familiesInCardOrder<F extends { code: string }>(families: readonly F[], sorted: readonly GuideCard[]): F[] {
  const first = new Map<string, number>();
  sorted.forEach((c, i) => { if (c.family && !first.has(c.family)) first.set(c.family, i); });
  return [...families].sort((a, b) => (first.get(a.code) ?? Infinity) - (first.get(b.code) ?? Infinity));
}

/** Collection mapper. `missing` is decided by the caller's missing basis. */
export function fromCollection(
  c: CollectionCardOut, missing: boolean, fnLabels: Readonly<Record<string, string>> = {}, facts?: FamilyFacts,
): GuideCard {
  return {
    key: c.scryfall_id,
    scryfallId: c.scryfall_id,
    name: c.name,
    image: c.image_uri,
    href: c.scryfall_url,
    setCode: c.set_code.toUpperCase(),
    cn: c.collector_number,
    rarity: c.rarity,
    finish: null,
    price: c.price_usd ?? c.price_usd_foil,
    pct: null,
    bars: null,
    group: c.family,
    cmc: c.cmc,
    colors: c.color_identity,
    typeGroup: typeGroup(c.type_line),
    released: c.released_at,
    setName: facts?.setNames.get(c.set_code.toLowerCase()) ?? null,
    family: c.family,
    familyReleased: facts?.released.get(c.family) ?? null,
    owned: c.owned as GuideCard['owned'],
    missing,
    tags: [...(c.earmarked ? [EARMARKED_TAG] : []), ...(c.is_chase ? ['Chase'] : []), ...treatmentLabels(c.treatment)],
    lines: { plain: `1 ${c.name}` },
    functions: (c.functions ?? []).map((k) => fnLabels[k] ?? k),
    scene: c.scene ?? null,
    typeLine: c.type_line,
    finishes: c.finishes,
    prices: { nonfoil: c.finishes.includes('nonfoil') ? c.price_usd : null, foil: c.finishes.includes('foil') ? c.price_usd_foil : null },
  };
}

/** One exact printing (search hits, editor rows) → the shared card view-model, for the inspector. */
export function fromPrinting(p: PrintingOut): GuideCard {
  return {
    key: p.scryfall_id,
    scryfallId: p.scryfall_id,
    name: p.name,
    image: p.image_uri,
    href: `https://scryfall.com/card/${p.set_code}/${encodeURIComponent(p.collector_number)}`,
    setCode: p.set_code.toUpperCase(),
    cn: p.collector_number,
    rarity: p.rarity,
    finish: null,
    price: p.price_usd ?? p.price_usd_foil,
    pct: null,
    bars: null,
    group: typeGroup(p.type_line),
    cmc: p.cmc ?? null,
    colors: [],
    typeGroup: typeGroup(p.type_line),
    released: p.released_at,
    owned: (p.owned ?? {}) as GuideCard['owned'],
    missing: false,
    tags: treatmentLabels(p.treatment),
    lines: { plain: `1 ${p.name}` },
    typeLine: p.type_line ?? null,
    finishes: p.finishes,
    prices: { nonfoil: p.finishes.includes('nonfoil') ? p.price_usd : null, foil: p.finishes.includes('foil') ? p.price_usd_foil : null },
  };
}

export type GuideGroup = { key: string; label: string; items: GuideCard[] };

/** Group cards preserving item order; groups ordered by `order` (unknown keys last, first-seen). */
export function groupCards(cards: GuideCard[], order: readonly string[] = [], labels: Record<string, string> = {}): GuideGroup[] {
  const m = new Map<string, GuideCard[]>();
  for (const c of cards) {
    const g = m.get(c.group);
    if (g) g.push(c);
    else m.set(c.group, [c]);
  }
  const rank = (k: string) => {
    const i = order.indexOf(k);
    return i === -1 ? order.length : i;
  };
  return [...m.keys()]
    .sort((a, b) => rank(a) - rank(b))
    .map((k) => ({ key: k, label: labels[k] ?? k, items: m.get(k)! }));
}

export function exportLines(cards: GuideCard[]): string {
  return cards.map((c) => c.lines.plain).filter(Boolean).join('\n');
}

/** The card's front image on Scryfall's CDN, derived from its id (cost lines carry no image). */
const scryfallImage = (id: string): string => `https://cards.scryfall.io/normal/front/${id[0]}/${id[1]}/${id}.jpg`;

/** The least the app knows about a printing (cart lines, review rows, cost lines). */
export type PrintingRef = { scryfall_id: string; name: string; set_code: string; collector_number: string; finish?: string | null; image_uri?: string | null; rarity?: string | null; type_line?: string | null };

/** Any exact-printing reference as a card for the inspector; the art falls back to Scryfall's CDN path. */
export function fromRef(r: PrintingRef): GuideCard {
  const group = typeGroup(r.type_line ?? null);
  return {
    key: `${r.scryfall_id}|${r.finish ?? ''}`, scryfallId: r.scryfall_id, name: r.name, image: r.image_uri ?? scryfallImage(r.scryfall_id),
    href: `https://scryfall.com/card/${r.set_code}/${encodeURIComponent(r.collector_number)}`,
    setCode: r.set_code.toUpperCase(), cn: r.collector_number, rarity: r.rarity ?? null, finish: r.finish ?? null,
    price: null, pct: null, bars: null, group, cmc: null, colors: [], typeGroup: group, released: null, owned: null, missing: false, tags: [],
    lines: { plain: `1 ${r.name}` }, typeLine: r.type_line ?? null,
  };
}

/** One cost line as a tile card, its caption price at the chosen basis. */
export function fromCostLine(l: DeckLineOut, basis: 'exact' | 'floor'): GuideCard {
  return { ...fromRef(l), price: basis === 'exact' ? l.unit_usd : l.floor_usd, lines: { plain: `${l.need} ${l.name}` } };
}
