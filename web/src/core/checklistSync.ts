// Edit counts draft sync: the server keeps the draft per user
// (GET/PATCH/DELETE /api/collection/checklist/draft, engine `checklist_draft`);
// this browser keeps a cache of it plus the edits not yet sent. Framework-free.
//
// The model: `server` = the last draft the server returned, `pending` = per-cell
// edits made here since (a cell → its new entry, or null to drop it). What the
// sheet shows is `view(server, pending)`. A PATCH sends `pending` with the time each
// edit was made (`at`); the server applies it per cell — the newest edit of a cell
// wins, whatever order requests arrive in — and returns the whole draft.
import type { ChecklistDraftOut, ChecklistDraftPatchIn, DraftCell } from './api';
import { readDraft, type Draft, type DraftEntry } from './checklist';

/** Cell edits not yet on the server: the new entry, or null to drop the cell. */
export type Pending = Readonly<Record<string, DraftEntry | null>>;

/** When each pending edit was made (ms since the epoch), by cell. */
export type EditTimes = Readonly<Record<string, number>>;

/** What this browser caches (localStorage). `at` is absent in caches written before
 *  edits were timed: an edit without a time always applies on the server. */
export type DraftCache = { v: 2; rev: number; server: Draft; pending: Pending; at?: EditTimes; last?: number };

/** The time for an edit made now: on the server's clock (`now` already corrected), and
 *  always after every edit this browser has made or heard of (`c.last`). The clock
 *  offset jitters by the network delay, and an edit timed before an earlier one of the
 *  same cell would be ignored by the server. */
export const editTime = (c: DraftCache, now: number): number => Math.max(Math.round(now), (c.last ?? -1) + 1);

export const emptyCache = (): DraftCache => ({ v: 2, rev: 0, server: {}, pending: {} });

/** Where this browser keeps the cache: one key per signed-in account (hosted), so an
 *  account never reads — or uploads — another's draft; the bare key locally. */
export const CHECKLIST_CACHE_KEY = 'mm.collection.checklist';
export const checklistCacheKey = (user: string | null): string => (user ? `${CHECKLIST_CACHE_KEY}:${user}` : CHECKLIST_CACHE_KEY);

function sameEntry(a: DraftEntry | null | undefined, b: DraftEntry | null | undefined): boolean {
  if (!a || !b) return !a && !b;
  return (
    a.id === b.id && a.finish === b.finish && a.qty === b.qty && a.was === b.was && a.min === b.min &&
    a.unit === b.unit && a.name === b.name && a.family === b.family &&
    !!a.moved === !!b.moved && !!a.adds === !!b.adds
  );
}

/** The per-cell edits that turn `prev` into `next`. */
export function diffOps(prev: Draft, next: Draft): Pending {
  const out: Record<string, DraftEntry | null> = {};
  for (const [k, e] of Object.entries(next)) if (!sameEntry(prev[k], e)) out[k] = e;
  for (const k of Object.keys(prev)) if (!(k in next)) out[k] = null;
  return out;
}

/** Later edits on top of earlier ones (a cell keeps only its newest edit). */
export const addOps = (pending: Pending, ops: Pending): Pending => ({ ...pending, ...ops });

/** This tab's edits, made at `when` (ms), added to the unsent ones. */
export function addEdits(c: DraftCache, ops: Pending, when: number): DraftCache {
  const at: Record<string, number> = { ...c.at };
  for (const k of Object.keys(ops)) at[k] = when;
  return { ...c, pending: addOps(c.pending, ops), at, last: Math.max(c.last ?? -1, when) };
}

/** Only the times of edits still pending. */
function timesFor(at: EditTimes | undefined, pending: Pending): Record<string, number> {
  const out: Record<string, number> = {};
  for (const k of Object.keys(pending)) if (at && Number.isInteger(at[k])) out[k] = at[k];
  return out;
}

/** A draft with the edits applied. */
export function applyOps(draft: Draft, ops: Pending): Draft {
  const out: Record<string, DraftEntry> = { ...draft };
  for (const [k, e] of Object.entries(ops)) {
    if (e) out[k] = e;
    else delete out[k];
  }
  return out;
}

