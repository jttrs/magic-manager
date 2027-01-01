import { describe, expect, it } from 'vitest';
import type { CollectionCardOut } from './api';
import { collectionCounts, collectionStats, filterCollection, isMissing, onlyWhileCounting, pickShow, pickTags, pickTraits, traitsIn, traitsOf, type CollectionFilters, type TraitGroup } from './collection';

const card = (o: Partial<CollectionCardOut>): CollectionCardOut => ({
  scryfall_id: 'id', oracle_id: 'o', name: 'Y', family: 'fin', set_code: 'fin', collector_number: '1',
  rarity: 'rare', type_line: null, cmc: null, color_identity: [], released_at: null,
  finishes: ['nonfoil'], owned: {}, pledged: {}, price_usd: null, price_usd_foil: null, image_uri: null,
  scryfall_url: null, treatment: '', standard_frame: true, is_bulk: false, is_chase: false, ...o,
});

const cards = [
  card({ scryfall_id: 'a', rarity: 'rare', owned: { nonfoil: 1 }, functions: ['ramp'] }),
  card({ scryfall_id: 'b', rarity: 'common', functions: ['ramp'] }),
  card({ scryfall_id: 'c', rarity: 'mythic', treatment: 'b', is_chase: true, functions: ['draw'] }),
  card({ scryfall_id: 'd', rarity: 'uncommon', finishes: ['nonfoil', 'foil'], owned: { foil: 1 } }),
];
const ALL: CollectionFilters = { show: ['owned', 'missing'], exclude: [], q: '' };

describe('printings that never count as missing (surge foil only)', () => {
  const surge = card({ scryfall_id: 's', finishes: ['foil'], never_missing: true, price_usd_foil: 5 });
  it('is no gap while unowned: not shown, counted or priced', () => {
    expect(isMissing(surge, [])).toBe(false);
    expect(filterCollection([surge], ALL)).toEqual([]);
    expect(collectionCounts([surge], ALL).show).toEqual({ owned: 0, missing: 0 });
    expect(collectionStats([surge], [])).toMatchObject({ missing: 0, missingUsd: 0 });
  });
  it('shows once owned, and while editing counts so it can be entered', () => {
    expect(filterCollection([{ ...surge, owned: { foil: 1 } }], ALL)).toHaveLength(1);
    expect(filterCollection([surge], { ...ALL, count: true })).toHaveLength(1);
    expect(onlyWhileCounting([surge, { ...surge, owned: { foil: 1 } }, cards[1]], [])).toBe(1);
  });
});

describe('collection facet counts', () => {
  it('Owned/Missing never read 0 for the switched-off option', () => {
    const counts = collectionCounts(cards, { ...ALL, show: ['owned'] });
    expect(counts.show).toEqual({ owned: 2, missing: 2 });
    expect(filterCollection(cards, { ...ALL, show: ['owned'] })).toHaveLength(2);
  });
  it('an unchecked finish still counts the printings it would bring back', () => {
    // only `d` has foil; with foil unchecked and only owned shown, `d` is owned in foil only
    const counts = collectionCounts(cards, { ...ALL, show: ['owned'], exclude: ['finish:foil'] });
    expect(counts.traits.get('finish:foil')).toBe(1);
    // a CHECKED finish counts exactly what is shown: `d` (owned in foil only) is hidden
    const shown = filterCollection(cards, { ...ALL, show: ['owned'], exclude: ['finish:foil'] });
    expect(shown.map((c) => c.scryfall_id)).toEqual(['a']);
    expect(counts.traits.get('finish:nonfoil')).toBe(1);
  });
  it('a multi-treatment printing hidden by one treatment is not counted under another', () => {
    const both = [card({ scryfall_id: 'x', treatment: 'b|shw' }), card({ scryfall_id: 'y', treatment: 'shw' })];
    const counts = collectionCounts(both, { ...ALL, exclude: ['treat:b'] });
    expect(filterCollection(both, { ...ALL, exclude: ['treat:b'] }).map((c) => c.scryfall_id)).toEqual(['y']);
    expect(counts.traits.get('treat:shw')).toBe(1);
    expect(counts.traits.get('treat:b')).toBe(1);
  });
  it('rarity counts respect a function filter but ignore the rarity exclusion', () => {
    const counts = collectionCounts(cards, { ...ALL, fn: ['ramp'], exclude: ['rarity:rare'] });
    expect(counts.traits.get('rarity:rare')).toBe(1);
    expect(counts.traits.get('rarity:common')).toBe(1);
    expect(counts.traits.get('rarity:mythic')).toBeUndefined();
    // another group's exclusion does apply
    const noChase = collectionCounts(cards, { ...ALL, exclude: ['chase:yes'] });
    // (the only mythic is a chase card: still listed, unchecked, with what ticking it brings back)
    expect(noChase.checked.has('rarity:mythic')).toBe(false);
    expect(noChase.traits.get('rarity:mythic')).toBe(1);
    expect(noChase.traits.get('chase:yes')).toBe(1);
  });
  it('function counts ignore the function filter', () => {
    const counts = collectionCounts(cards, { ...ALL, fn: ['draw'], q: 'y' });
    expect(counts.fn.get('ramp')).toBe(2);
  });
  it('filters like the old rule for a mixed exclude list', () => {
    const exclude = ['rarity:common', 'treat:b', 'finish:foil'];
    const old = cards.filter((c) => {
      if (traitsOf(c).some((t) => exclude.includes(t))) return false;
      const fins = c.finishes.filter((f) => !(f === 'foil' && exclude.includes('finish:foil')));
      return fins.length > 0;
    });
    expect(filterCollection(cards, { ...ALL, exclude }).map((c) => c.scryfall_id)).toEqual(old.map((c) => c.scryfall_id));
  });
});

