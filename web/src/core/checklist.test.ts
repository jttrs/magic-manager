import { describe, expect, it } from 'vitest';
import totals from '../../../tests/fixtures/checklist/totals.json' with { type: 'json' };
import draftCells from '../../../tests/fixtures/checklist/draft_cells.json' with { type: 'json' };
import type { ChecklistPreviewOut, CollectionCardOut } from './api';
import { addPending, cellText, movedLines, reviewGroups, reviewProblems, reviewRevertNote, reviewTotals, typeCell, draftedIds, onlyDrafted, pendingBarLine, pendingOf, setPending, confirmMoved, dropSaved, rebaseStale, summaryLine, cellValue, countFinishes, familyLabel, nextCell, parseCount, readDraft, setCell, summarize, toChanges, type Draft } from './checklist';

const card = (over: Partial<CollectionCardOut> = {}): CollectionCardOut => ({
  scryfall_id: 'a', oracle_id: null, name: 'Alpha', family: 'tst', set_code: 'tst', collector_number: '1', rarity: 'rare',
  type_line: null, cmc: null, color_identity: [], released_at: null, finishes: ['nonfoil', 'foil'],
  owned: { nonfoil: 3 }, pledged: {}, price_usd: 2, price_usd_foil: 5, image_uri: null, scryfall_url: null,
  treatment: '', standard_frame: true, is_bulk: false, is_chase: false, functions: [], card_owned: 3,
  ...over,
});

