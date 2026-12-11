import { describe, expect, it } from 'vitest';
import type { ChecklistDraftOut } from './api';
import type { Draft, DraftEntry } from './checklist';
import { addOps, afterFetch, afterPatch, applyOps, addEdits, checklistCacheKey, clockOffset, diffOps, editTime, emptyCache, hasPending, isHello, readAck, readCache, readMessage, readOps, receiveOps, retryDelay, TAB_HELLO, toPatch, view, writeCache, type DraftCache } from './checklistSync';

const e = (id: string, qty: number, over: Partial<DraftEntry> = {}): DraftEntry => ({
  id, finish: 'nonfoil', qty, was: 0, min: 0, unit: 1, name: id.toUpperCase(), family: 'Test', ...over,
});
const k = (id: string) => `${id}|nonfoil`;
const out = (rev: number, cells: Draft): ChecklistDraftOut => ({ rev, updated_at: null, cells: { ...cells }, conflict: false, server_time: 0 });

describe('checklist draft sync', () => {
  it('diffs drafts into per-cell edits and applies them back', () => {
    const prev: Draft = { [k('a')]: e('a', 1), [k('b')]: e('b', 2) };
    const next: Draft = { [k('a')]: e('a', 3), [k('c')]: e('c', 1), [k('b')]: e('b', 2) };
    const ops = diffOps(prev, next);
    expect(ops).toEqual({ [k('a')]: e('a', 3), [k('c')]: e('c', 1) });
    expect(diffOps(next, prev)).toEqual({ [k('a')]: e('a', 1), [k('c')]: null });
    expect(applyOps(prev, ops)).toEqual(next);
    // A flag flip is an edit; absent and false are the same.
    expect(diffOps({ [k('a')]: e('a', 1) }, { [k('a')]: e('a', 1, { moved: false }) })).toEqual({});
    expect(Object.keys(diffOps({ [k('a')]: e('a', 1) }, { [k('a')]: e('a', 1, { moved: true }) }))).toEqual([k('a')]);
  });

  it('shows the server draft with unsent edits on top and builds the PATCH', () => {
    const c: DraftCache = { v: 2, rev: 4, server: { [k('a')]: e('a', 1), [k('b')]: e('b', 1) }, pending: { [k('a')]: e('a', 5), [k('b')]: null } };
    expect(view(c)).toEqual({ [k('a')]: e('a', 5) });
    expect(toPatch(c)).toEqual({ base_rev: 4, set: { [k('a')]: e('a', 5) }, drop: [k('b')], at: {} });
    expect(addOps(c.pending, { [k('b')]: e('b', 9) })).toEqual({ [k('a')]: e('a', 5), [k('b')]: e('b', 9) });
  });

  it('never re-sends acknowledged edits, even when a newer read already arrived', () => {
    const sent = { [k('a')]: e('a', 5) };
    const c: DraftCache = { v: 2, rev: 7, server: { [k('a')]: e('a', 5), [k('z')]: e('z', 1) }, pending: { ...sent, [k('c')]: e('c', 1) } };
    const next = afterPatch(c, sent, out(6, { [k('a')]: e('a', 5) }));
    expect(next.rev).toBe(7);
    expect(next.server).toEqual(c.server); // the newer read stays
    expect(next.pending).toEqual({ [k('c')]: e('c', 1) });
  });

  it('follows a server whose rev went back when the read is trusted', () => {
    const c: DraftCache = { v: 2, rev: 9, server: { [k('a')]: e('a', 1) }, pending: { [k('b')]: e('b', 2) } };
    expect(afterFetch(c, out(2, {}))).toBe(c);
    const next = afterFetch(c, out(2, {}), true);
    expect(next.rev).toBe(2);
    expect(view(next)).toEqual({ [k('b')]: e('b', 2) });
  });

  it('keys the cache per signed-in account', () => {
    expect(checklistCacheKey(null)).toBe('mm.collection.checklist');
    expect(checklistCacheKey('abc')).toBe('mm.collection.checklist:abc');
  });

  it('keeps only the edits made while a PATCH was in flight', () => {
    const sent = { [k('a')]: e('a', 5), [k('b')]: null };
    const c: DraftCache = { v: 2, rev: 4, server: {}, pending: { ...sent, [k('a')]: e('a', 6), [k('c')]: e('c', 1) } };
    const next = afterPatch(c, sent, out(5, { [k('a')]: e('a', 5), [k('d')]: e('d', 2) }));
    expect(next.rev).toBe(5);
    expect(next.pending).toEqual({ [k('a')]: e('a', 6), [k('c')]: e('c', 1) });
    // Another device's cell (d) arrives with the reply.
    expect(view(next)).toEqual({ [k('a')]: e('a', 6), [k('c')]: e('c', 1), [k('d')]: e('d', 2) });
  });

  it('takes a newer server read, keeps unsent edits, and ignores an older one', () => {
    const c: DraftCache = { v: 2, rev: 3, server: {}, pending: { [k('a')]: e('a', 2) } };
    expect(afterFetch(c, out(2, { [k('z')]: e('z', 1) }))).toBe(c);
    const n = afterFetch(c, out(7, { [k('z')]: e('z', 1) }));
    expect(n.rev).toBe(7);
    expect(view(n)).toEqual({ [k('a')]: e('a', 2), [k('z')]: e('z', 1) });
  });

  it('reads the cache, uploading a draft saved before drafts were synced', () => {
    expect(readCache(null)).toEqual(emptyCache());
    expect(readCache('nope')).toEqual(emptyCache());
    const legacy = readCache(JSON.stringify({ [k('a')]: e('a', 2), junk: { id: 1 } }));
    expect(legacy.rev).toBe(0);
    expect(legacy.server).toEqual({});
    expect(legacy.pending).toEqual({ [k('a')]: e('a', 2) });
    const c: DraftCache = { v: 2, rev: 3, server: { [k('a')]: e('a', 1) }, pending: { [k('b')]: e('b', 1), [k('a')]: null }, at: { [k('b')]: 50 } };
    expect(readCache(writeCache(c))).toEqual(c);
    expect(writeCache(emptyCache())).toBeNull();
    expect(hasPending(c)).toBe(true);
  });
  it('takes another tab\'s edits as its own, and an echo adds nothing', () => {
    const c: DraftCache = { v: 2, rev: 3, server: { [k('a')]: e('a', 1) }, pending: { [k('b')]: e('b', 2) } };
    const got = receiveOps(c, { [k('a')]: e('a', 4), [k('c')]: null, [k('b')]: e('b', 2) });
    // a changed → an edit to send; c isn't shown here, so its drop is nothing; b already shown that way.
    expect(got.pending).toEqual({ [k('b')]: e('b', 2), [k('a')]: e('a', 4) });
    expect(view(got)).toEqual({ [k('a')]: e('a', 4), [k('b')]: e('b', 2) });
    // The same edits coming back (this tab's own echo) change nothing — the same object.
    expect(receiveOps(got, { [k('a')]: e('a', 4) })).toBe(got);
    // A drop of a cell this tab shows is taken.
    expect(view(receiveOps(got, { [k('a')]: null }))).toEqual({ [k('b')]: e('b', 2) });
  });

  it('reads tab-channel edits with the cell rule, keeping drops', () => {
    expect(readOps({ [k('a')]: e('a', 2), [k('b')]: null, [k('x')]: { id: 'y', finish: 'nonfoil', qty: 1, was: 0 }, [k('q')]: e('q', -1) }))
      .toEqual({ [k('a')]: e('a', 2), [k('b')]: null });
    expect(readOps(null)).toEqual({});
    expect(readOps('nope')).toEqual({});
  });
  it('times each edit, sends the times, and forgets them once acknowledged', () => {
    let c = addEdits(emptyCache(), { [k('a')]: e('a', 2), [k('b')]: null }, 100);
    c = addEdits(c, { [k('a')]: e('a', 3) }, 200);
    expect(c.at).toEqual({ [k('a')]: 200, [k('b')]: 100 });
    expect(toPatch(c).at).toEqual({ [k('a')]: 200, [k('b')]: 100 });
    const sent = c.pending;
    c = addEdits(c, { [k('c')]: e('c', 1) }, 300); // made while the PATCH is in flight
    const acked = afterPatch(c, sent, out(1, { [k('a')]: e('a', 3) }));
    expect(acked.pending).toEqual({ [k('c')]: e('c', 1) });
    expect(acked.at).toEqual({ [k('c')]: 300 });
  });

  it('keeps its own newer unsent edit over an older one from another tab', () => {
    const c = addEdits(emptyCache(), { [k('a')]: e('a', 5) }, 200);
    expect(receiveOps(c, { [k('a')]: e('a', 4) }, { [k('a')]: 100 })).toBe(c);
    const newer = receiveOps(c, { [k('a')]: e('a', 6) }, { [k('a')]: 300 });
    expect(view(newer)[k('a')].qty).toBe(6);
    expect(newer.at).toEqual({ [k('a')]: 300 });
  });

  it('reads tab messages, and bare edits from a tab on older code', () => {
    expect(readMessage({ ops: { [k('a')]: e('a', 1) }, at: { [k('a')]: 9, [k('b')]: -1 } })).toEqual({ ops: { [k('a')]: e('a', 1) }, at: { [k('a')]: 9 } });
    expect(readMessage({ [k('a')]: null })).toEqual({ ops: { [k('a')]: null }, at: {} });
    expect(readMessage(7)).toEqual({ ops: {}, at: {} });
    expect(isHello(TAB_HELLO)).toBe(true);
    expect(isHello({ ops: {} })).toBe(false);
    expect(readMessage(TAB_HELLO).ops).toEqual({});
  });
  it('measures the clock offset and reads acks from other tabs', () => {
    expect(clockOffset(10_500, 10_000)).toBe(500);
    expect(clockOffset(Number.NaN, 10_000)).toBe(0);
    const o = out(4, { [k('a')]: e('a', 2) });
    expect(readAck({ ack: { sent: { [k('a')]: e('a', 2), bad: 1 }, at: { [k('a')]: 5 }, out: o } })).toEqual({ sent: { [k('a')]: e('a', 2) }, at: { [k('a')]: 5 }, out: o });
    expect(readAck({ ack: { sent: {}, out: { rev: 'x', cells: {} } } })).toBeNull();
    expect(readAck({ ops: {} })).toBeNull();
    // Another tab's ack drops the same edits here, and only those.
    const c = addEdits(addEdits(emptyCache(), { [k('a')]: e('a', 2) }, 1), { [k('b')]: e('b', 1) }, 2);
    const acked = afterPatch(c, { [k('a')]: e('a', 2) }, o);
    expect(acked.pending).toEqual({ [k('b')]: e('b', 1) });
  });
  it('never times an edit before one this browser made or heard of', () => {
    let c = addEdits(emptyCache(), { [k('a')]: e('a', 2) }, editTime(emptyCache(), 1_500));
    expect(editTime(c, 1_350)).toBe(1_501); // the offset shrank: still after the first
    expect(editTime(c, 2_000)).toBe(2_000);
    c = receiveOps(c, {}, { [k('b')]: 3_000 });
    expect(editTime(c, 2_000)).toBe(3_001);
    expect(readCache(writeCache({ ...emptyCache(), last: 9 })).last).toBe(9); // kept with nothing else cached
  });

  it('keeps a newer re-edit with the same value when an older edit is acknowledged', () => {
    const c = addEdits(emptyCache(), { [k('a')]: e('a', 5) }, 300);
    const acked = afterPatch(c, { [k('a')]: e('a', 5) }, out(2, {}), { [k('a')]: 100 });
    expect(acked.pending).toEqual({ [k('a')]: e('a', 5) });
    expect(afterPatch(c, { [k('a')]: e('a', 5) }, out(2, {}), { [k('a')]: 300 }).pending).toEqual({});
  });
  it('backs off retries: 10 s, doubling, at most 5 minutes', () => {
    expect([1, 2, 3, 4, 5, 6, 20].map(retryDelay)).toEqual([10_000, 20_000, 40_000, 80_000, 160_000, 300_000, 300_000]);
  });
});