describe('card-tag filter', () => {
  const tagged = cards.map((c, i) => ({ ...c, oracle_id: `o${i}` }));
  it('keeps only cards whose oracle id carries a chosen tag; absent = no tag filter; empty = nothing', () => {
    expect(filterCollection(tagged, { ...ALL, otIds: new Set(['o0', 'o2']) }).map((c) => c.scryfall_id)).toEqual(['a', 'c']);
    expect(filterCollection(tagged, { ...ALL })).toHaveLength(4);
    expect(filterCollection(tagged, { ...ALL, otIds: new Set() })).toHaveLength(0);
  });
  it('functions and tags are one picker: a card matches ANY chosen function or tag', () => {
    // o3 is d (no function); ramp keeps a and b
    expect(filterCollection(tagged, { ...ALL, fn: ['ramp'], otIds: new Set(['o3']) }).map((c) => c.scryfall_id)).toEqual(['a', 'b', 'd']);
    // a chosen tag still resolving (empty set) narrows nothing beyond the chosen functions
    expect(filterCollection(tagged, { ...ALL, fn: ['draw'], otIds: new Set() }).map((c) => c.scryfall_id)).toEqual(['c']);
    // every chosen tag unknown (otIds undefined): only the chosen functions narrow, never every card
    expect(filterCollection(tagged, { ...ALL, fn: ['draw'], otIds: undefined }).map((c) => c.scryfall_id)).toEqual(['c']);
  });
  it('function counts lift the whole picker (functions and tags), so a chosen tag never zeroes them', () => {
    expect(collectionCounts(tagged, { ...ALL, otIds: new Set(['o3']) }).fn.get('ramp')).toBe(2);
    // ...but other filters still apply
    expect(collectionCounts(tagged, { ...ALL, otIds: new Set(['o3']), exclude: ['rarity:common'] }).fn.get('ramp')).toBe(1);
  });
});