describe('checklist draft', () => {
  it('counts etched as foil and keeps owned finishes', () => {
    expect(countFinishes(card({ finishes: ['etched'], owned: {} }))).toEqual(['foil']);
    expect(countFinishes(card({ finishes: ['foil'], owned: { nonfoil: 1 } }))).toEqual(['nonfoil', 'foil']);
  });

  it('parses typed counts', () => {
    expect(parseCount(' 12 ')).toBe(12);
    expect(parseCount('')).toBeNull();
    expect(parseCount('-1')).toBe('invalid');
    expect(parseCount('1.5')).toBe('invalid');
    expect(parseCount('12345')).toBe('invalid');
  });

  it('sets, reverts and summarizes cells', () => {
    const c = card();
    let d: Draft = {};
    d = setCell(d, c, 'nonfoil', 5, 'Test');
    d = setCell(d, c, 'foil', 1, 'Test');
    expect(cellValue(d, c, 'nonfoil')).toBe(5);
    expect(summarize(d)).toMatchObject({ cells: 2, added: 3, removed: 0, value: 9, families: ['Test'] });
    d = setCell(d, c, 'nonfoil', 3, 'Test'); // back to owned → dropped
    expect(Object.keys(d)).toEqual(['a|foil']);
    d = setCell(d, c, 'foil', null, 'Test');
    expect(d).toEqual({});
  });

  it('keeps the starting count across edits and builds the save body', () => {
    const c = card();
    let d = setCell({}, c, 'nonfoil', 1, 'Test');
    d = setCell(d, card({ owned: { nonfoil: 9 } }), 'nonfoil', 2, 'Test'); // refetched data doesn't move `was`
    expect(toChanges(d)).toEqual([{ scryfall_id: 'a', finish: 'nonfoil', qty: 2, expected: 3 }]);
    expect(summarize(d)).toMatchObject({ removed: 1, value: -2 });
  });

  it('flags counts below pledged copies and unpriced copies', () => {
    const d = setCell({}, card({ pledged: { nonfoil: 2 }, price_usd: null }), 'nonfoil', 1, 'Test');
    const s = summarize(d);
    expect(s.belowPledged).toHaveLength(1);
    expect(s.unpriced).toBe(2);
    expect(s.value).toBe(0);
  });

  it('restores a stored draft and drops malformed entries', () => {
    const good = setCell({}, card(), 'foil', 2, 'Test');
    expect(readDraft(JSON.stringify(good))).toEqual(good);
    const flagged = rebaseStale(good, [{ scryfall_id: 'a', finish: 'foil', expected: 0, current: 1 }]);
    expect(readDraft(JSON.stringify(flagged))).toEqual(flagged);
    expect(readDraft(JSON.stringify({ x: { id: 'a', finish: 'etched', qty: 1, was: 0 } }))).toEqual({});
    expect(readDraft('{nope')).toEqual({});
    expect(readDraft(null)).toEqual({});
  });

  it('walks down a finish column, skipping printings without it', () => {
    const rows = [{ finishes: ['nonfoil', 'foil'] as const }, { finishes: ['foil'] as const }, { finishes: ['nonfoil'] as const }];
    expect(nextCell(rows, 0, 'nonfoil', 'down')).toEqual({ row: 2, finish: 'nonfoil' });
    expect(nextCell(rows, 2, 'nonfoil', 'up')).toEqual({ row: 0, finish: 'nonfoil' });
    expect(nextCell(rows, 2, 'nonfoil', 'down')).toBeNull();
    expect(nextCell(rows, 0, 'nonfoil', 'right')).toEqual({ row: 0, finish: 'foil' });
    expect(nextCell(rows, 1, 'foil', 'left')).toBeNull();
  });

  it('rebases stale cells on the current count and flags them', () => {
    let d = setCell({}, card(), 'nonfoil', 5, 'T');                       // was 3
    d = setCell(d, card({ scryfall_id: 'b', owned: { foil: 1 } }), 'foil', 4, 'T');
    d = rebaseStale(d, [
      { scryfall_id: 'a', finish: 'nonfoil', expected: 3, current: 4 },    // moved under the cell
      { scryfall_id: 'b', finish: 'foil', expected: 1, current: 4 },       // now already matches
    ]);
    expect(Object.keys(d)).toEqual(['a|nonfoil']);
    expect(d['a|nonfoil']).toMatchObject({ qty: 5, was: 4, moved: true });
    expect(summarize(d)).toMatchObject({ moved: 1, added: 1 });
    expect(toChanges(d)).toEqual([{ scryfall_id: 'a', finish: 'nonfoil', qty: 5, expected: 4 }]);
    d = confirmMoved(d, 'a|nonfoil');
    expect(summarize(d).moved).toBe(0);
    expect(confirmMoved(d)).toBe(d); // nothing flagged → same object
    // Retyping a flagged cell also clears the flag and keeps the new baseline.
    const again = setCell(rebaseStale(setCell({}, card(), 'nonfoil', 5, 'T'), [{ scryfall_id: 'a', finish: 'nonfoil', expected: 3, current: 4 }]), card(), 'nonfoil', 6, 'T');
    expect(again['a|nonfoil']).toMatchObject({ qty: 6, was: 4 });
    expect(again['a|nonfoil'].moved).toBeUndefined();
  });

  it('after a save keeps only cells changed while it was in flight, rebased on the saved count', () => {
    const sent = setCell(setCell({}, card(), 'nonfoil', 5, 'T'), card(), 'foil', 2, 'T');
    let live = setCell(sent, card(), 'foil', 3, 'T');                       // typed during the save
    live = setCell(live, card({ scryfall_id: 'b' }), 'nonfoil', 1, 'T');   // a new cell during the save
    const after = dropSaved(live, sent);
    expect(Object.keys(after).sort()).toEqual(['a|foil', 'b|nonfoil']);
    expect(after['a|foil']).toMatchObject({ qty: 3, was: 2 });
    expect(dropSaved(sent, sent)).toEqual({});
  });

  it('writes the running diff line', () => {
    const d = setCell(setCell({}, card(), 'nonfoil', 5, 'T'), card({ scryfall_id: 'b', owned: { foil: 1 } }), 'foil', 0, 'T');
    expect(summaryLine(summarize(d), null)).toBe('Modifying · 2 changes · +2 −1 copies · −$1.00 at market');
    expect(summaryLine(summarize({}), { ingest_id: 1, added: 0, updated: 1, zeroed: 0, copies_added: 2, copies_removed: 0, rows: [{ scryfall_id: 'a', finish: 'nonfoil', old_qty: 3, new_qty: 5 }] })).toBe('Saved 1 count · +2 copies');
  });

  it('labels families for the ingest event', () => {
    expect(familyLabel(['A'])).toBe('A');
    expect(familyLabel(['A', 'B'])).toBe('A, B');
    expect(familyLabel(['A', 'B', 'C'])).toBe('A +2');
  });
});

