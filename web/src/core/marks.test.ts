import { describe, expect, it } from 'vitest';
import { addMarks, copyMarkedLabel, copyMarkedTip, loadMarks, markAllLabel, markBadge, markMenu, saveMarks } from './marks';

describe('copy marked', () => {
  it('asks you to mark cards when none are marked', () => {
    expect(copyMarkedLabel(0)).toBe('Mark cards to copy them as a list');
  });
  it('counts the marked cards', () => {
    expect(copyMarkedLabel(1)).toBe('Copy 1 marked card as a list');
    expect(copyMarkedLabel(7)).toBe('Copy 7 marked cards as a list');
    expect(copyMarkedLabel(2, 'deck')).toBe('Copy 2 marked decks as a list');
  });
  it('tooltip: copied, then building, then a failure, else the label', () => {
    const label = 'Copy 2 marked cards as a list';
    expect(copyMarkedTip({ copied: true, busy: false, failure: null, label })).toBe('Copied');
    expect(copyMarkedTip({ copied: false, busy: true, failure: null, label })).toBe('Building list…');
    expect(copyMarkedTip({ copied: false, busy: false, failure: 'Nothing to copy', label })).toBe('Nothing to copy');
    expect(copyMarkedTip({ copied: false, busy: false, failure: null, label })).toBe(label);
  });
  it('caps the badge', () => {
    expect(markBadge(7)).toBe('7');
    expect(markBadge(140)).toBe('99+');
  });
  it('marks all shown cards', () => {
    expect(markAllLabel(214)).toBe('Mark all 214 shown cards');
    expect(markAllLabel(1)).toBe('Mark the 1 shown card');
    expect(markAllLabel(3, 'deck')).toBe('Mark all 3 shown decks');
  });
});

describe('mark all in the Copy-list menu', () => {
  it('offers Mark all only to a view that can mark and shows cards', () => {
    expect(markMenu(undefined)).toMatchObject({ offerMarkAll: false, canMarkAll: false, offerClear: false });
    expect(markMenu({ count: 0, markAll: false, shown: 5 }).offerMarkAll).toBe(false);
    expect(markMenu({ count: 0, markAll: true, shown: 0 }).offerMarkAll).toBe(false);
    expect(markMenu({ count: 0, markAll: true, shown: 5, unmarkedShown: 5 })).toMatchObject({ offerMarkAll: true, canMarkAll: true, markAllDisabled: false });
  });
  it('disables Mark all once every shown card is marked (and the menu stays shut on that alone)', () => {
    const m = markMenu({ count: 5, markAll: true, shown: 5, unmarkedShown: 0 });
    expect(m).toMatchObject({ offerMarkAll: true, markAllDisabled: true, canMarkAll: false, offerClear: true });
  });
  it('offers Clear only with marks', () => {
    expect(markMenu({ count: 2, markAll: false }).offerClear).toBe(true);
    expect(markMenu({ count: 0, markAll: true, shown: 3 }).offerClear).toBe(false);
  });
});

describe('marks set', () => {
  it('adds keys as a union, keeping the same set when nothing is new', () => {
    const sel = new Set(['a', 'b']);
    expect([...addMarks(sel, ['b', 'c', 'c'])].sort()).toEqual(['a', 'b', 'c']);
    expect(addMarks(sel, ['a', 'b'])).toBe(sel);
    expect(addMarks(sel, [])).toBe(sel);
  });

  const memory = () => {
    const m = new Map<string, string>();
    return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), removeItem: (k: string) => void m.delete(k) };
  };
  it('round-trips through storage', () => {
    const store = memory();
    expect(saveMarks(store, 'k', new Set(['x', 'y']))).toBe(true);
    expect([...loadMarks(store, 'k')]).toEqual(['x', 'y']);
    expect(loadMarks(store, 'missing').size).toBe(0);
  });
  it('reads malformed storage as no marks', () => {
    const store = memory();
    store.setItem('bad', '{not json');
    store.setItem('obj', '{"a":1}');
    store.setItem('mixed', '["a",2,null]');
    expect(loadMarks(store, 'bad').size).toBe(0);
    expect(loadMarks(store, 'obj').size).toBe(0);
    expect([...loadMarks(store, 'mixed')]).toEqual(['a']);
  });
  it('reports a refused write (quota) instead of throwing, dropping the older stored marks', () => {
    const store = memory();
    saveMarks(store, 'k', new Set(['old']));
    const full = { ...store, setItem: () => { throw new DOMException('full', 'QuotaExceededError'); } };
    expect(saveMarks(full, 'k', new Set(['old', 'new']))).toBe(false);
    expect(loadMarks(store, 'k').size).toBe(0);
  });
});
