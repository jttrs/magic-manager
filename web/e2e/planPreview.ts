import { unitOf } from '../src/core/checklist';

// No Playwright imports: src/core/planPreview.test.ts runs this over tests/fixtures/checklist/totals.json
// (the same golden cases the server's plan_counts and the client's summarize are pinned to).
type PlanCard = { scryfall_id: string; name: string; set_code: string; collector_number: string; owned: Record<string, number | undefined>; pledged: Record<string, number | undefined>; price_usd: number | null; price_usd_foil: number | null };
type PlanChange = { scryfall_id: string; finish: 'nonfoil' | 'foil'; qty?: number | null; add?: number | null };

/** The server's dry run (POST /api/collection/checklist/preview), offline: rows for the cells that change. */
export function planPreview(cards: readonly PlanCard[], changes: readonly PlanChange[]) {
  const byId = new Map(cards.map((c) => [c.scryfall_id, c]));
  const rows: {
    scryfall_id: string; finish: 'nonfoil' | 'foil'; name: string; set_code: string; collector_number: string;
    kind: 'add' | 'set'; old: number; new: number; delta: number; pledged: number; unit_usd: number | null;
  }[] = [];
  const below_pledged: { scryfall_id: string; finish: 'nonfoil' | 'foil'; name: string; qty: number; pledged: number; decks: string[] }[] = [];
  for (const ch of changes) {
    const c = byId.get(ch.scryfall_id);
    if (!c) continue;
    const old = c.owned[ch.finish] ?? 0;
    const target = ch.add != null ? old + ch.add : (ch.qty ?? old);
    const pledged = c.pledged[ch.finish] ?? 0;
    if (target < pledged) below_pledged.push({ scryfall_id: c.scryfall_id, finish: ch.finish, name: c.name, qty: target, pledged, decks: [] });
    if (target === old) continue;
    rows.push({
      scryfall_id: c.scryfall_id, finish: ch.finish, name: c.name, set_code: c.set_code, collector_number: c.collector_number,
      kind: ch.add != null ? 'add' : 'set', old, new: target, delta: target - old, pledged, unit_usd: unitOf(c, ch.finish),
    });
  }
  const copies_added = rows.reduce((n, r) => n + Math.max(0, r.delta), 0);
  const copies_removed = rows.reduce((n, r) => n + Math.max(0, -r.delta), 0);
  return {
    rows, unknown: [], stale: [], below_pledged, copies_added, copies_removed,
    value_change: Math.round(rows.reduce((v, r) => v + r.delta * (r.unit_usd ?? 0), 0) * 100) / 100,
    unpriced: rows.reduce((n, r) => n + (r.unit_usd == null ? Math.abs(r.delta) : 0), 0),
    mode: rows.every((r) => r.delta > 0) ? 'additive' : 'replace',
    ok: below_pledged.length === 0,
  };
}
