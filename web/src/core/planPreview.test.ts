import { describe, expect, it } from 'vitest';
import totals from '../../../tests/fixtures/checklist/totals.json' with { type: 'json' };
import { planPreview } from '../../e2e/planPreview';

// The e2e mock of the server's review plan follows the same rule as count_edit.plan_counts.
describe('e2e planPreview', () => {
  it('matches the golden totals', () => {
    const changes = totals.changes.map((c) => ({ ...c, finish: c.finish as 'nonfoil' | 'foil' }));
    const p = planPreview(totals.cards, changes);
    const want = totals.expected;
    expect(p.copies_added).toBe(want.copies_added);
    expect(p.copies_removed).toBe(want.copies_removed);
    expect(p.value_change).toBeCloseTo(want.value_change, 2);
    expect(p.unpriced).toBe(want.unpriced);
    expect(p.mode).toBe(want.mode);
    expect(p.below_pledged.map((b) => ({ scryfall_id: b.scryfall_id, finish: b.finish }))).toEqual(want.below_pledged);
    expect(p.ok).toBe(false);
  });
});
