// Each page's last search (its filters, sort, open tab …), so the top nav and a section's tabs
// return you to the page as you left it instead of resetting it. Kept per browser tab
// (sessionStorage); memory only when storage is blocked. A page's own links still go wherever
// they say — only the "go to this page" links read this.

import { useSyncExternalStore } from 'react';

const KEY = 'mm.lastSearch';
type Searches = Record<string, Record<string, unknown>>;

let memory: Searches = {};
let version = 0;
const listeners = new Set<() => void>();

function read(): Searches {
  try {
    const raw = sessionStorage.getItem(KEY);
    const v: unknown = raw ? JSON.parse(raw) : {};
    return v && typeof v === 'object' && !Array.isArray(v) ? (v as Searches) : {};
  } catch {
    return memory;
  }
}

/** Remember `search` as the page at `path` was last seen. */
export function rememberSearch(path: string, search: Record<string, unknown>): void {
  const all = { ...read(), [path]: search };
  memory = all;
  try {
    sessionStorage.setItem(KEY, JSON.stringify(all));
  } catch {
    // blocked or full: `memory` holds it for this tab
  }
  version += 1;
  for (const l of listeners) l();
}

/** Re-render when any page's remembered search changes; read them with `lastSearch`. */
export function useLastSearches(): number {
  return useSyncExternalStore(subscribe, () => version);
}

function subscribe(l: () => void): () => void {
  listeners.add(l);
  return () => { listeners.delete(l); };
}

/** The search the page at `path` was last seen with; `{}` = never visited (its defaults). */
export function lastSearch(path: string): Record<string, unknown> {
  return read()[path] ?? {};
}
