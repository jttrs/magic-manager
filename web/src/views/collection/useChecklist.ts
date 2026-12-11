import { ApiError, apiErrorFrom } from '../../core/apiError';
import { queryOptions, useQuery, useQueryClient } from '@tanstack/react-query';
import { useBlocker } from '@tanstack/react-router';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { meQuery } from '../../app/auth';
import { unwrap } from '../../app/queries';
import { collectionChecklist, collectionChecklistDraft, collectionChecklistDraftPatch, type ChecklistOut, type CollectionCardOut } from '../../core/api';
import { addPending, cellKey, confirmMoved, dropSaved, familyLabel, rebaseStale, setCell, setPending, summarize, toChanges, typeCell, type Draft, type EditMode, type Finish, type StaleRow } from '../../core/checklist';
import { addEdits, afterFetch, afterPatch, CHECKLIST_CACHE_KEY, checklistCacheKey, clockOffset, diffOps, editTime, hasPending, isHello, readAck, readCache, readMessage, receiveOps, retryDelay, TAB_HELLO, toPatch, view, writeCache, type DraftCache, type Pending, type TabAck, type TabMessage } from '../../core/checklistSync';

const draftQuery = () =>
  queryOptions({
    queryKey: ['checklistDraft'],
    queryFn: async ({ signal }) => unwrap(await collectionChecklistDraft({ signal })),
  });

/** Why a sync was refused, when the server said (a 4xx other than a timeout or the
 *  rate limit): retrying the same edits won't help. '' = couldn't reach the server. */
function syncReason(e: unknown): string {
  if (!(e instanceof ApiError) || e.status === null) return '';
  const s = e.status;
  return s >= 400 && s < 500 && s !== 408 && s !== 429 ? e.message : '';
}

/** The 409 body for counts that moved since the draft started (sets.StaleCounts). */
type StaleDetail = { message: string; stale: StaleRow[] };
const isStale = (d: unknown): d is StaleDetail =>
  !!d && typeof d === 'object' && Array.isArray((d as StaleDetail).stale) && typeof (d as StaleDetail).message === 'string';

/** Wait after the last edit before sending it to the server. */
const SYNC_DELAY_MS = 800;
/** Give up on a draft PATCH after this long: the edits stay and are sent again (a hung
 *  request would otherwise hold back every later edit until a reload). Re-sending is
 *  safe — a cell is set, not added to. */
const SYNC_TIMEOUT_MS = 15_000;
/** Browsers refuse a keepalive request whose body is over 64 KiB: a larger flush on
 *  leaving goes as a plain request (it may not finish; the edits stay cached here). */
const KEEPALIVE_MAX_BYTES = 60_000;
/** Try again this long after finding another tab sending (if its answer doesn't come). */
const RETRY_MS = 10_000;

/** An abort signal that fires after `ms`, on the page's timers (so tests can drive it). */
function timeoutSignal(ms: number): { signal: AbortSignal; clear: () => void } {
  const ctl = new AbortController();
  const t = setTimeout(() => ctl.abort(new DOMException('The draft sync timed out', 'TimeoutError')), ms);
  return { signal: ctl.signal, clear: () => clearTimeout(t) };
}

/** The checklist draft: kept on the server per user (this browser caches it and the
 *  edits not yet sent) until Save or Discard, one save = one ledger event. Warns
 *  before leaving Collection with unsaved counts. */
