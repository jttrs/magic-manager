import { describe, expect, it } from 'vitest';
import { changeText, inWindow, nearestDay, priceChart, type PriceSeries } from './priceChart';

const s = (key: string, ...points: [string, number][]): PriceSeries => ({ key, label: key, points: points.map(([day, usd]) => ({ day, usd })) });

describe('priceChart', () => {
  const chart = priceChart([s('Nonfoil', ['2026-01-01', 1], ['2026-01-11', 3]), s('Foil', ['2026-01-06', 5])])!;

  it('scales every line to one axis, time left to right and price upwards', () => {
    expect(chart.days.map((d) => [d.day, d.x, d.prices])).toEqual([
      ['2026-01-01', 0, [1, null]],
      ['2026-01-06', 50, [null, 5]],
      ['2026-01-11', 100, [3, null]],
    ]);
    const [low, high] = [chart.days[0].ys[0]!, chart.days[1].ys[1]!];
    expect(high).toBeLessThan(low);
    expect(chart.lines.map((l) => [l.first, l.low, l.high, l.now])).toEqual([[1, 1, 3, 3], [5, 5, 5, 5]]);
  });

  it('draws a lone price as a dot and says it all in words', () => {
    expect(chart.lines[1].path).toMatch(/^M50 [\d.]+h0$/);
    expect(chart.summary).toContain('Nonfoil: $1.00 to $3.00');
  });

  it('is null until some line has two prices', () => {
    expect(priceChart([])).toBeNull();
    expect(priceChart([s('Nonfoil', ['2026-01-01', 1]), s('Foil', ['2026-01-06', 5])])).toBeNull();
  });

  it('never drops the axis below $0', () => {
    expect(priceChart([s('a', ['2026-01-01', 0.01], ['2026-01-11', 9])])!.lo).toBe(0);
  });

  it('finds the day nearest the pointer', () => {
    expect([-5, 20, 60, 130].map((x) => nearestDay(chart, x))).toEqual([0, 0, 1, 2]);
  });
});

it('gives every day of a long history its own place, so the arrow keys never stick', () => {
  const days = Array.from({ length: 1100 }, (_, i): [string, number] => [new Date(Date.UTC(2024, 1, 8) + i * 864e5).toISOString().slice(0, 10), 1 + (i % 7)]);
  const long = priceChart([s('a', ...days)])!;
  expect(long.days.map((d) => nearestDay(long, d.x))).toEqual(days.map((_, i) => i));
});

it('a window counts back from the newest price on any line', () => {
  const series = [s('a', ['2026-01-01', 1], ['2026-06-01', 2]), s('b', ['2026-05-01', 1]), s('c')];
  expect(inWindow(series, '90d').map((x) => x.points.length)).toEqual([1, 1, 0]);
  expect(inWindow(series, 'all')).toEqual(series);
});

it('writes a change with its sign', () => {
  expect(changeText(4.2, 0.069)).toBe('+$4.20 (+6.9%)');
  expect(changeText(-1731.57, -0.0544)).toBe('−$1,731.57 (−5.4%)');
  expect(changeText(0, 0)).toBe('$0.00 (0%)');
  expect(changeText(3, null)).toBe('+$3.00');
});
