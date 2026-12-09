import { describe, expect, it } from 'vitest';
import { neighbors, uniqueByKey } from './inspectNav';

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