export function useChecklist() {
  const qc = useQueryClient();
  // Hosted: the gate renders the app only once someone is signed in, so `me` is cached.
  // Local: no `me`, one user, the bare key.
  const user = qc.getQueryData(meQuery().queryKey)?.user?.id ?? null;
  const key = checklistCacheKey(user);
  const [cache, setCache] = useState<DraftCache>(() => readCache(localStorage.getItem(key)));
  const draft = useMemo(() => view(cache), [cache]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<ChecklistOut | null>(null);
  /** null = in sync; '' = couldn't reach the server; else the server's reason. */
  const [syncError, setSyncError] = useState<string | null>(null);
  const summary = useMemo(() => summarize(draft), [draft]);
  const dirty = summary.cells > 0;

  // Every change goes through `update`, which moves the ref first: anything that reads
  // the cache between a change and the next render (an edit, a send) sees it.
  const cacheRef = useRef(cache);
  const update = useCallback((f: (c: DraftCache) => DraftCache) => {
    const next = f(cacheRef.current);
    if (next === cacheRef.current) return;
    cacheRef.current = next;
    setCache(next);
  }, []);
  const inFlight = useRef(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const retryTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  /** Server clock − this browser's clock (ms), from the last draft response. */
  const offset = useRef(0);
  const channel = useRef<BroadcastChannel | null>(null);

  useEffect(() => {
    try {
      const s = writeCache(cache);
      if (s) localStorage.setItem(key, s);
      else localStorage.removeItem(key);
    } catch {
      // storage full or blocked: the server still has every synced edit
    }
  }, [cache, key]);
  // A draft cached before drafts were kept per account can't be told apart: never upload it when hosted.
  useEffect(() => {
    if (user) localStorage.removeItem(CHECKLIST_CACHE_KEY);
  }, [user]);

  const serverDraft = useQuery({ ...draftQuery(), refetchOnWindowFocus: true });
  // The first read made since this page opened is the server's truth even at a lower rev (a restored backup).
  const trusted = useRef(false);
  const fresh = serverDraft.isFetchedAfterMount;
  useEffect(() => {
    const data = serverDraft.data;
    if (!data) return;
    const trust = fresh && !trusted.current;
    if (trust) trusted.current = true;
    offset.current = clockOffset(data.server_time, serverDraft.dataUpdatedAt);
    update((c) => afterFetch(c, data, trust));
  }, [serverDraft.data, serverDraft.dataUpdatedAt, fresh, update]);

  const mounted = useRef(true);
  /** Failed tries in a row (reset when a PATCH lands here or in another tab). */
  const failures = useRef(0);
  /** Try again after `ms` even with no new edit, focus or reconnect to trigger it. */
  const retryLater = useCallback((again: () => void, ms = RETRY_MS) => {
    if (retryTimer.current) clearTimeout(retryTimer.current);
    if (!mounted.current) return; // the view is gone: the edits stay cached for the next visit
    retryTimer.current = setTimeout(again, ms);
  }, []);

  /** One PATCH of the unsent edits; on success the other tabs are told, so they drop
   *  the same edits instead of sending them too. */
  const patch = useCallback(async (keepalive: boolean, again: () => void) => {
    const sent: Pending = cacheRef.current.pending;
    const body = toPatch(cacheRef.current);
    const sentAt = body.at ?? {};
    const small = !keepalive || new TextEncoder().encode(JSON.stringify(body)).length <= KEEPALIVE_MAX_BYTES;
    const limit = timeoutSignal(SYNC_TIMEOUT_MS);
    try {
      const out = unwrap(await collectionChecklistDraftPatch({ body, signal: limit.signal, keepalive: keepalive && small }));
      offset.current = clockOffset(out.server_time, Date.now());
      update((c) => afterPatch(c, sent, out, sentAt));
      channel.current?.postMessage({ ack: { sent, at: sentAt, out } } satisfies TabAck);
      failures.current = 0;
      setSyncError(null);
      if (out.conflict) void qc.invalidateQueries({ queryKey: ['checklistDraft'] });
    } catch (e) {
      const reason = syncReason(e);
      setSyncError(reason); // pending stays; retried on the next edit, focus or reconnect
      // Couldn't reach the server (or it failed, or timed out): try again, backing off.
      if (!reason) retryLater(again, retryDelay((failures.current += 1)));
    } finally {
      limit.clear();
    }
  }, [qc, update, retryLater]);

  /** Send the unsent edits; one PATCH at a time (edits made meanwhile go in the next).
   *  Across tabs too: a Web Lock lets one tab send while the others wait for its
   *  answer, so the same edits aren't sent once per tab. `keepalive` lets the request
   *  outlive the page; `closing` (the page is going away) sends without the lock, which
   *  may not be granted before the page is gone. */
  const send = useCallback(async (keepalive = false, closing = false): Promise<void> => {
    if (inFlight.current || !hasPending(cacheRef.current)) return;
    if (retryTimer.current) clearTimeout(retryTimer.current);
    const again = () => void send();
    inFlight.current = true;
    try {
      const locks = typeof navigator !== 'undefined' ? navigator.locks : undefined;
      if (closing || !locks) {
        await patch(keepalive, again);
        return;
      }
      await locks.request(`${key}:send`, { ifAvailable: true }, async (lock) => {
        // Another tab is sending: its answer drops the edits it carried; anything it
        // didn't carry is sent here later (the cache change re-arms the debounce, and
        // the retry covers a tab that closed mid-send).
        if (!lock) return retryLater(again);
        // An answer that arrived while waiting may have taken everything.
        if (hasPending(cacheRef.current)) await patch(keepalive, again);
      });
    } catch {
      retryLater(again); // the lock itself failed: try again later
    } finally {
      inFlight.current = false;
    }
  }, [key, patch, retryLater]);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      if (retryTimer.current) clearTimeout(retryTimer.current);
    };
  }, []);

  // Debounce: every edit restarts the timer; a settled PATCH changes the cache, which re-arms it for edits made in flight.
  const pending = cache.pending;
  useEffect(() => {
    if (!Object.keys(pending).length) return;
    timer.current = setTimeout(() => void send(), SYNC_DELAY_MS);
    return () => {
      if (timer.current) clearTimeout(timer.current);
    };
  }, [pending, send]);

  useEffect(() => {
    const retry = () => void send();
    // Leaving the page (closing the tab, switching away on a phone): send what the
    // debounce still holds now, so it reaches the account instead of waiting for the
    // next visit from this browser. A request already in flight carries on; edits
    // made during it stay cached here.
    // Closing goes without the lock (it may not be granted in time); a hidden tab may
    // come back, so it takes the lock like any send.
    const flush = (closing: boolean) => {
      if (timer.current) clearTimeout(timer.current);
      void send(true, closing);
    };
    const leave = () => flush(true);
    const hidden = () => {
      if (document.visibilityState === 'hidden') flush(false);
    };
    window.addEventListener('online', retry);
    window.addEventListener('focus', retry);
    window.addEventListener('pagehide', leave);
    document.addEventListener('visibilitychange', hidden);
    return () => {
      window.removeEventListener('online', retry);
      window.removeEventListener('focus', retry);
      window.removeEventListener('pagehide', leave);
      document.removeEventListener('visibilitychange', hidden);
    };
  }, [send]);

  // Other tabs of this browser share the cache: each edit is told to them (and theirs
  // to this one), so no tab's cached copy overwrites another's unsent edits. A tab that
  // opens says hello and the others answer with their unsent edits, so edits made while
  // it was loading (after it read the cache) still reach it. A tab whose PATCH landed
  // tells the others (an ack), and they drop the edits it carried.
  useEffect(() => {
    if (typeof BroadcastChannel === 'undefined') return;
    const ch = new BroadcastChannel(key);
    ch.onmessage = (ev: MessageEvent) => {
      if (isHello(ev.data)) {
        const c = cacheRef.current;
        if (hasPending(c)) ch.postMessage({ ops: c.pending, at: { ...c.at } } satisfies TabMessage);
        return;
      }
      const ack = readAck(ev.data);
      if (ack) {
        update((c) => afterPatch(c, ack.sent, ack.out, ack.at));
        failures.current = 0;
        setSyncError(null);
        return;
      }
      const { ops, at } = readMessage(ev.data);
      if (Object.keys(ops).length) update((c) => receiveOps(c, ops, at));
    };
    ch.postMessage(TAB_HELLO);
    channel.current = ch;
    return () => {
      ch.close();
      channel.current = null;
    };
  }, [key, update]);

  /** A change to the sheet, recorded as per-cell edits to send (and told to the other tabs). */
  const edit = useCallback((f: (d: Draft) => Draft) => {
    const prev = view(cacheRef.current);
    const ops = diffOps(prev, f(prev));
    if (!Object.keys(ops).length) return;
    const when = editTime(cacheRef.current, Date.now() + offset.current);
    update((c) => addEdits(c, ops, when));
    const at: Record<string, number> = {};
    for (const k of Object.keys(ops)) at[k] = when;
    channel.current?.postMessage({ ops, at } satisfies TabMessage);
  }, [update]);

  const set = useCallback((card: CollectionCardOut, finish: Finish, qty: number | null, family: string) => {
    setSaved(null);
    edit((d) => setCell(d, card, finish, qty, family));
  }, [edit]);

  /** Stage `n` more copies (negative takes some back off the pending amount, never below 0). */
  const add = useCallback((card: CollectionCardOut, finish: Finish, n: number, family: string) => {
    setSaved(null);
    edit((d) => addPending(d, card, finish, n, family));
  }, [edit]);

  /** Stage exactly `n` copies to add (0 drops the cell from the draft). */
  const setToAdd = useCallback((card: CollectionCardOut, finish: Finish, n: number, family: string) => {
    setSaved(null);
    edit((d) => setPending(d, card, finish, n, family));
  }, [edit]);

  /** A typed cell in the active edit mode (add stages copies to add, modify sets the count). */
  const type = useCallback((card: CollectionCardOut, finish: Finish, n: number | null, mode: EditMode, family: string) => {
    setSaved(null);
    edit((d) => typeCell(d, card, finish, n, mode, family));
  }, [edit]);

  /** Rebase the cells a preview/save found stale on the collection's current counts (flags them). */
  const rebase = useCallback((rows: readonly StaleRow[]) => {
    edit((d) => rebaseStale(d, rows));
  }, [edit]);

  /** Throw away the listed cells (keys from `cellKey`), back to what you own. */
  const revert = useCallback((keys: readonly string[]) => {
    edit((d) => {
      const next = { ...d };
      for (const k of keys) delete next[k];
      return next;
    });
  }, [edit]);

  /** Keep your count in a flagged cell (all flagged cells when no card is given). */
  const confirm = useCallback((card?: CollectionCardOut, finish?: Finish) => {
    edit((d) => confirmMoved(d, card && finish ? cellKey(card.scryfall_id, finish) : undefined));
  }, [edit]);

  const refresh = () => Promise.all(['collection', 'holdings', 'undo', 'decks'].map((k) => qc.invalidateQueries({ queryKey: [k] })));

  const save = async (): Promise<boolean> => {
    const sent = draft;
    setSaving(true);
    setError(null);
    try {
      // Re-read the server's draft first: a cell another device or tab already saved
      // (or changed) must not be saved again from this sheet — above all an "add N".
      try {
        const latest = await qc.fetchQuery({ ...draftQuery(), staleTime: 0 });
        offset.current = clockOffset(latest.server_time, Date.now());
        const next = afterFetch(cacheRef.current, latest, true);
        if (Object.keys(diffOps(sent, view(next))).length) {
          update(() => next);
          setError('your draft changed on another device or tab. Check the counts, then save again.');
          return false;
        }
      } catch {
        // can't read the draft: the save below reports what's wrong
      }
      const r = await collectionChecklist({ body: { family: familyLabel(summary.families), changes: toChanges(sent) } });
      if (r.error !== undefined || !r.data) {
        const detail = (r.error as { detail?: unknown } | undefined)?.detail;
        if (isStale(detail)) {
          // The collection moved: show its counts and flag the cells to recheck.
          await qc.invalidateQueries({ queryKey: ['collection'] });
          // ChecklistNotes explains the flagged cells (summary.moved).
          edit((d) => rebaseStale(d, detail.stale));
        } else if (detail && typeof detail === 'object' && typeof (detail as { message?: unknown }).message === 'string') {
          // Structured refusals (below pledged: {message, below}) carry their words in `message`.
          setError((detail as { message: string }).message);
        } else {
          setError(apiErrorFrom(r.error, r.response).message);
        }
        return false;
      }
      // Fresh counts first, so saved cells never flash their old value and an
      // edit made meanwhile starts from the right count.
      await refresh();
      edit((d) => dropSaved(d, sent));
      void qc.invalidateQueries({ queryKey: ['checklistDraft'] });
      setSaved(r.data);
      return true;
    } catch (e) {
      setError((e as Error).message);
      return false;
    } finally {
      setSaving(false);
    }
  };

  /** Throw the draft away: every cell you see is dropped through the same PATCH as any
   *  edit — one write at a time, retried until it lands, so a failed or racing request
   *  can never bring discarded counts back. */
  const discard = () => {
    edit(() => ({}));
    setError(null);
  };

  const blocker = useBlocker({
    shouldBlockFn: ({ next }) => dirty && !saving && next.pathname !== '/collection',
    enableBeforeUnload: () => dirty,
    withResolver: true,
  });

  return { draft, summary, dirty, set, type, rebase, revert, add, setToAdd, confirm, save, saving, error, saved, discard, blocker, syncError };
}

export type Checklist = ReturnType<typeof useChecklist>;
