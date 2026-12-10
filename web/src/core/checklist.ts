// Checklist mode (Collection): a draft of owned counts per printing + finish,
// its running diff, and the save payload. The draft is kept per user on the
// server (see checklistSync.ts); the engine (count_edit.apply_counts) does the
// write. Framework-free.
import type { ChecklistOut, ChecklistPreviewOut, CollectionCardOut, CountIn } from './api';
import { fmtInt, fmtUsd } from './format';

export type Finish = 'nonfoil' | 'foil';
const FINISHES: readonly Finish[] = ['nonfoil', 'foil'];

/** One edited cell. Carries what the diff needs so the draft stands alone
 *  (it survives reloads and family switches, and saves in one go). */
export type DraftEntry = {
  id: string;
  finish: Finish;
  /** The new count. */
  qty: number;
  /** Owned when the cell was first edited (the save refuses if it moved). */
  was: number;
  /** Copies pledged to built decks — the floor. */
  min: number;
  /** Market price for one copy of this finish, when known. */
  unit: number | null;
  name: string;
  family: string;
  /** The collection moved under this cell (a save came back stale): `was` was
   *  rebased to the current count and the cell waits for you to recheck it. */
  moved?: boolean;
  /** Staged with the add buttons: the cell means "add qty − was copies", not "own qty",
   *  so a stale save rebases it as an addition instead of a target count. */
  adds?: boolean;
};

export type Draft = Readonly<Record<string, DraftEntry>>;

/** Edit counts mode: `add` = type the copies you acquired, `modify` = type the count you own. */
export type EditMode = 'add' | 'modify';

export const cellKey = (id: string, finish: Finish) => `${id}|${finish}`;

/** Finishes a printing can be counted in (etched counts as foil, like the ledger). */
export function countFinishes(c: Pick<CollectionCardOut, 'finishes' | 'owned'>): Finish[] {
  const has = (f: Finish) =>
    (c.owned[f] ?? 0) > 0 || c.finishes.includes(f) || (f === 'foil' && c.finishes.includes('etched'));
  return FINISHES.filter(has);
}

export const ownedOf = (c: Pick<CollectionCardOut, 'owned'>, f: Finish) => c.owned[f] ?? 0;
export const pledgedOf = (c: Pick<CollectionCardOut, 'pledged'>, f: Finish) => c.pledged[f] ?? 0;
export const unitOf = (c: Pick<CollectionCardOut, 'price_usd' | 'price_usd_foil'>, f: Finish) =>
  f === 'foil' ? (c.price_usd_foil ?? c.price_usd ?? null) : (c.price_usd ?? null);

/** The count shown in a cell: the draft's, else what you own. */
export function cellValue(draft: Draft, c: CollectionCardOut, f: Finish): number {
  return draft[cellKey(c.scryfall_id, f)]?.qty ?? ownedOf(c, f);
}

/** The text in a cell's input for the mode: modify shows the count; add shows the copies to add
 *  (blank for a cell with nothing staged, or one set to a count in Modify mode). */
export function cellText(draft: Draft, c: CollectionCardOut, f: Finish, mode: EditMode): string {
  if (mode === 'modify') return String(cellValue(draft, c, f));
  const e = draft[cellKey(c.scryfall_id, f)];
  return e?.adds ? String(e.qty - e.was) : '';
}

/** Apply a typed cell (null = cleared) for the mode. Modify sets a count; add stages copies to add. */
export function typeCell(draft: Draft, c: CollectionCardOut, f: Finish, n: number | null, mode: EditMode, familyName: string): Draft {
  if (mode === 'modify') return setCell(draft, c, f, n, familyName);
  return n == null || n === 0 ? setCell(draft, c, f, null, familyName) : setPending(draft, c, f, n, familyName);
}

/** Parse a typed cell: whole numbers 0–9999; '' = back to what you own; anything else = invalid. */
export function parseCount(text: string): number | null | 'invalid' {
  const t = text.trim();
  if (t === '') return null;
  if (!/^\d{1,4}$/.test(t)) return 'invalid';
  return Number(t);
}