describe('pickers follow what is on the sheet', () => {
  const pool = [
    card({ scryfall_id: 'm-std', rarity: 'mythic' }),
    card({ scryfall_id: 'm-b', rarity: 'mythic', treatment: 'b', finishes: ['foil'] }),
    card({ scryfall_id: 'm-chase', rarity: 'mythic', treatment: 'shw', is_chase: true }),
    card({ scryfall_id: 'r-std', rarity: 'rare', owned: { nonfoil: 1 }, functions: ['ramp'] }),
    card({ scryfall_id: 'r-ext', rarity: 'rare', treatment: 'ext' }),
    card({ scryfall_id: 's-b', rarity: 'special', treatment: 'b' }),
  ];
  const ids = (f: CollectionFilters) => filterCollection(pool, f).map((c) => c.scryfall_id);
  /** Drive a picker the way the view does: from what is drawn checked. */
  const pick = (f: CollectionFilters, group: TraitGroup, prefix: string, to: (on: string[]) => string[]): CollectionFilters => {
    const c = collectionCounts(pool, f);
    const on = [...c.checked].filter((k) => k.startsWith(prefix));
    return { ...f, ...pickTraits(pool, f, group, on, to(on), [...c.traits.keys()]) };
  };
  const noTreatments = pick(ALL, 'Treatment', 'treat:', () => []);

  it('unchecking every treatment leaves the other pickers listed, all unchecked', () => {
    expect(ids(noTreatments)).toEqual([]);
    const c = collectionCounts(pool, noTreatments);
    expect(c.checked.size).toBe(0);
    expect([...c.traits.keys()].toSorted()).toEqual([...collectionCounts(pool, ALL).traits.keys()].toSorted());
    expect(c.fn.get('ramp')).toBe(1);
  });
  it('checking a rarity then shows that rarity only, and checks the treatments it brought back', () => {
    const before = collectionCounts(pool, noTreatments).traits.get('rarity:mythic');
    const f = pick(noTreatments, 'Rarity', 'rarity:', (on) => [...on, 'rarity:mythic']);
    expect(ids(f)).toEqual(['m-std', 'm-b', 'm-chase']);
    expect(before).toBe(3);
    const { checked } = collectionCounts(pool, f);
    expect([...checked].filter((k) => k.startsWith('treat:')).toSorted()).toEqual(['treat:b', 'treat:shw', 'treat:std']);
    expect([...checked].filter((k) => k.startsWith('rarity:'))).toEqual(['rarity:mythic']);
  });
  it('a filter that is not in the way keeps your choice', () => {
    const f = pick({ ...noTreatments, exclude: [...noTreatments.exclude, 'chase:yes'] }, 'Rarity', 'rarity:', (on) => [...on, 'rarity:mythic']);
    expect(ids(f)).toEqual(['m-std', 'm-b']);
    expect(f.exclude).toContain('chase:yes');
  });
  it('checking a finish after emptying the treatments shows that finish only', () => {
    const f = pick(noTreatments, 'Finish', 'finish:', (on) => [...on, 'finish:foil']);
    expect(ids(f)).toEqual(['m-b']);
  });
  it('Check all in another picker brings everything back', () => {
    const f = pick(noTreatments, 'Rarity', 'rarity:', () => ['rarity:mythic', 'rarity:rare', 'rarity:special']);
    expect(ids(f)).toEqual(pool.map((c) => c.scryfall_id));
  });
  it('emptying two pickers, then checking one option, still shows it', () => {
    const f = pick(pick(ALL, 'Rarity', 'rarity:', () => []), 'Treatment', 'treat:', (on) => [...on, 'treat:b']);
    expect(ids(f)).toEqual(['m-b', 's-b']);
  });
  it('an option another filter hides reads unchecked, and returns with that filter', () => {
    const noB = pick(ALL, 'Treatment', 'treat:', (on) => on.filter((k) => k !== 'treat:b'));
    expect(collectionCounts(pool, noB).checked.has('rarity:special')).toBe(false);
    expect(ids(pick(noB, 'Treatment', 'treat:', (on) => [...on, 'treat:b']))).toEqual(pool.map((c) => c.scryfall_id));
  });
  it('Owned/Missing and functions open an emptied sheet too; both off is not a dead end', () => {
    const missing: CollectionFilters = { ...noTreatments, show: ['missing'] };
    expect(collectionCounts(pool, missing).show.owned).toBe(1);
    expect(ids({ ...missing, show: ['owned'], exclude: pickShow(pool, missing, ['owned']) })).toEqual(['r-std']);
    expect(ids({ ...noTreatments, fn: ['ramp'], ...pickTags(pool, { ...noTreatments, fn: ['ramp'] }) })).toEqual(['r-std']);
    const f = pick({ ...ALL, show: [] }, 'Rarity', 'rarity:', (on) => [...on, 'rarity:rare']);
    expect(ids(f)).toEqual(['r-std', 'r-ext']);
  });
  it('checking a rarity you own only in an unchecked finish checks that finish back on', () => {
    const own = [
      card({ scryfall_id: 'r', rarity: 'rare', owned: { nonfoil: 1 } }),
      card({ scryfall_id: 'c', rarity: 'common', finishes: ['nonfoil', 'foil'], owned: { foil: 1 } }),
    ];
    const f: CollectionFilters = { ...ALL, show: ['owned'], exclude: ['finish:foil'] };
    const before = collectionCounts(own, f);
    expect(before.checked.has('rarity:common')).toBe(false);
    expect(before.traits.get('rarity:common')).toBe(1);
    const g = { ...f, ...pickTraits(own, f, 'Rarity', ['rarity:rare'], ['rarity:rare', 'rarity:common'], [...before.traits.keys()]) };
    expect(filterCollection(own, g).map((c) => c.scryfall_id)).toEqual(['r', 'c']);
  });
  it('checking one finish leaves the other unchecked when it can', () => {
    const own = [
      card({ scryfall_id: 'm', rarity: 'mythic', finishes: ['nonfoil', 'foil'], owned: { nonfoil: 1 } }),
      card({ scryfall_id: 'c', rarity: 'common', finishes: ['nonfoil', 'foil'], owned: { foil: 1 } }),
    ];
    const f: CollectionFilters = { ...ALL, show: ['owned'], exclude: ['rarity:mythic', 'finish:foil'] };
    const before = collectionCounts(own, f);
    expect(before.traits.get('finish:nonfoil')).toBe(1);
    const g = { ...f, ...pickTraits(own, f, 'Finish', [], ['finish:nonfoil'], [...before.traits.keys()]) };
    expect(g.exclude).toEqual(['finish:foil']);
    expect(filterCollection(own, g).map((c) => c.scryfall_id)).toEqual(['m']);
  });
  /** Tick one option of `cards`' picker as the view does; its count beforehand comes along. */
  const tick = (cards: CollectionCardOut[], f: CollectionFilters, group: TraitGroup, key: string) => {
    const c = collectionCounts(cards, f);
    const mine = new Set(traitsIn(group).map((t) => t.key));
    const on = [...c.checked].filter((k) => mine.has(k));
    const g = { ...f, ...pickTraits(cards, f, group, on, [...on, key], [...new Set([...c.traits.keys(), ...f.exclude])]) };
    return { promised: c.traits.get(key) ?? 0, g, ids: filterCollection(cards, g).map((x) => x.scryfall_id), checked: collectionCounts(cards, g).checked };
  };
  it('checking a finish you own everything in turns Owned on instead of emptying the sheet', () => {
    const own = [card({ scryfall_id: 'a', finishes: ['nonfoil', 'foil'], owned: { foil: 1 } })];
    const f: CollectionFilters = { ...ALL, show: ['missing'], exclude: ['finish:foil'] };
    expect(filterCollection(own, f)).toHaveLength(1);
    const r = tick(own, f, 'Finish', 'finish:foil');
    expect(r.ids).toEqual(['a']);
    expect(r.promised).toBe(1);
    expect(r.g.show).toEqual(['owned', 'missing']);
    expect(r.checked.has('finish:foil')).toBe(true);
  });
  it('an unchecked option counts what checking it brings back, even when only its own finish hides it', () => {
    const own = [card({ scryfall_id: 'm', rarity: 'mythic', finishes: ['nonfoil', 'foil'], owned: { foil: 1 } })];
    const f: CollectionFilters = { ...ALL, show: ['missing'], exclude: ['rarity:mythic', 'finish:nonfoil', 'finish:foil'] };
    const r = tick(own, f, 'Rarity', 'rarity:mythic');
    expect(r.ids).toEqual(['m']);
    expect(r.promised).toBe(1);
    expect(r.g.show).toEqual(['missing']);
  });
  it('Check all keeps Missing only while some checked option has a missing card', () => {
    const own = [card({ scryfall_id: 'm', rarity: 'mythic', owned: { nonfoil: 1 } }), card({ scryfall_id: 'r', rarity: 'rare' })];
    const f: CollectionFilters = { ...ALL, show: ['missing'], exclude: ['rarity:mythic', 'rarity:rare'] };
    const g = { ...f, ...pickTraits(own, f, 'Rarity', [], ['rarity:mythic', 'rarity:rare'], ['rarity:mythic', 'rarity:rare']) };
    expect(g).toMatchObject({ show: ['missing'], exclude: [] });
  });
  it('checking an option no card can show just clears it', () => {
    const f: CollectionFilters = { ...ALL, show: ['missing'], q: 'zzz', exclude: ['rarity:rare', 'finish:foil'] };
    const r = tick(pool, f, 'Rarity', 'rarity:rare');
    expect(r.promised).toBe(0);
    expect(r.g).toMatchObject({ show: ['missing'], exclude: ['finish:foil'] });
  });
  it('a name nothing matches leaves nothing to list', () => {
    expect(collectionCounts(pool, { ...ALL, q: 'zzz' }).traits.size).toBe(0);
  });
});
