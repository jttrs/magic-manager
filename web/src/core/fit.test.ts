import { describe, expect, it } from 'vitest';
import { fitColumns, fitCount, pageLabel, pickFit } from './fit';

const size = { rowPx: 52, colPx: 240, maxCols: 2 };

describe('pickFit', () => {
  const [big, small] = [{ rowPx: 188, colPx: 116, maxCols: 12 }, { rowPx: 148, colPx: 92, maxCols: 12 }];
  it('takes the largest size with room for two rows, else the smallest', () => {
    expect(pickFit(376, [big, small])).toBe(0);
    expect(pickFit(375, [big, small])).toBe(1);
    expect(pickFit(10, [big, small])).toBe(1);
    expect(pickFit(10, [big])).toBe(0);
  });
});

describe('fitCount', () => {
  it('counts whole rows in as many columns as fit', () => {
    expect(fitCount(239, 160, size)).toBe(3);
    expect(fitCount(480, 160, size)).toBe(6);
    expect(fitCount(900, 160, size)).toBe(6);
  });
  it('holds at least one in a measured box, none in an unmeasured one', () => {
    expect(fitCount(100, 10, size)).toBe(1);
    expect(fitCount(0, 160, size)).toBe(0);
    expect(fitCount(480, 0, size)).toBe(0);
  });
  it('has at least one column', () => {
    expect(fitColumns(100, size)).toBe(1);
  });
});

describe('pageLabel', () => {
  it('names the range shown, or the lone item', () => {
    expect(pageLabel(0, 6, 14)).toBe('1–6');
    expect(pageLabel(6, 6, 7)).toBe('7');
    expect(pageLabel(12, 6, 12)).toBe('13');
  });
});
