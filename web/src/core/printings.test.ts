import { describe, expect, it } from 'vitest';
import type { PrintingOut } from './api';
import { pageOf, printingLines, printingTitle } from './printings';

const p = { set_code: 'znr', set_name: 'Zendikar Rising', collector_number: '24', price_usd: 0.41, price_usd_foil: 1.64, released_at: '2020-09-25', owned: {} } as PrintingOut;

describe('a printing in the Printings tab', () => {
  it('says which it is, what it costs and what you own', () => {
    expect(printingLines(p)).toEqual({ which: 'ZNR #24', worth: '$0.41' });
    expect(printingLines({ ...p, price_usd: null, owned: { nonfoil: 1, foil: 2 } }).worth).toBe('✦ $1.64 · own 3');
    expect(printingLines({ ...p, price_usd: null, price_usd_foil: null }).worth).toBe('—');
    expect(printingTitle(p)).toBe('Zendikar Rising · #24 · Sep 25, 2020');
  });
  it('opens on the page holding this printing', () => {
    expect([pageOf(7, 5), pageOf(0, 5), pageOf(-1, 5), pageOf(3, 0)]).toEqual([5, 0, 0, 0]);
  });
});
