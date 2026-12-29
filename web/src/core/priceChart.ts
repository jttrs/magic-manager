// Price-line charts: scaling, windows and readouts. Framework-free; geometry is a
// 0–100 box (x = time, y = price; 0 is the top).
import type { DayPriceOut } from './api';
import { fmtUsd } from './format';

/** What a card's chart follows: this exact printing, or the cheapest one each day. */
export type PricePrinting = 'this' | 'any';

export type PriceWindow = '90d' | '1y' | 'all';
export const PRICE_WINDOWS: { value: PriceWindow; label: string }[] = [
  { value: '90d', label: '3 months' },
  { value: '1y', label: '1 year' },
  { value: 'all', label: 'All' },
];
const WINDOW_DAYS: Record<PriceWindow, number> = { '90d': 90, '1y': 365, all: Infinity };

const r1 = (v: number) => Math.round(v * 10) / 10;
const ms = (day: string) => Date.parse(day);

/** The box's axes: time spans the readings; price is padded and never below $0. `extra` = other
 *  prices the axis must include (a target). */
export function plotScale(points: { at: string; price: number }[], extra: number[] = []) {
  let [t0, t1, lo, hi] = [Infinity, -Infinity, Infinity, -Infinity];
  for (const p of points) {
    t0 = Math.min(t0, ms(p.at));
    t1 = Math.max(t1, ms(p.at));
  }
  for (const v of [...points.map((p) => p.price), ...extra]) {
    lo = Math.min(lo, v);
    hi = Math.max(hi, v);
  }
  const pad = hi === lo ? Math.max(hi * 0.05, 1) : (hi - lo) * 0.08;
  lo = Math.max(0, lo - pad);
  hi += pad;
  const at = (iso: string) => (t1 === t0 ? 50 : ((ms(iso) - t0) / (t1 - t0)) * 100);
  return {
    t0, t1, lo, hi,
    x: (iso: string) => r1(at(iso)),
    /** `x` unrounded: past 1,000 days, rounded ones would share a place. */
    at,
    y: (price: number) => r1(((hi - price) / (hi - lo)) * 100),
  };
}

export type PriceSeries = { key: string; label: string; points: DayPriceOut[] };
type PriceLine = PriceSeries & {
  /** 0 = solid, then dash patterns. */
  style: number;
  path: string;
  first: number; low: number; high: number; now: number;
};
export type PriceChart = {
  lines: PriceLine[];
  hi: number; lo: number;
  from: string; to: string;
  /** Every day with a price on any line, oldest first: the crosshair's stops and the table's rows. */
  days: { day: string; x: number; prices: (number | null)[]; ys: (number | null)[] }[];
  summary: string;
};

const dayFmt = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' });
/** "Nov 12, 2026": a price's day, read as stamped (UTC). */
export const fmtPriceDay = (day: string) => dayFmt.format(new Date(`${day}T00:00:00Z`));

/** The points inside the window, which counts back from the newest price on any line. */
export function inWindow(series: PriceSeries[], window: PriceWindow): PriceSeries[] {
  const last = Math.max(...series.flatMap((s) => (s.points.length ? [ms(s.points[s.points.length - 1].day)] : [])));
  const from = last - WINDOW_DAYS[window] * 86_400_000;
  return series.map((s) => ({ ...s, points: s.points.filter((p) => ms(p.day) >= from) }));
}

/** Null when no line has two prices to join. */
export function priceChart(series: PriceSeries[]): PriceChart | null {
  const drawn = series.map((s, style) => ({ ...s, style })).filter((s) => s.points.length > 0);
  if (!drawn.some((s) => s.points.length > 1)) return null;
  const all = drawn.flatMap((s) => s.points.map((p) => ({ at: p.day, price: p.usd })));
  const { lo, hi, x, y, at } = plotScale(all);
  const lines = drawn.map((s): PriceLine => {
    const usd = s.points.map((p) => p.usd);
    const xy = s.points.map((p) => `${x(p.day)} ${y(p.usd)}`);
    return {
      ...s,
      // A lone price still shows: a zero-length stroke with a round cap is a dot.
      path: xy.length === 1 ? `M${xy[0]}h0` : `M${xy.join('L')}`,
      first: usd[0], now: usd[usd.length - 1], low: usd.reduce((a, b) => Math.min(a, b)), high: usd.reduce((a, b) => Math.max(a, b)),
    };
  });
  const byDay = lines.map((l) => new Map(l.points.map((p) => [p.day, p.usd])));
  const days = [...new Set(all.map((p) => p.at))].sort().map((day) => {
    const prices = byDay.map((m) => m.get(day) ?? null);
    return { day, x: at(day), prices, ys: prices.map((p) => (p == null ? null : y(p))) };
  });
  const [from, to] = [days[0].day, days[days.length - 1].day];
  return {
    lines, hi, lo, from, to, days,
    summary: `${fmtPriceDay(from)} to ${fmtPriceDay(to)}. ${lines.map((l) => `${l.label}: ${fmtUsd(l.first)} to ${fmtUsd(l.now)}, low ${fmtUsd(l.low)}, high ${fmtUsd(l.high)}`).join('. ')}.`,
  };
}

/** The stop nearest a pointer at `x` (0–100). */
export function nearestDay(chart: PriceChart, x: number): number {
  let best = 0;
  chart.days.forEach((d, i) => { if (Math.abs(d.x - x) < Math.abs(chart.days[best].x - x)) best = i; });
  return best;
}

const signed = new Intl.NumberFormat(undefined, { style: 'percent', maximumFractionDigits: 1, signDisplay: 'exceptZero' });
/** "+$4.20 (+6.9%)"; an unknown percentage is left out. */
export function changeText(usd: number, pct: number | null | undefined): string {
  const sign = usd > 0 ? '+' : usd < 0 ? '−' : '';
  return `${sign}${fmtUsd(Math.abs(usd))}${pct == null ? '' : ` (${signed.format(pct).replace('-', '−')})`}`;
}
