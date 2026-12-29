import { describe, expect, it } from 'vitest';
import { backName, neighbors, sameCards, uniqueByKey } from './inspectNav';

const list = [{ key: 'a' }, { key: 'b' }, { key: 'c' }];

describe('neighbors', () => {
  it('finds both sides in the middle', () => {
    expect(neighbors(list, 'b')).toEqual({ prev: list[0], next: list[2], index: 1 });
  });
  it('has no previous at the start and no next at the end (no wrap)', () => {
    expect(neighbors(list, 'a')).toEqual({ prev: null, next: list[1], index: 0 });
    expect(neighbors(list, 'c')).toEqual({ prev: list[1], next: null, index: 2 });
  });
  it('is empty when the key is missing or null', () => {
    expect(neighbors(list, 'z')).toEqual({ prev: null, next: null, index: -1 });
    expect(neighbors(list, null)).toEqual({ prev: null, next: null, index: -1 });
  });
});

describe('uniqueByKey', () => {
  it('keeps the first copy of a repeated key, in order', () => {
    const dup = [{ key: 'a' }, { key: 'x' }, { key: 'c' }, { key: 'x', n: 2 }, { key: 'b' }];
    expect(uniqueByKey(dup).map((c) => c.key)).toEqual(['a', 'x', 'c', 'b']);
    // stepping past the shared card reaches the rest instead of looping back
    expect(neighbors(uniqueByKey(dup), 'x').next).toEqual({ key: 'c' });
    expect(neighbors(uniqueByKey(dup), 'c').next).toEqual({ key: 'b' });
  });
  it('returns the same list when nothing repeats', () => {
    expect(uniqueByKey(list)).toBe(list);
  });
});

describe('the way back', () => {
  it('names the printing only when the open card is another of the same card', () => {
    const znr = { name: 'Luminarch Aspirant', setCode: 'ZNR', cn: '24' };
    expect(backName(znr, { ...znr, setCode: 'PZNR', cn: '24p' })).toBe('Luminarch Aspirant (ZNR #24)');
    expect(backName(znr, { name: 'Other', setCode: 'ZNR', cn: '1' })).toBe('Luminarch Aspirant');
  });
  it('knows the same list, and never an empty one', () => {
    expect(sameCards(list, [...list])).toBe(true);
    expect(sameCards(list, list.slice(1))).toBe(false);
    expect(sameCards([], [])).toBe(false);
  });
});
