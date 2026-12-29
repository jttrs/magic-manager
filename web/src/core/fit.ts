// How much of a list fits a box that never scrolls (the card inspector's tabs), and the
// words for the page shown.

export type FitSize = { rowPx: number; colPx: number; maxCols: number };

/** Columns a box of this width holds: at least one, at most `maxCols`. */
export const fitColumns = (width: number, { colPx, maxCols }: FitSize): number => Math.max(1, Math.min(maxCols, Math.floor(width / colPx)));

/** The first of `sizes` (largest first) with room for two rows, else the last. */
export const pickFit = (height: number, sizes: readonly FitSize[]): number => {
  const i = sizes.findIndex((s) => height >= 2 * s.rowPx);
  return i < 0 ? sizes.length - 1 : i;
};

/** Items that fit (rows × columns); a measured box holds at least one, an unmeasured one none. */
export function fitCount(width: number, height: number, size: FitSize): number {
  if (width <= 0 || height <= 0) return 0;
  return Math.max(1, Math.floor(height / size.rowPx)) * fitColumns(width, size);
}

/** "1–6" (a lone item: "7"): the page from index `start`, `count` to a page, of `shown` items. */
export function pageLabel(start: number, count: number, shown: number): string {
  const first = start + 1;
  const last = Math.max(first, Math.min(start + count, shown));
  return first === last ? `${first}` : `${first}–${last}`;
}
