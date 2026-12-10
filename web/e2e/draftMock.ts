import { readDraft } from '../src/core/checklist';

// No Playwright imports: src/core/draftMock.test.ts runs this over tests/fixtures/checklist/draft_cells.json
// (the cell rule the server's checklist_draft.normalize and the browser's readDraft are pinned to).

/** The server's per-user Edit counts draft, offline (checklist_draft.py). */
export type DraftMock = { rev: number; cells: Record<string, unknown> };
type Reply = { status?: number; json: unknown };
type PatchIn = { base_rev: number; set: Record<string, unknown>; drop: string[] };
type SavedChange = { scryfall_id: string; finish: string; qty?: number | null; add?: number | null };

export const newDraft = (cells?: Record<string, unknown>): DraftMock => ({ rev: cells ? 1 : 0, cells: { ...cells } });

const out = (d: DraftMock, conflict = false) => ({ rev: d.rev, updated_at: null, cells: d.cells, conflict });

export const getDraft = (d: DraftMock): Reply => ({ json: out(d) });

/** PATCH: every set cell must pass the cell rule (else 422, nothing written); the last
 *  edit to a cell wins; an empty patch writes nothing. */
export function patchDraft(d: DraftMock, body: PatchIn): Reply {
  const clean: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(body.set)) {
    const cell = readDraft(JSON.stringify({ [k]: v }))[k];
    if (!cell) return { status: 422, json: { detail: `${k}: not a valid draft cell`, code: 'value_error' } };
    clean[k] = cell;
  }
  const conflict = body.base_rev !== d.rev;
  if (!Object.keys(clean).length && !body.drop.length) return { json: out(d, conflict) };
  for (const k of body.drop) delete d.cells[k];
  Object.assign(d.cells, clean);
  d.rev += 1;
  return { json: out(d, conflict) };
}

/** DELETE: discard every cell (the rev moves only when there was something to drop). */
export function clearDraft(d: DraftMock): Reply {
  if (Object.keys(d.cells).length) {
    d.cells = {};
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
      delete d.cells[k];
      dropped = true;
    }
  }
  if (dropped) d.rev += 1;
}
