import type { PrintingOut } from './api';
import { fmtPriceDay } from './priceChart';
import { fmtUsd } from './format';

/** The lines under a printing's picture: which one it is, then its price and your copies. */
export function printingLines(p: PrintingOut): { which: string; worth: string } {
  const owned = Object.values(p.owned ?? {}).reduce<number>((n, q) => n + (q ?? 0), 0);
  const price = p.price_usd != null ? fmtUsd(p.price_usd) : p.price_usd_foil != null ? `✦ ${fmtUsd(p.price_usd_foil)}` : '—';
  return { which: `${p.set_code.toUpperCase()} #${p.collector_number}`, worth: owned ? `${price} · own ${owned}` : price };
}

/** Its set and release day in full, for the tooltip. */
export const printingTitle = (p: PrintingOut): string =>
  [p.set_name ?? p.set_code.toUpperCase(), `#${p.collector_number}`, p.released_at && fmtPriceDay(p.released_at)].filter(Boolean).join(' · ');

/** The first item of the page holding item `index`. */
export const pageOf = (index: number, count: number): number => (count > 0 ? Math.max(0, Math.floor(index / count) * count) : 0);