/** What the sheet shows: the server's draft with this browser's unsent edits on top. */
export const view = (c: DraftCache): Draft => applyOps(c.server, c.pending);

export const hasPending = (c: DraftCache): boolean => Object.keys(c.pending).length > 0;

/** The PATCH body for the unsent edits. */
export function toPatch(c: DraftCache): ChecklistDraftPatchIn {
  const set: Record<string, DraftCell> = {};
  const drop: string[] = [];
  for (const [k, e] of Object.entries(c.pending)) {
    if (e) set[k] = { ...e };
    else drop.push(k);
  }
  return { base_rev: c.rev, set, drop, at: timesFor(c.at, c.pending) };
}

/** The server's cells as sheet entries (the same guard as the local cache). */
const fromServer = (cells: ChecklistDraftOut['cells']): Draft => readDraft(JSON.stringify(cells));

/** After a PATCH that sent `sent` came back with `out`: the sent edits are on the
 *  server, so they are never sent again — only edits made here while it was in
 *  flight (a cell edited again) stay. Take the server's draft unless a newer read
 *  already arrived (`out.rev` below the cached rev). */
export function afterPatch(c: DraftCache, sent: Pending, out: ChecklistDraftOut, sentAt?: EditTimes): DraftCache {
  const pending: Record<string, DraftEntry | null> = {};
  for (const [k, e] of Object.entries(c.pending)) {
    // Kept: not sent, sent with another value, or edited again since (newer than the
    // sent edit, even with the same value — the server may have ignored the sent one).
    const newer = sentAt?.[k] !== undefined && (c.at?.[k] ?? -1) > sentAt[k];
    if (!(k in sent) || !sameEntry(sent[k], e) || newer) pending[k] = e;
  }
  const at = timesFor(c.at, pending);
  if (out.rev < c.rev) return { ...c, pending, at };
  return { v: 2, rev: out.rev, server: fromServer(out.cells), pending, at, last: c.last };
}

/** A server read: take it, keep every unsent edit on top. An older rev than the one
 *  cached is a stale read and changes nothing — unless `trust` (the first read made
 *  since this page opened, or the read before a save): the server's rev can go back
 *  (a restored backup), and the cache must follow it rather than ignore it forever. */
export function afterFetch(c: DraftCache, out: ChecklistDraftOut, trust = false): DraftCache {
  if (!trust && out.rev < c.rev) return c;
  return { ...c, rev: out.rev, server: fromServer(out.cells) };
}

/** The cache from localStorage. A pre-sync value (a bare draft) becomes edits to
 *  send, so a draft made before the server kept drafts is uploaded, not lost. */
export function readCache(raw: string | null): DraftCache {
  if (!raw) return emptyCache();
  let obj: unknown;
  try {
    obj = JSON.parse(raw);
  } catch {
    return emptyCache();
  }
  if (!obj || typeof obj !== 'object') return emptyCache();
  const o = obj as Partial<DraftCache> & Record<string, unknown>;
  if (o.v !== 2) return { ...emptyCache(), pending: readDraft(raw) };
  return {
    v: 2,
    rev: Number.isInteger(o.rev) && (o.rev as number) >= 0 ? (o.rev as number) : 0,
    server: readDraft(JSON.stringify(o.server ?? {})),
    pending: readOps(o.pending),
    at: readTimes(o.at),
    ...(Number.isInteger(o.last) && (o.last as number) >= 0 ? { last: o.last as number } : {}),
  };
}

export const writeCache = (c: DraftCache): string | null =>
  Object.keys(c.server).length || hasPending(c) || c.last !== undefined ? JSON.stringify(c) : null;

/** Edits another tab of this browser made (sent over the tab channel): taken as if made
 *  here, so every tab shows them and caches them — a tab closed while offline leaves
 *  its edits with the others. A cell this tab already shows that way adds nothing, and
 *  an edit older than this tab's own unsent edit of the cell loses to it (the same
 *  newest-edit-wins rule as the server). */
