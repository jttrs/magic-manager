import { readDraft } from '../src/core/checklist';

// No Playwright imports: src/core/draftMock.test.ts runs this over tests/fixtures/checklist/draft_cells.json
// (the cell rule the server's checklist_draft.normalize and the browser's readDraft are pinned to).

/** The server's per-user Edit counts draft, offline (checklist_draft.py). */
export type DraftMock = { rev: number; cells: Record<string, unknown>; at: Record<string, number>; dropped: Record<string, number> };
type Reply = { status?: number; json: unknown };
type PatchIn = { base_rev: number; set: Record<string, unknown>; drop: string[]; at?: Record<string, number> };
type SavedChange = { scryfall_id: string; finish: string; qty?: number | null; add?: number | null };

export const newDraft = (cells?: Record<string, unknown>): DraftMock => ({ rev: cells ? 1 : 0, cells: { ...cells }, at: {}, dropped: {} });

const out = (d: DraftMock, conflict = false) => ({ rev: d.rev, updated_at: null, cells: d.cells, conflict, server_time: Date.now() });

export const getDraft = (d: DraftMock): Reply => ({ json: out(d) });

/** PATCH: every set cell must pass the cell rule (else 422, nothing written); an edit
 *  older than the time stored for its cell (set or dropped) is ignored, so the newest
 *  edit of a cell wins; a patch that changes nothing writes nothing. */
export function patchDraft(d: DraftMock, body: PatchIn): Reply {
  const clean: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(body.set)) {
    const cell = readDraft(JSON.stringify({ [k]: v }))[k];
    if (!cell) return { status: 422, json: { detail: `${k}: not a valid draft cell`, code: 'value_error' } };
    clean[k] = cell;
  }
  const times = body.at ?? {};
  const older = (k: string) => times[k] !== undefined && Math.max(d.at[k] ?? -1, d.dropped[k] ?? -1) > times[k];
  const conflict = body.base_rev !== d.rev;
  let changed = false;
  for (const k of body.drop) {
    if (older(k)) continue;
    changed = true;
    delete d.cells[k];
    delete d.at[k];
    if (times[k] !== undefined) d.dropped[k] = times[k];
  }
  for (const [k, cell] of Object.entries(clean)) {
    if (older(k)) continue;
    changed = true;
    d.cells[k] = cell;
    delete d.dropped[k];
    if (times[k] !== undefined) d.at[k] = times[k];
    else delete d.at[k];
  }
  if (changed) d.rev += 1;
  return { json: out(d, conflict) };
}

/** A removed timed cell stays dropped just after its own edit (checklist_draft._gone). */
function gone(d: DraftMock, k: string): void {
  if (d.at[k] !== undefined) d.dropped[k] = d.at[k] + 1;
  delete d.at[k];
  delete d.cells[k];
}

/** DELETE: discard every cell (the rev moves only when there was something to drop). */
export function clearDraft(d: DraftMock): Reply {
  if (Object.keys(d.cells).length) {
    for (const k of Object.keys(d.cells)) gone(d, k);
    d.rev += 1;
  }
  return { json: out(d) };
}

/** After a save: drop the cells it wrote, matched by what was saved (checklist_draft.drop_saved) —
 *  a cell edited again since stays. */
export function dropSavedFromDraft(d: DraftMock, changes: readonly SavedChange[]): void {
  let dropped = false;
  for (const c of changes) {
    const k = `${c.scryfall_id}|${c.finish}`;
    const e = d.cells[k] as { qty: number; was: number; adds?: boolean } | undefined;
    if (!e) continue;
    const match = c.add != null ? !!e.adds && e.qty - e.was === c.add : e.qty === c.qty;
    if (match) {
      gone(d, k);
      dropped = true;
    }
  }
  if (dropped) d.rev += 1;
}
