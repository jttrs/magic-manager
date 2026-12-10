// Copy-marked header action: the words for its tooltip / accessible name.

/** "Mark cards to copy them as a list" at 0; "Copy 7 marked cards as a list". */
export function copyMarkedLabel(count: number, noun = 'card'): string {
  if (count <= 0) return `Mark ${noun}s to copy them as a list`;
  return `Copy ${count} marked ${count === 1 ? noun : `${noun}s`} as a list`;
}

/** The tooltip, in precedence order: just copied, building, a failure, else the label. */
export function copyMarkedTip(s: { copied: boolean; busy: boolean; failure: string | null; label: string }): string {
  if (s.copied) return 'Copied';
  if (s.busy) return 'Building list…';
  return s.failure ?? s.label;
}

/** The count badge: a small number; anything past 99 reads 99+. */
export const markBadge = (count: number): string => (count > 99 ? '99+' : String(count));

/** "Mark all 214 shown cards"; "Mark the 1 shown card". */
export function markAllLabel(shown: number, noun = 'card'): string {
  return shown === 1 ? `Mark the 1 shown ${noun}` : `Mark all ${shown} shown ${noun}s`;
}

/** What the Copy-list menu offers for marks. `canMarkAll` also lets the menu open while
 *  nothing can be copied yet (there are unmarked shown cards to mark). */
export function markMenu(m?: { count: number; markAll: boolean; shown?: number; unmarkedShown?: number }) {
  const offerMarkAll = !!m?.markAll && (m.shown ?? 0) > 0;
  const markAllDisabled = m?.unmarkedShown === 0;
  return {
    offerMarkAll,
    markAllDisabled,
    canMarkAll: offerMarkAll && !markAllDisabled,
    offerClear: (m?.count ?? 0) > 0,
  };
}

/** The marks with `keys` added; the same set when nothing is new (no re-render). */
export function addMarks(sel: ReadonlySet<string>, keys: Iterable<string>): ReadonlySet<string> {
  const add = [...keys].filter((k) => !sel.has(k));
  return add.length ? new Set([...sel, ...add]) : sel;
}

type MarkStore = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>;

/** Stored marks; unreadable or malformed storage reads as no marks. */
export function loadMarks(store: MarkStore, key: string): Set<string> {
  try {
    const v: unknown = JSON.parse(store.getItem(key) ?? '[]');
    return new Set(Array.isArray(v) ? v.filter((k): k is string => typeof k === 'string') : []);
  } catch {
    return new Set();
  }
}

/** Store the marks; false when storage refuses (quota, private mode) — the marks then
 *  live only in memory for this page, and the older stored set is dropped so it can't
 *  come back on a reload. */
export function saveMarks(store: MarkStore, key: string, sel: ReadonlySet<string>): boolean {
  try {
    store.setItem(key, JSON.stringify([...sel]));
    return true;
  } catch {
    try {
      store.removeItem(key);
    } catch {
      // storage unusable altogether: nothing stored to go stale
    }
    return false;
  }
}