/** Set one cell (null = revert). An entry equal to its starting count is dropped. */
export function setCell(draft: Draft, c: CollectionCardOut, f: Finish, qty: number | null, familyName: string): Draft {
  const key = cellKey(c.scryfall_id, f);
  const prev = draft[key];
  const was = prev?.was ?? ownedOf(c, f);
  const next = { ...draft };
  if (qty == null || qty === was) {
    delete next[key];
    return next;
  }
  next[key] = { id: c.scryfall_id, finish: f, qty, was, min: pledgedOf(c, f), unit: unitOf(c, f), name: c.name, family: familyName };
  return next;
}

/** The draft's change to one cell, signed (+2 = two copies to add, −1 = a count lowered by one). */
export function pendingOf(draft: Draft, id: string, finish: Finish): number {
  const e = draft[cellKey(id, finish)];
  return e ? e.qty - e.was : 0;
}

const markAdds = (draft: Draft, key: string): Draft => {
  const e = draft[key];
  return e && !e.adds ? { ...draft, [key]: { ...e, adds: true } } : draft;
};

/** Set a cell to "what you owned + n copies to add" (0 drops it). Marks it an addition. */
export function setPending(draft: Draft, c: CollectionCardOut, f: Finish, n: number, familyName: string): Draft {
  const key = cellKey(c.scryfall_id, f);
  const was = draft[key]?.was ?? ownedOf(c, f);
  return markAdds(setCell(draft, c, f, was + Math.max(0, n), familyName), key);
}

/** Add n copies (negative = take some back off). A cell lowered in Edit counts stays a
 *  count: the step moves its typed number (never below 0) instead of replacing it with an add. */
export function addPending(draft: Draft, c: CollectionCardOut, f: Finish, n: number, familyName: string): Draft {
  const e = draft[cellKey(c.scryfall_id, f)];
  // A typed (Modify) count stays a count, up or down: it keeps its stale check.
  if (e && !e.adds) return setCell(draft, c, f, Math.max(0, e.qty + n), familyName);
  return setPending(draft, c, f, Math.max(0, pendingOf(draft, c.scryfall_id, f)) + n, familyName);
}

export type DraftSummary = {
  /** Cells changed. */
  cells: number;
  /** Every changed cell only goes up (and there is at least one). */
  addsOnly: boolean;
  added: number;
  removed: number;
  /** Market value of the change (unpriced copies count $0). */
  value: number;
  /** Changed copies with no price. */
  unpriced: number;
  /** Cells below their pledged floor (Save stays off until fixed). */
  belowPledged: DraftEntry[];
  /** Cells to recheck because the collection moved under them (Save stays off). */
  moved: number;
  families: string[];
};

export function summarize(draft: Draft): DraftSummary {
  const s: DraftSummary = { cells: 0, addsOnly: false, added: 0, removed: 0, value: 0, unpriced: 0, belowPledged: [], moved: 0, families: [] };
  const fams = new Set<string>();
  for (const e of Object.values(draft)) {
    const d = e.qty - e.was;
    if (d === 0) continue;
    s.cells += 1;
    if (d > 0) s.added += d;
    else s.removed -= d;
    if (e.unit == null) s.unpriced += Math.abs(d);
    else s.value += d * e.unit;
    if (e.qty < e.min) s.belowPledged.push(e);
    if (e.moved) s.moved += 1;
    fams.add(e.family);
  }
  s.addsOnly = s.cells > 0 && s.removed === 0;
  s.families = [...fams].sort();
  s.value = Math.round(s.value * 100) / 100;
  return s;
}

export type StaleRow = { scryfall_id: string; finish: string; expected: number; current: number };

/** A save came back stale: rebase each listed cell on the collection's current
 *  count and flag it for a recheck (a cell that now already matches is dropped).
 *  A staged addition keeps its copies to add on top of the new count — nothing to recheck. */
