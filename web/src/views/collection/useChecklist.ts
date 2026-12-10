import { apiErrorFrom } from '../../core/apiError';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useBlocker } from '@tanstack/react-router';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { unwrap } from '../../app/queries';
import { collectionChecklist, collectionChecklistDraft, collectionChecklistDraftPatch, type ChecklistOut, type CollectionCardOut } from '../../core/api';
import { addPending, cellKey, confirmMoved, dropSaved, familyLabel, rebaseStale, setCell, setPending, summarize, toChanges, typeCell, type Draft, type EditMode, type Finish, type StaleRow } from '../../core/checklist';
import { addOps, afterFetch, afterPatch, diffOps, hasPending, readCache, toPatch, view, writeCache, type DraftCache, type Pending } from '../../core/checklistSync';

const KEY = 'mm.collection.checklist';

/** The 409 body for counts that moved since the draft started (sets.StaleCounts). */
type StaleDetail = { message: string; stale: StaleRow[] };
const isStale = (d: unknown): d is StaleDetail =>
  !!d && typeof d === 'object' && Array.isArray((d as StaleDetail).stale) && typeof (d as StaleDetail).message === 'string';

/** Wait after the last edit before sending it to the server. */
const SYNC_DELAY_MS = 800;

/** The checklist draft: kept on the server per user (this browser caches it and the
 *  edits not yet sent) until Save or Discard, one save = one ledger event. Warns
 *  before leaving Collection with unsaved counts. */
export function useChecklist() {
  const qc = useQueryClient();
  const [cache, setCache] = useState<DraftCache>(() => readCache(localStorage.getItem(KEY)));
  const draft = useMemo(() => view(cache), [cache]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<ChecklistOut | null>(null);
  const [syncError, setSyncError] = useState(false);
  const summary = useMemo(() => summarize(draft), [draft]);
  const dirty = summary.cells > 0;

  const cacheRef = useRef(cache);
  useEffect(() => {
    cacheRef.current = cache;
  }, [cache]);
  const inFlight = useRef(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    const s = writeCache(cache);
    if (s) localStorage.setItem(KEY, s);
    else localStorage.removeItem(KEY);
  }, [cache]);

  const serverDraft = useQuery({
    queryKey: ['checklistDraft'],
    queryFn: async ({ signal }) => unwrap(await collectionChecklistDraft({ signal })),
    refetchOnWindowFocus: true,
  });
  useEffect(() => {
    const data = serverDraft.data;
    if (data) setCache((c) => afterFetch(c, data));
  }, [serverDraft.data]);

  /** Send the unsent edits; one PATCH at a time (edits made meanwhile go in the next). */
  const send = useCallback(async () => {
    if (inFlight.current || !hasPending(cacheRef.current)) return;
    const sent: Pending = cacheRef.current.pending;
    inFlight.current = true;
    try {
      const out = unwrap(await collectionChecklistDraftPatch({ body: toPatch(cacheRef.current) }));
      setCache((c) => (out.rev < c.rev ? c : afterPatch(c, sent, out)));
      setSyncError(false);
      if (out.conflict) void qc.invalidateQueries({ queryKey: ['checklistDraft'] });
    } catch {
      setSyncError(true); // pending stays; retried on the next edit, focus or reconnect
    } finally {
      inFlight.current = false;
    }
  }, [qc]);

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
    window.addEventListener('online', retry);
    window.addEventListener('focus', retry);
    return () => {
      window.removeEventListener('online', retry);
      window.removeEventListener('focus', retry);
    };
  }, [send]);

  /** A change to the sheet, recorded as per-cell edits to send. */
  const edit = useCallback((f: (d: Draft) => Draft) => {
    setCache((c) => {
      const prev = view(c);
      return { ...c, pending: addOps(c.pending, diffOps(prev, f(prev))) };
    });
  }, []);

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