describe('pending adds', () => {
  it('adds on top of owned, floors at 0 and drops an empty entry', () => {
    const c = card();
    let d: Draft = {};
    expect(pendingOf(d, 'a', 'nonfoil')).toBe(0);
    d = addPending(d, c, 'nonfoil', 1, 'Test');
    d = addPending(d, c, 'nonfoil', 1, 'Test');
    expect(cellValue(d, c, 'nonfoil')).toBe(5);
    expect(pendingOf(d, 'a', 'nonfoil')).toBe(2);
    d = addPending(d, c, 'nonfoil', -1, 'Test');
    expect(pendingOf(d, 'a', 'nonfoil')).toBe(1);
    d = addPending(d, c, 'nonfoil', -5, 'Test');
    expect(d).toEqual({});
  });

  it('sets an absolute amount and keeps the starting count', () => {
    const c = card();
    let d = setPending({}, c, 'foil', 4, 'Test');
    expect(cellValue(d, c, 'foil')).toBe(4);
    d = setPending(d, c, 'foil', 2, 'Test');
    expect(cellValue(d, c, 'foil')).toBe(2);
    expect(pendingOf(d, 'a', 'foil')).toBe(2);
    expect(setPending(d, c, 'foil', 0, 'Test')).toEqual({});
  });

  it('a stale save keeps staged adds as additions on top of the new count', () => {
    const c = card();
    const d = addPending({}, c, 'nonfoil', 2, 'Test');                 // own 3, add 2
    // A copy arrived some other way: still adding 2, on top of 4, nothing to recheck.
    const one = rebaseStale(d, [{ scryfall_id: 'a', finish: 'nonfoil', expected: 3, current: 4 }]);
    expect(cellValue(one, c, 'nonfoil')).toBe(6);
    expect(pendingOf(one, 'a', 'nonfoil')).toBe(2);
    expect(summarize(one).moved).toBe(0);
    // Two arrived: still +2 (never turned into a removal).
    const two = rebaseStale(d, [{ scryfall_id: 'a', finish: 'nonfoil', expected: 3, current: 5 }]);
    expect(pendingOf(two, 'a', 'nonfoil')).toBe(2);
    expect(summarize(two).removed).toBe(0);
    // It survives a reload.
    expect(readDraft(JSON.stringify(two))).toEqual(two);
  });

  it('a typed count stays a count when the add buttons are pressed on it', () => {
    const c = card();                                                   // own 3
    const lowered = setCell({}, c, 'nonfoil', 1, 'Test');               // typed 3 → 1
    expect(pendingOf(lowered, 'a', 'nonfoil')).toBe(-2);
    const up = addPending(lowered, c, 'nonfoil', 1, 'Test');
    expect(cellValue(up, c, 'nonfoil')).toBe(2);                        // 1 → 2, not 3 + 1
    expect(cellValue(addPending(lowered, c, 'nonfoil', -1, 'Test'), c, 'nonfoil')).toBe(0);
    expect(addPending(up, c, 'nonfoil', 1, 'Test')).toEqual({});        // back to what you own
    const raised = setCell({}, c, 'nonfoil', 5, 'Test');                // typed 3 → 5
    const more = addPending(raised, c, 'nonfoil', 1, 'Test');
    expect(cellValue(more, c, 'nonfoil')).toBe(6);
    expect(toChanges(more)).toEqual([{ scryfall_id: 'a', finish: 'nonfoil', qty: 6, expected: 3 }]);
    // A stale save still asks you to recheck a typed count.
    expect(summarize(rebaseStale(lowered, [{ scryfall_id: 'a', finish: 'nonfoil', expected: 3, current: 4 }])).moved).toBe(1);
  });

  it('flags an adds-only draft', () => {
    const c = card();
    expect(summarize({}).addsOnly).toBe(false);
    const up = addPending({}, c, 'nonfoil', 2, 'Test');
    expect(summarize(up).addsOnly).toBe(true);
    expect(summarize(setCell(up, c, 'foil', 0, 'Test')).addsOnly).toBe(true);
    expect(summarize(setCell(up, card({ scryfall_id: 'b', owned: { nonfoil: 2 } }), 'nonfoil', 1, 'Test')).addsOnly).toBe(false);
  });
});

describe('pending bar', () => {
  const c = card();
  const adds = addPending(addPending({}, c, 'nonfoil', 2, 'T'), card({ scryfall_id: 'b', price_usd: null }), 'nonfoil', 1, 'T');
  it('says what the draft adds, and what a save added', () => {
    expect(pendingBarLine(summarize(adds), null)).toBe('To add · 2 printings · 3 copies · +$4.00 at market (1 unpriced)');
    const saved = { ingest_id: 1, added: 0, updated: 2, zeroed: 0, copies_added: 23, copies_removed: 0, rows: [{ scryfall_id: 'a', finish: 'nonfoil', old_qty: 3, new_qty: 5 }] };
    expect(pendingBarLine(summarize({}), saved)).toBe('Added 23 copies');
  });
  it('keeps the mixed wording when a count goes down', () => {
    const mixed = setCell(adds, card({ scryfall_id: 'c' }), 'nonfoil', 1, 'T');
    expect(pendingBarLine(summarize(mixed), null)).toBe(summaryLine(summarize(mixed), null));
  });
  it('review keeps only drafted cards and the heads that still have any', () => {
    const sec = (key: string, level: 1 | 2, ...items: string[]) => ({ key, level, items: items.map((k) => ({ key: k })) });
    const out = onlyDrafted([sec('f1', 1), sec('f1:a', 2, 'a', 'x'), sec('f2', 1), sec('f2:b', 2, 'y')], draftedIds(adds));
    expect(out.map((s) => [s.key, s.items.map((i) => i.key)])).toEqual([['f1', []], ['f1:a', ['a']]]);
  });
});