export function rebaseStale(draft: Draft, rows: readonly StaleRow[]): Draft {
  const next = { ...draft };
  for (const r of rows) {
    if (r.finish !== 'nonfoil' && r.finish !== 'foil') continue;
    const key = cellKey(r.scryfall_id, r.finish);
    const e = next[key];
    if (!e) continue;
    if (e.adds) next[key] = { ...e, was: r.current, qty: r.current + (e.qty - e.was) };
    else if (e.qty === r.current) delete next[key];
    else next[key] = { ...e, was: r.current, moved: true };
  }
  return next;
}

/** Keep your count in a flagged cell (or every flagged cell with no key). */
export function confirmMoved(draft: Draft, key?: string): Draft {
  const keys = key ? [key] : Object.keys(draft);
  if (!keys.some((k) => draft[k]?.moved)) return draft;
  const next = { ...draft };
  for (const k of keys) if (next[k]?.moved) next[k] = { ...next[k], moved: false };
  return next;
}

/** After a save: drop the cells that were sent, but keep any you changed while it
 *  was in flight — rebased on the count just saved, so the next save isn't stale. */
export function dropSaved(draft: Draft, sent: Draft): Draft {
  const next = { ...draft };
  for (const [k, s] of Object.entries(sent)) {
    const e = next[k];
    if (!e) continue;
    if (e.qty === s.qty) delete next[k];
    else next[k] = { ...e, was: s.qty, moved: false };
  }
  return next;
}

/** The save body for POST /api/collection/checklist. */
export function toChanges(draft: Draft): CountIn[] {
  return Object.values(draft)
    .filter((e) => e.qty !== e.was)
    .map((e): CountIn =>
      e.adds && e.qty > e.was
        ? { scryfall_id: e.id, finish: e.finish, add: e.qty - e.was }
        : { scryfall_id: e.id, finish: e.finish, qty: e.qty, expected: e.was },
    );
}

/** "Final Fantasy" · "Final Fantasy, Bloomburrow" · "Final Fantasy +2". */
export function familyLabel(families: readonly string[]): string {
  if (families.length <= 2) return families.join(', ') || 'Collection';
  return `${families[0]} +${families.length - 1}`;
}

/** The largest count a draft cell holds (the server's rule too: checklist_draft.normalize). */
const MAX_CELL_COUNT = 9999;
const isCount = (n: unknown): n is number => Number.isInteger(n) && (n as number) >= 0 && (n as number) <= MAX_CELL_COUNT;

/** Restore a stored draft, dropping anything malformed (old shapes, hand edits). The
 *  same cell rule as the server (`checklist_draft.normalize`), pinned on both sides by
 *  tests/fixtures/checklist/draft_cells.json. */
export function readDraft(raw: string | null): Draft {
  if (!raw) return {};
  try {
    const obj = JSON.parse(raw) as unknown;
    if (!obj || typeof obj !== 'object') return {};
    const out: Record<string, DraftEntry> = {};
    for (const [k, v] of Object.entries(obj as Record<string, Partial<DraftEntry>>)) {
      if (
        v && typeof v.id === 'string' && v.id && (v.finish === 'nonfoil' || v.finish === 'foil') &&
        isCount(v.qty) && isCount(v.was) && (v.min === undefined || isCount(v.min)) &&
        (v.unit === undefined || v.unit === null || (typeof v.unit === 'number' && v.unit >= 0)) &&
        k === cellKey(v.id, v.finish)
      ) {
        out[k] = {
          id: v.id, finish: v.finish, qty: v.qty, was: v.was,
          min: v.min ?? 0,
          unit: typeof v.unit === 'number' ? v.unit : null,
          name: typeof v.name === 'string' ? v.name : v.id,
          family: typeof v.family === 'string' ? v.family : '',
          ...(v.moved === true ? { moved: true } : {}),
          ...(v.adds === true ? { adds: true } : {}),
        };
      }
    }
    return out;
  } catch {
    return {};
  }
}

