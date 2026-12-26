import { describe, expect, it } from 'vitest';
import type { CommanderCardsOut } from './api';
import { commanderSections } from './commanderCards';

const card = (name: string, does: string[], owned = 0) => ({ printing: { scryfall_id: name, name, set_code: 'x', collector_number: '1', finishes: ['nonfoil'] }, owned, free: 0, inclusion_pct: null, does });
const section = (id: string, relation: string, cards: string[], total = cards.length) => ({ id, label: id.toUpperCase(), about: '', relation, because: [], total, cards });
const data = (o: object) => ({ best: { total: 0, cards: [] }, sections: [], cards: { a: card('Ant', ['WIPE', 'DRAW'], 2), b: card('Bee', ['WIPE']) }, ...o }) as unknown as CommanderCardsOut;

describe('commanderSections', () => {
  it('leads with best fits, then groups sections by relation', () => {
    const s = commanderSections(data({ best: { total: 40, cards: ['a'] }, sections: [section('feed', 'enabler', ['b']), section('wipe', 'same', ['a', 'b'], 9)] }));
    expect(s.map((x) => [x.key, x.level, x.meta])).toEqual([['best', 1, 'first 1 of 40'], ['same', 1, '1 function'], ['wipe', 2, 'first 2 of 9'], ['enabler', 1, '1 function'], ['feed', 2, '1']]);
    expect(s[0].items[0]).toMatchObject({ key: 'a', note: 'WIPE, DRAW', tags: ['2 owned · 0 unused'] });
    expect(s[2].items.map((c) => c.note)).toEqual(['also: DRAW', null]);
  });
  it('keeps the note short', () => {
    const s = commanderSections(data({ best: { total: 1, cards: ['a'] }, cards: { a: card('Ant', ['A', 'B', 'C', 'D']) } }));
    expect(s[0].items[0].note).toBe('A, B +2');
  });
  it('shows nothing for a commander without functions', () => expect(commanderSections(data({}))).toEqual([]));
});