describe('edit modes', () => {
  const c = card();

  it('shows the count in modify and the copies to add in add', () => {
    let d: Draft = {};
    expect(cellText(d, c, 'nonfoil', 'modify')).toBe('3');
    expect(cellText(d, c, 'nonfoil', 'add')).toBe('');
    d = typeCell(d, c, 'nonfoil', 2, 'add', 'T');
    expect(cellValue(d, c, 'nonfoil')).toBe(5);
    expect(cellText(d, c, 'nonfoil', 'add')).toBe('2');
    expect(cellText(d, c, 'nonfoil', 'modify')).toBe('5');
    d = typeCell(d, c, 'nonfoil', 0, 'add', 'T');
    expect(d).toEqual({});
    d = typeCell(d, c, 'nonfoil', null, 'add', 'T');
    expect(d).toEqual({});
  });

  it('a modify cell is a set count and blank in add mode; typing in modify clears the add flag', () => {
    let d = typeCell({}, c, 'nonfoil', 1, 'modify', 'T');
    expect(cellText(d, c, 'nonfoil', 'add')).toBe('');
    expect(cellValue(d, c, 'nonfoil')).toBe(1);
    d = typeCell({}, c, 'nonfoil', 2, 'add', 'T');
    d = typeCell(d, c, 'nonfoil', 7, 'modify', 'T');
    expect(d['a|nonfoil'].adds).toBeUndefined();
    expect(cellText(d, c, 'nonfoil', 'add')).toBe('');
  });

  it('saves add cells as additions and the rest as counts with their baseline', () => {
    let d = typeCell({}, c, 'nonfoil', 2, 'add', 'T');
    d = typeCell(d, c, 'foil', 1, 'modify', 'T'); // owned 0 → 1
    expect(toChanges(d)).toEqual([
      { scryfall_id: 'a', finish: 'nonfoil', add: 2 },
      { scryfall_id: 'a', finish: 'foil', qty: 1, expected: 0 },
    ]);
  });

  it('says what each mode wants in its hint', () => {
    expect(summaryLine(summarize({}), null, 'add')).toMatch(/^Adding · type the copies you acquired/);
    expect(summaryLine(summarize({}), null, 'modify')).toMatch(/^Modifying · type the count you own/);
  });
});

describe('review', () => {
  const row = (over: Partial<ChecklistPreviewOut['rows'][number]>): ChecklistPreviewOut['rows'][number] => ({
    scryfall_id: 'a', finish: 'nonfoil', name: 'Alpha', set_code: 'tst', collector_number: '1', kind: 'set',
    old: 3, new: 3, delta: 0, pledged: 0, unit_usd: 2, ...over,
  });
  const preview = (over: Partial<ChecklistPreviewOut> = {}): ChecklistPreviewOut => ({
    rows: [], unknown: [], stale: [], below_pledged: [], copies_added: 0, copies_removed: 0, value_change: 0, unpriced: 0, mode: 'additive', ok: true, ...over,
  });

  it('groups rows into adding, lowering and removing', () => {
    const g = reviewGroups(preview({ rows: [row({ kind: 'add', new: 5, delta: 2 }), row({ scryfall_id: 'b', new: 1, delta: -2 }), row({ scryfall_id: 'c', new: 0, delta: -3 })] }));
    expect(g.adding.map((r) => r.scryfall_id)).toEqual(['a']);
    expect(g.lowering.map((r) => r.scryfall_id)).toEqual(['b']);
    expect(g.removing.map((r) => r.scryfall_id)).toEqual(['c']);
  });

  it('writes the totals, the revert note and the problems in plain words', () => {
    expect(reviewTotals(preview({ copies_added: 12, copies_removed: 3, value_change: 41.2, unpriced: 2 }))).toBe('+12 copies · −3 copies · +$41.20 at market · 2 unpriced');
    expect(reviewRevertNote(preview())).toMatch(/revert it from History/);
    expect(reviewRevertNote(preview({ mode: 'replace' }))).toMatch(/can’t be reverted/);
    const p = preview({
      ok: false,
      unknown: ['z'],
      stale: [{ scryfall_id: 'a', finish: 'nonfoil', name: 'Alpha', set_code: 'tst', collector_number: '1', expected: 1, current: 2 }],
      below_pledged: [{ scryfall_id: 'a', finish: 'foil', name: 'Alpha', qty: 0, pledged: 2, decks: ['Goblins', 'Elves'] }],
    });
    const msgs = reviewProblems(p);
    expect(msgs).toHaveLength(4);
    expect(msgs[2]).toBe('Alpha · TST 1 nonfoil: you started from 1, it’s 2 now.');
    expect(msgs[3]).toBe('Alpha foil: 0 is below the 2 in built decks (Goblins, Elves) — fix it in the sheet.');
    expect(reviewProblems(preview())).toEqual([]);
  });
});

