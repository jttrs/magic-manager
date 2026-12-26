import { describe, expect, it } from 'vitest';
import type { SimilarCardOut } from './api';
import { similarNote } from './similarCards';

const card = (o: Partial<SimilarCardOut>) => ({ printing: { type_line: 'Creature — Elf' }, owned: 0, free: 0, same: false, shared: [], ...o }) as SimilarCardOut;

describe('similarNote', () => {
  it('says how a card compares, and nothing when it does the same', () => {
    expect(similarNote(card({ same: true, shared: ['A', 'B'] }), 2)).toBe('Creature');
    expect(similarNote(card({ shared: ['A', 'B'] }), 2)).toBe('Creature · does this and more');
    expect(similarNote(card({ shared: ['A'] }), 2)).toBe('Creature · shares A');
    expect(similarNote(card({}), 2)).toBe('Creature · does something close');
  });
  it('counts your copies', () => {
    expect(similarNote(card({ same: true, owned: 3, free: 2 }), 1)).toBe('Creature · 2 unused');
    expect(similarNote(card({ same: true, owned: 3 }), 1)).toBe('Creature · 3 owned, none unused');
  });
});