/** Where keyboard focus goes from a cell. Enter/Tab walk DOWN the same finish
 *  (skipping printings without it); ←/→ switch finish within the row. */
export function nextCell(
  rows: readonly { finishes: readonly Finish[] }[],
  row: number,
  finish: Finish,
  move: 'down' | 'up' | 'left' | 'right',
): { row: number; finish: Finish } | null {
  if (move === 'left' || move === 'right') {
    const fs = rows[row]?.finishes ?? [];
    const i = fs.indexOf(finish) + (move === 'right' ? 1 : -1);
    return i >= 0 && i < fs.length ? { row, finish: fs[i] } : null;
  }
  const step = move === 'down' ? 1 : -1;
  for (let r = row + step; r >= 0 && r < rows.length; r += step) {
    if (rows[r].finishes.includes(finish)) return { row: r, finish };
  }
  return null;
}

const copies = (plus: number, minus: number) =>
  `${[plus ? `+${fmtInt(plus)}` : '', minus ? `−${fmtInt(minus)}` : ''].filter(Boolean).join(' ') || '±0'} ${plus + minus === 1 ? 'copy' : 'copies'}`;

/** The sheet summary while editing counts: the running diff (or the last save) in plain numbers. */
export function summaryLine(s: DraftSummary, saved: ChecklistOut | null, mode: EditMode = 'modify'): string {
  if (saved && !s.cells) {
    const n = saved.rows.length;
    return n
      ? `Saved ${fmtInt(n)} ${n === 1 ? 'count' : 'counts'} · ${copies(saved.copies_added, saved.copies_removed)}`
      : 'Nothing to save — every count matched';
  }
  const lead = mode === 'add' ? 'Adding' : 'Modifying';
  if (!s.cells) {
    const how = mode === 'add' ? 'type the copies you acquired' : 'type the count you own';
    return `${lead} · ${how}; Enter moves down, ←/→ switch finish, Esc undoes a cell`;
  }
  const val = `${s.value >= 0 ? '+' : '−'}${fmtUsd(Math.abs(s.value))}`;
  return `${lead} · ${fmtInt(s.cells)} ${s.cells === 1 ? 'change' : 'changes'} · ${copies(s.added, s.removed)} · ${val} at market${s.unpriced ? ` (${fmtInt(s.unpriced)} unpriced)` : ''}`;
}

/** The pending bar's status line: what the draft adds ("To add"), what the last save added, or the
 *  mixed-draft wording of `summaryLine` when counts also go down. */
export function pendingBarLine(s: DraftSummary, saved: ChecklistOut | null): string {
  if (saved && !s.cells && saved.rows.length && saved.copies_removed === 0) return `Added ${fmtInt(saved.copies_added)} ${saved.copies_added === 1 ? 'copy' : 'copies'}`;
  if (!s.addsOnly) return summaryLine(s, saved);
  const val = `+${fmtUsd(s.value)}`;
  return `To add · ${fmtInt(s.cells)} ${s.cells === 1 ? 'printing' : 'printings'} · ${fmtInt(s.added)} ${s.added === 1 ? 'copy' : 'copies'} · ${val} at market${s.unpriced ? ` (${fmtInt(s.unpriced)} unpriced)` : ''}`;
}

const plural = (n: number, one: string, many: string) => `${fmtInt(n)} ${n === 1 ? one : many}`;

export type ReviewGroups = { adding: PlanRow[]; lowering: PlanRow[]; removing: PlanRow[] };
type PlanRow = ChecklistPreviewOut['rows'][number];

/** The review's rows in three plain groups: copies going up, counts going down, counts going to zero. */
export function reviewGroups(p: ChecklistPreviewOut): ReviewGroups {
  const g: ReviewGroups = { adding: [], lowering: [], removing: [] };
  for (const r of p.rows) {
    if (r.delta > 0) g.adding.push(r);
    else if (r.delta < 0) (r.new === 0 ? g.removing : g.lowering).push(r);
  }
  return g;
}