export function receiveOps(c: DraftCache, ops: Pending, at: EditTimes = {}): DraftCache {
  const shown = view(c);
  const fresh: Record<string, DraftEntry | null> = {};
  const times: Record<string, number> = { ...c.at };
  for (const [k, e] of Object.entries(ops)) {
    if (sameEntry(shown[k], e)) continue;
    if (at[k] !== undefined && k in c.pending && (c.at?.[k] ?? -1) > at[k]) continue;
    fresh[k] = e;
    if (at[k] !== undefined) times[k] = at[k];
    else delete times[k];
  }
  const heard = Math.max(c.last ?? -1, ...Object.values(at));
  if (!Object.keys(fresh).length) return heard > (c.last ?? -1) ? { ...c, last: heard } : c;
  return { ...c, pending: addOps(c.pending, fresh), at: times, last: heard };
}

/** Edit times read back (cache or tab channel): whole non-negative ms only. */
function readTimes(raw: unknown): Record<string, number> {
  if (!raw || typeof raw !== 'object') return {};
  const out: Record<string, number> = {};
  for (const [k, t] of Object.entries(raw as Record<string, unknown>)) if (Number.isInteger(t) && (t as number) >= 0) out[k] = t as number;
  return out;
}

/** What one tab tells the others: its edits and when it made them. */
export type TabMessage = { ops: Pending; at: EditTimes };

/** How far this browser's clock is behind the server's (ms; add it to `Date.now()`),
 *  from a response's `server_time` and when the response arrived here. Edits are timed
 *  on the server's clock so a device whose clock is wrong still orders its edits right
 *  against other devices' (off by at most the network delay). */
export const clockOffset = (serverTime: number, receivedAt: number): number =>
  Number.isFinite(serverTime) && Number.isFinite(receivedAt) ? Math.round(serverTime - receivedAt) : 0;

/** How long to wait before retrying a draft sync after `failures` failed tries in a row
 *  (1 = the first): 10 s, doubling, at most 5 minutes — a server that keeps failing
 *  isn't asked every 10 s. */
export const retryDelay = (failures: number): number => Math.min(10_000 * 2 ** Math.max(0, failures - 1), 300_000);

/** What the tab that sent a PATCH tells the others once it lands: the edits it sent and
 *  the server's answer, so they drop the same edits instead of sending them again. */
export type TabAck = { ack: { sent: Pending; at: EditTimes; out: ChecklistDraftOut } };

/** A tab-channel ack, checked; null when the message isn't one. */
export function readAck(raw: unknown): { sent: Pending; at: EditTimes; out: ChecklistDraftOut } | null {
  if (!raw || typeof raw !== 'object' || !('ack' in raw)) return null;
  const a = (raw as { ack?: { sent?: unknown; at?: unknown; out?: unknown } }).ack;
  const out = a?.out as Partial<ChecklistDraftOut> | undefined;
  if (!out || typeof out !== 'object' || !Number.isInteger(out.rev) || !out.cells || typeof out.cells !== 'object') return null;
  return { sent: readOps(a?.sent), at: readTimes(a?.at), out: out as ChecklistDraftOut };
}

/** What a tab sends when it opens its channel; the others answer with their unsent edits. */
export const TAB_HELLO = { hello: 1 } as const;
export const isHello = (raw: unknown): boolean => !!raw && typeof raw === 'object' && (raw as { hello?: unknown }).hello === 1;

/** A tab-channel message, checked (a tab still running older code sends bare edits). */
export function readMessage(raw: unknown): TabMessage {
  if (raw && typeof raw === 'object' && 'ops' in raw) {
    const m = raw as { ops?: unknown; at?: unknown };
    return { ops: readOps(m.ops), at: readTimes(m.at) };
  }
  return { ops: readOps(raw), at: {} };
}

/** Edits from the tab channel, checked like the cache (another tab may run older code). */
export function readOps(raw: unknown): Pending {
  if (!raw || typeof raw !== 'object') return {};
  const entries = Object.entries(raw as Record<string, unknown>);
  const kept = readDraft(JSON.stringify(Object.fromEntries(entries.filter(([, e]) => e !== null))));
  const dropped = entries.filter(([, e]) => e === null).map(([k]) => [k, null] as const);
  return { ...kept, ...Object.fromEntries(dropped) };
}
