import { describe, expect, it } from 'vitest';
import cells from '../../../tests/fixtures/checklist/draft_cells.json' with { type: 'json' };
import { clearDraft, dropSavedFromDraft, newDraft, patchDraft } from '../../e2e/draftMock';

// The e2e mock of the server's draft follows the same rules as checklist_draft.py.
describe('e2e draft mock', () => {
  it('accepts every valid cell and refuses every invalid one, writing nothing', () => {
    const d = newDraft();
    expect(patchDraft(d, { base_rev: 0, set: cells.valid, drop: [] }).status).toBeUndefined();
    expect(Object.keys(d.cells).sort()).toEqual(Object.keys(cells.valid).sort());
    expect(d.rev).toBe(1);
    for (const bad of cells.invalid) {
      const r = patchDraft(d, { base_rev: 1, set: { 'a|nonfoil': { ...cells.valid['a|nonfoil'], qty: 5 }, [bad.key]: bad.cell }, drop: [] });
      expect(r.status, bad.why).toBe(422);
    }
    expect(d.rev).toBe(1);
    expect((d.cells['a|nonfoil'] as { qty: number }).qty).toBe(3);
  });

  it('reports a conflict, skips an empty patch, and clears only when there is something to clear', () => {
    const d = newDraft({ 'a|nonfoil': cells.valid['a|nonfoil'] });
    expect((patchDraft(d, { base_rev: 0, set: {}, drop: [] }).json as { conflict: boolean }).conflict).toBe(true);
    expect(d.rev).toBe(1);
    clearDraft(d);
    expect(d).toMatchObject({ rev: 2, cells: {} });
    clearDraft(d);
    expect(d.rev).toBe(2);
  });

  it('drops saved cells by what was saved and keeps one edited again', () => {
    const d = newDraft({
      'a|nonfoil': { ...cells.valid['a|nonfoil'], qty: 3, was: 1 },
      'b|foil': { ...cells.valid['b|foil'], qty: 4, was: 1, adds: true },
      'c|nonfoil': { ...cells.valid['c|nonfoil'], qty: 7, was: 0 },
    });
    dropSavedFromDraft(d, [
      { scryfall_id: 'a', finish: 'nonfoil', qty: 3 },
      { scryfall_id: 'b', finish: 'foil', add: 3 },
      { scryfall_id: 'c', finish: 'nonfoil', qty: 5 }, // edited to 7 since
    ]);
    expect(Object.keys(d.cells)).toEqual(['c|nonfoil']);
    expect(d.rev).toBe(2);
  });
  it('ignores an edit older than the stored one, like the server', () => {
    const a = cells.valid['a|nonfoil'];
    const d = newDraft();
    patchDraft(d, { base_rev: 0, set: { 'a|nonfoil': { ...a, qty: 6 } }, drop: [], at: { 'a|nonfoil': 200 } });
    patchDraft(d, { base_rev: 1, set: { 'a|nonfoil': { ...a, qty: 5 } }, drop: [], at: { 'a|nonfoil': 100 } });
    expect((d.cells['a|nonfoil'] as { qty: number }).qty).toBe(6);
    expect(d.rev).toBe(1);
    dropSavedFromDraft(d, [{ scryfall_id: 'a', finish: 'nonfoil', qty: 6 }]);
    patchDraft(d, { base_rev: 2, set: { 'a|nonfoil': { ...a, qty: 6 } }, drop: [], at: { 'a|nonfoil': 200 } }); // the saved edit, late
    expect(d.cells).toEqual({});
  });
});
