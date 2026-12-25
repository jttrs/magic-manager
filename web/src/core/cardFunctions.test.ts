import { describe, expect, it } from 'vitest';
import type { FunctionFamilyOut } from './api';
import { choiceSummary, doesFunctions, functionLabels, searchFunctions } from './cardFunctions';

const fn = (id: string, label: string, about = '', depth = 0) => ({ id, label, about, depth, cards: 9, owned: 1 });
const FAMILIES: FunctionFamilyOut[] = [
  { id: 'removal', label: 'Removal', functions: [fn('removal.wipe', 'Board wipe', 'Destroys everything'), fn('removal.destroy', 'Destroy target')] },
  { id: 'sacrifice', label: 'Sacrifice', functions: [fn('sacrifice.outlet', 'Sacrifice outlet')] },
];

describe('card functions', () => {
  it('finds functions by label, description or family, every word needed', () => {
    const ids = (q: string) => searchFunctions(FAMILIES, q).flatMap((f) => f.functions.map((x) => x.id));
    expect(ids('')).toHaveLength(3);
    expect(ids('Wipe')).toEqual(['removal.wipe']);
    expect(ids('everything')).toEqual(['removal.wipe']);
    expect(ids('removal target')).toEqual(['removal.destroy']);
    expect(ids('sacrifice wipe')).toEqual([]);
  });

  it('names the choice, falling back to the id of a function that is gone', () => {
    const labels = functionLabels(FAMILIES);
    expect(choiceSummary([], labels)).toBe('Any function');
    expect(choiceSummary(['removal.wipe'], labels)).toBe('Board wipe');
    expect(choiceSummary(['old.id', 'removal.wipe'], labels)).toBe('old.id +1');
  });

  it('keeps every card until something is chosen', () => {
    expect(doesFunctions(null, undefined)).toBe(true);
    expect(doesFunctions('a', new Set(['a']))).toBe(true);
    expect(doesFunctions('b', new Set(['a']))).toBe(false);
    expect(doesFunctions(null, new Set(['a']))).toBe(false);
  });
});
