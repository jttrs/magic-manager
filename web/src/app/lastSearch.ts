// Each page's last search (its filters, sort, open tab …), so the top nav and a section's tabs
// return you to the page as you left it instead of resetting it. Kept per browser tab
// (sessionStorage); only when a write fails (blocked or full) does it live in memory, for this
// tab only (the same rule as app/localPref.ts). A page's own links still go wherever they say —
// only the "go to this page" links read this. Forgotten when the session ends (sign-out, 401,
// account deleted), so the next account on this tab never sees them.

import { useSyncExternalStore } from 'react';

const KEY = 'mm.lastSearch';
type Searches = Record<string, Record<string, unknown>>;

let memory: Searches = {};
let blocked = false; // a write failed: `memory` holds the value
let version = 0;
const listeners = new Set<() => void>();

function read(): Searches {
  if (blocked) return memory;
  try {
    const raw = sessionStorage.getItem(KEY);
    const v: unknown = raw ? JSON.parse(raw) : {};
    return v && typeof v === 'object' && !Array.isArray(v) ? (v as Searches) : {};
  } catch {
    return memory; // storage unreadable
  }
}

function changed(): void {
  version += 1;
  for (const l of listeners) l();
}

/** Keys that ask a page to do something once (not how it looks), so never replayed:
 *  Decks `add` opens an imported deck's add review and is cleared once the deck loads. */
const ONE_SHOT: Record<string, readonly string[]> = { '/decks': ['add'] };

/** Remember `search` as the page at `path` was last seen (its one-shot keys left out). */
export function rememberSearch(path: string, search: Record<string, unknown>): void {
  const drop = ONE_SHOT[path];
  const kept = drop ? Object.fromEntries(Object.entries(search).filter(([k]) => !drop.includes(k))) : search;
  const all = { ...read(), [path]: kept };
  memory = all;
  try {
    sessionStorage.setItem(KEY, JSON.stringify(all));
    blocked = false;
  } catch {
    blocked = true;
  }
  changed();
}

/** Forget every page's search (the session ended: they belong to whoever was signed in). */
export function forgetSearches(): void {
  memory = {};
  blocked = false;
  try {
    sessionStorage.removeItem(KEY);
  } catch {
    // storage unreadable: nothing stored to remove
  }
  changed();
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
