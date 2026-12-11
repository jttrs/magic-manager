// fromRef / fromCostLine: the card any printing reference opens in the inspector.
// Their `key` is what inspector stepping (inspectNav.neighbors) and tile lookups match on.
import { describe, expect, it } from 'vitest';
import type { DeckLineOut } from './api';
import { fromCostLine, fromRef } from './guideCard';
import { neighbors, uniqueByKey } from './inspectNav';

const ID = '0a1b2c3d-0000-0000-0000-000000000000';
const ref = { scryfall_id: ID, name: 'Sol Ring', set_code: 'c21', collector_number: '263' };
const line = (p: Partial<DeckLineOut>): DeckLineOut => ({
  scryfall_id: ID, finish: 'nonfoil', name: 'Sol Ring', set_code: 'c21', collector_number: '263', need: 2, free: 0, buy: 2,
  unit_usd: 5, floor_usd: 2, floor_scryfall_id: 'cheap', ...p,
});

describe('fromRef', () => {
  it('keys on printing + finish, so two finishes of one printing are two stops', () => {
    expect(fromRef({ ...ref, finish: 'foil' }).key).toBe(`${ID}|foil`);
    expect(fromRef({ ...ref, finish: 'nonfoil' }).key).toBe(`${ID}|nonfoil`);
    expect(fromRef(ref).key).toBe(`${ID}|`);
    expect(fromRef({ ...ref, finish: null }).key).toBe(`${ID}|`);
  });

  it('falls back to the Scryfall CDN image path when the row carries no image', () => {
    expect(fromRef(ref).image).toBe(`https://cards.scryfall.io/normal/front/0/a/${ID}.jpg`);
    expect(fromRef({ ...ref, image_uri: 'https://x/y.jpg' }).image).toBe('https://x/y.jpg');
  });

  it('links the exact printing on Scryfall, collector number encoded; set shown upper-case', () => {
    const c = fromRef({ ...ref, collector_number: '12★' });
    expect(c.href).toBe('https://scryfall.com/card/c21/12%E2%98%85');
    expect(c.setCode).toBe('C21');
    expect(c.cn).toBe('12★');
  });

  it('carries the facts it was given and leaves the rest unknown', () => {
    const c = fromRef({ ...ref, rarity: 'uncommon', type_line: 'Artifact', finish: 'foil' });
    expect(c).toMatchObject({ scryfallId: ID, name: 'Sol Ring', rarity: 'uncommon', finish: 'foil', typeLine: 'Artifact', typeGroup: 'Artifacts', price: null, owned: null });
    expect(fromRef(ref)).toMatchObject({ rarity: null, typeLine: null, finish: null });
    expect(fromRef(ref).lines.plain).toBe('1 Sol Ring');
  });
});

describe('fromCostLine', () => {
  it('captions the price at the chosen basis and exports the needed count', () => {
    expect(fromCostLine(line({}), 'exact').price).toBe(5);
    expect(fromCostLine(line({}), 'floor').price).toBe(2);
    expect(fromCostLine(line({}), 'exact').lines.plain).toBe('2 Sol Ring');
  });

  it('keys like fromRef, so a tile built from either is found in the other list', () => {
    expect(fromCostLine(line({ finish: 'foil' }), 'exact').key).toBe(fromRef({ ...ref, finish: 'foil' }).key);
  });

  it('steps through foil and nonfoil lines of one printing as separate cards', () => {
    const list = uniqueByKey([line({ finish: 'nonfoil' }), line({ finish: 'foil' }), line({ scryfall_id: 'other', name: 'Arcane Signet' })].map((l) => fromCostLine(l, 'exact')));
    expect(list).toHaveLength(3);
    const { next, index } = neighbors(list, `${ID}|nonfoil`);
    expect(index).toBe(0);
    expect(next?.key).toBe(`${ID}|foil`);
  });
});