describe('review totals', () => {
  it('matches the golden totals the server is pinned to', () => {
    const byId = new Map(totals.cards.map((c) => [c.scryfall_id, card({ ...c, owned: c.owned as Record<string, number>, pledged: c.pledged as Record<string, number>, finishes: ['nonfoil', 'foil'] })]));
    let d: Draft = {};
    for (const ch of totals.changes) {
      const c = byId.get(ch.scryfall_id)!;
      const f = ch.finish as 'nonfoil' | 'foil';
      d = ch.add != null ? setPending(d, c, f, ch.add, 'Test') : setCell(d, c, f, ch.qty ?? null, 'Test');
    }
    const s = summarize(d);
    const want = totals.expected;
    expect(s.added).toBe(want.copies_added);
    expect(s.removed).toBe(want.copies_removed);
    expect(s.value).toBeCloseTo(want.value_change, 2);
    expect(s.unpriced).toBe(want.unpriced);
    expect(s.belowPledged.map((e) => ({ scryfall_id: e.id, finish: e.finish }))).toEqual(want.below_pledged);
    expect(s.addsOnly).toBe(want.mode === 'additive');
  });
});

describe('stale and moved wording', () => {
  const stale = (n: number) => Array.from({ length: n }, (_, i) => ({
    scryfall_id: `s${i}`, finish: i === 0 ? ('foil' as const) : ('nonfoil' as const), name: `Card ${i}`, set_code: 'blb', collector_number: String(i + 1), expected: 2, current: 3,
  }));
  const plan = (rows: ReturnType<typeof stale>): ChecklistPreviewOut => ({
    rows: [], unknown: [], stale: rows, below_pledged: [], copies_added: 0, copies_removed: 0, value_change: 0, unpriced: 0, mode: 'additive', ok: false,
  });

  it('names each moved card after the summary, ten at most', () => {
    expect(reviewProblems(plan(stale(2)))).toEqual([
      '2 counts changed in your collection since you started editing counts.',
      'Card 0 · BLB 1 foil: you started from 2, it’s 3 now.',
      'Card 1 · BLB 2 nonfoil: you started from 2, it’s 3 now.',
    ]);
    const many = reviewProblems(plan(stale(13)));
    expect(many).toHaveLength(1 + 10 + 1);
    expect(many.at(-1)).toBe('and 3 more');
  });

  it('names the flagged cells of the draft', () => {
    const d = rebaseStale(setCell({}, card({ name: 'Azure Beastbinder' }), 'nonfoil', 4, 'T'), [{ scryfall_id: 'a', finish: 'nonfoil', expected: 3, current: 2 }]);
    expect(movedLines(d)).toEqual(['Azure Beastbinder nonfoil: now 2 in your collection, your count 4.']);
    expect(movedLines({})).toEqual([]);
  });
});

describe('readDraft cell rule', () => {
  // The same file pins checklist_draft.normalize (tests/test_checklist_draft.py).
  it('keeps every valid cell of the shared fixture', () => {
    expect(Object.keys(readDraft(JSON.stringify(draftCells.valid))).sort()).toEqual(Object.keys(draftCells.valid).sort());
  });
  it.each(draftCells.invalid.map((c) => [c.why, c] as const))('drops a cell with %s', (_why, c) => {
    expect(readDraft(JSON.stringify({ [c.key]: c.cell }))).toEqual({});
  });
});