/** The review's one-line totals: "+12 copies · −3 copies · +$41.20 at market · 2 unpriced". */
export function reviewTotals(p: ChecklistPreviewOut): string {
  const parts: string[] = [];
  if (p.copies_added) parts.push(`+${plural(p.copies_added, 'copy', 'copies')}`);
  if (p.copies_removed) parts.push(`−${plural(p.copies_removed, 'copy', 'copies')}`);
  if (!parts.length) parts.push('No copies change');
  const v = Math.round(p.value_change * 100) / 100;
  parts.push(`${v >= 0 ? '+' : '−'}${fmtUsd(Math.abs(v))} at market`);
  if (p.unpriced) parts.push(`${fmtInt(p.unpriced)} unpriced`);
  return parts.join(' · ');
}

/** Whether Approve can be undone from History. */
export function reviewRevertNote(p: ChecklistPreviewOut): string {
  return p.mode === 'additive'
    ? 'Only adds copies — you can revert it from History.'
    : 'Lowers some counts — it can’t be reverted from History (Undo restores it).';
}

/** Named lines listed per problem before "and N more". */
const LIST_CAP = 10;

const finishWord = (f: string) => (f === 'foil' ? 'foil' : 'nonfoil');

/** What stops Approve, in plain words (empty when nothing does). */
export function reviewProblems(p: ChecklistPreviewOut): string[] {
  const out: string[] = [];
  if (p.unknown.length) out.push(`${plural(p.unknown.length, 'printing isn’t', 'printings aren’t')} in the catalog — remove ${p.unknown.length === 1 ? 'it' : 'them'} from the sheet.`);
  if (p.stale.length) {
    out.push(`${plural(p.stale.length, 'count', 'counts')} changed in your collection since you started editing counts.`);
    for (const r of p.stale.slice(0, LIST_CAP)) {
      out.push(`${r.name} · ${r.set_code.toUpperCase()} ${r.collector_number} ${finishWord(r.finish)}: you started from ${fmtInt(r.expected)}, it’s ${fmtInt(r.current)} now.`);
    }
    if (p.stale.length > LIST_CAP) out.push(`and ${fmtInt(p.stale.length - LIST_CAP)} more`);
  }
  for (const b of p.below_pledged) {
    const decks = b.decks.length ? ` (${b.decks.join(', ')})` : '';
    out.push(`${b.name} ${finishWord(b.finish)}: ${b.qty} is below the ${b.pledged} in built decks${decks} — fix it in the sheet.`);
  }
  return out;
}

/** The cells flagged "moved" in the draft, named: "Azure Beastbinder nonfoil: now 3 in your collection, your count 4." */
export function movedLines(draft: Draft): string[] {
  const moved = Object.values(draft).filter((e) => e.moved);
  const out = moved.slice(0, LIST_CAP).map((e) => `${e.name} ${finishWord(e.finish)}: now ${fmtInt(e.was)} in your collection, your count ${fmtInt(e.qty)}.`);
  if (moved.length > LIST_CAP) out.push(`and ${fmtInt(moved.length - LIST_CAP)} more`);
  return out;
}

/** The printings the draft touches (any finish). */
export function draftedIds(draft: Draft): Set<string> {
  return new Set(Object.values(draft).map((e) => e.id));
}

/** Review: keep only the cards in `ids`, dropping sections (and family heads) left empty. */
export function onlyDrafted<S extends { level?: 1 | 2; items: { key: string }[] }>(sections: readonly S[], ids: ReadonlySet<string>): S[] {
  const out: S[] = [];
  let head: S | null = null;
  for (const s of sections) {
    if (s.level === 1) {
      head = s;
      continue;
    }
    const items = s.items.filter((c) => ids.has(c.key));
    if (!items.length) continue;
    if (head) out.push(head);
    head = null;
    out.push({ ...s, items });
  }
  return out;
}
