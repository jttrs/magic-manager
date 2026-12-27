// Deck editor draft: a pure, framework-free model of an in-progress decklist.
// The editor renders it; every edit is a function returning a new draft, so the
// diff against the saved version (and Save's payload) is always derivable.
import type { DeckCardOut, DeckSummaryOut, DraftCardIn, PickOut, PrintingOut } from './api';
import { DECK_SECTIONS, deckSection } from './decks';
import { chosenPrinting, type ReviewLine } from './ingest';

export type Board = DraftCardIn['board'];
export type DraftFinish = DraftCardIn['finish'];

export type DraftRow = {
  key: string;
  printing: PrintingOut;
  board: Board;
  finish: DraftFinish;
  count: number;
  /** Count in the saved version (0 = newly added). */
  saved: number;
  /** Keep this exact printing; otherwise any printing of the card fills the row
   *  (unless the whole deck is exact). */
  keepExact: boolean;
  /** `keepExact` in the saved version. */
  savedExact: boolean;
  /** The saved printing + finish this row was swapped from (art swaps). */
  origin?: { printing: PrintingOut; finish: DraftFinish; keepExact: boolean };
  /** Copies swapped onto this row from other rows (art swaps that merged); undo moves them back.
   *  `keepExact` is the source row's, `intoExact` what this row's was before the merge. */
  absorbed?: { key: string; printing: PrintingOut; count: number; keepExact: boolean; intoExact: boolean }[];
};

/** `tokens`: the saved token board — not editable here, carried unchanged into
 *  every save so a save never drops a deck's tokens. */
export type Draft = { rows: DraftRow[]; tokens?: DraftCardIn[] };

/** Which printing stands for a deck's cards (the server's `printing_policy`). */
export type PrintingPolicy = DeckSummaryOut['printing_policy'];
export const POLICY_LABEL: Record<PrintingPolicy, string> = { cheapest: 'Cheapest', generic: 'Newest', exact: 'Exact' };

/** Any printing of the card fills this row. */
export const takesAny = (row: Pick<DraftRow, 'keepExact'>, policy: PrintingPolicy) => policy !== 'exact' && !row.keepExact;

/** What a row shows: the printing standing for it, its finish and copies you own of what can fill it. */
export type RowView = { printing: PrintingOut; finish: DraftFinish; owned: number; free: number; any: boolean };

/** An any-printing row shows the policy's stand-in (`picks`, by stored printing); every other row,
 *  and one whose stand-in hasn't arrived, shows its stored printing. */
export function rowView(row: DraftRow, policy: PrintingPolicy, picks: Readonly<Record<string, PickOut>>): RowView {
  const any = takesAny(row, policy);
  const pick = any ? picks[row.printing.scryfall_id] : undefined;
  if (pick) return { printing: pick.printing, finish: pick.finish, owned: pick.owned, free: pick.free, any };
  return {
    printing: row.printing, finish: row.finish, any, free: row.printing.free ?? 0,
    owned: Object.values(row.printing.owned ?? {}).reduce((s, n) => s + n, 0),
  };
}

const rowKey = (sid: string, board: Board, finish: DraftFinish) => `${sid}|${board}|${finish}`;

/** Boards that count toward the deck's size. */
const COUNTED: readonly Board[] = ['commander', 'main', 'companion'];

export function draftFromDeck(cards: readonly DeckCardOut[]): Draft {
  return {
    tokens: cards
      .filter((c) => c.board === 'token')
      .map((c) => ({ scryfall_id: c.printing.scryfall_id, board: c.board, finish: c.finish, count: c.count })),
    rows: cards
      .filter((c) => c.board !== 'token')
      .map((c) => ({
        key: rowKey(c.printing.scryfall_id, c.board, c.finish),
        printing: { ...c.printing, type_line: c.printing.type_line ?? c.type_line, cmc: c.printing.cmc ?? c.cmc },
        board: c.board,
        finish: c.finish,
        count: c.count,
        saved: c.count,
        keepExact: c.keep_exact ?? false,
        savedExact: c.keep_exact ?? false,
      })),
  };
}

/** Add one copy of a printing to a board (sums into an existing row). Defaults
 *  to 'either' finish so building picks whichever copy is free. */
export const addCard = (d: Draft, p: PrintingOut, board: Board = 'main', finish: DraftFinish = 'either'): Draft =>
  addLines(d, [{ printing: p, board, finish, count: 1 }]);

export const BOARD_LABEL: Record<Board, string> = { commander: 'Commander', main: 'Main deck', companion: 'Companion', side: 'Sideboard', maybe: 'Maybe', token: 'Tokens' };

const MAX_COUNT = 999;

/** The editor's Bulk Add tab: the pasted text, its reviewed read, and the last add's note.
 *  Held by the editor so switching tabs or panes keeps a half-reviewed list. */
export type BulkState = { text: string; read: { lines: ReviewLine[]; warnings: string[] } | null; done: string | null };
export const BULK_EMPTY: BulkState = { text: '', read: null, done: null };

export type DraftAdd = { printing: PrintingOut; board: Board; finish: DraftFinish; count: number };

/** Bulk add: each line sums into the row already on that printing/board/finish, or starts one. */
export function addLines(d: Draft, adds: readonly DraftAdd[]): Draft {
  let rows = d.rows;
  for (const a of adds) {
    if (a.count <= 0) continue;
    const key = rowKey(a.printing.scryfall_id, a.board, a.finish);
    rows = rows.some((r) => r.key === key)
      ? rows.map((r) => (r.key === key ? { ...r, count: Math.min(MAX_COUNT, r.count + a.count) } : r))
      : [...rows, { key, printing: a.printing, board: a.board, finish: a.finish, count: Math.min(MAX_COUNT, a.count), saved: 0, keepExact: false, savedExact: false }];
  }
  return rows === d.rows ? d : { ...d, rows };
}

/** Reviewed paste lines → draft adds: included, resolved lines only; the server's
 *  board for the line's section picks the board; a foil line stays foil, the rest take 'either' (Build uses
 *  whichever copy is free, like a card added from Search). */
export function addsFromReview(lines: readonly ReviewLine[]): DraftAdd[] {
  return lines.flatMap((l) => {
    const p = chosenPrinting(l);
    if (!l.include || !p) return [];
    return [{ printing: p, board: l.board ?? 'main', finish: l.finish === 'foil' ? 'foil' : 'either', count: l.qty }];
  });
}

/** Set a row's count. A new row dropped to 0 disappears; a saved row stays (count 0 = removed, undoable). */
export function setCount(d: Draft, key: string, count: number): Draft {
  const n = Math.max(0, Math.min(MAX_COUNT, Math.floor(count)));
  return {
    ...d,
    rows: d.rows
      .map((r) => (r.key === key ? { ...r, count: n } : r))
      .filter((r) => r.count > 0 || r.saved > 0),
  };
}

/** Pin a row to its stored printing, or let any printing fill it. */
export const setExact = (d: Draft, key: string, keepExact: boolean): Draft => ({
  ...d, rows: d.rows.map((r) => (r.key === key ? { ...r, keepExact } : r)),
});

/** Re-key a row onto another board/finish, merging into a row that already sits there. */
function rekey(d: Draft, key: string, board: Board, finish: DraftFinish): Draft {
  const row = d.rows.find((r) => r.key === key);
  if (!row) return d;
  const next = rowKey(row.printing.scryfall_id, board, finish);
  if (next === key) return d;
  const moved = row.count;
  let rows = d.rows.map((r) => (r.key === key ? { ...r, count: 0 } : r));
  const target = rows.find((r) => r.key === next);
  rows = target
    ? rows.map((r) => (r.key === next ? { ...r, count: r.count + moved, keepExact: r.keepExact || row.keepExact } : r))
    : [...rows, { ...row, key: next, board, finish, count: moved, saved: 0, savedExact: false, origin: undefined, absorbed: undefined }];
  return { ...d, rows: rows.filter((r) => r.count > 0 || r.saved > 0) };
}

export const moveCard = (d: Draft, key: string, board: Board) => {
  const row = d.rows.find((r) => r.key === key);
  return row ? rekey(d, key, board, row.finish) : d;
};

export const setFinish = (d: Draft, key: string, finish: DraftFinish) => {
  const row = d.rows.find((r) => r.key === key);
  return row ? rekey(d, key, row.board, finish) : d;
};

/** Put a row on another printing of the same card, keeping board, count and
 *  finish (a finish the new printing lacks falls back to 'either'). The row
 *  remembers the saved printing so the swap shows as a change and can be undone;
 *  swapping back to it clears the mark. Lands on a row already there → merged.
 *  Choosing a printing is choosing its art, so the row keeps it (`keepExact`). */
export function swapPrinting(d: Draft, key: string, p: PrintingOut, finish?: DraftFinish): Draft {
  const row = d.rows.find((r) => r.key === key);
  if (!row) return d;
  const origin = row.origin ?? (row.saved > 0 ? { printing: row.printing, finish: row.finish, keepExact: row.keepExact } : undefined);
  const want = finish ?? row.finish;
  const fin: DraftFinish = want === 'either' || p.finishes.includes(want) ? want : 'either';
  const next = rowKey(p.scryfall_id, row.board, fin);
  if (next === key) return setExact(d, key, true);
  const target = d.rows.find((r) => r.key === next);
  if (target) {
    // The source row stays (count 0) and the target remembers what it took, so undo can give it back.
    const took = [{ key, printing: row.printing, count: row.count, keepExact: row.keepExact, intoExact: target.keepExact }, ...(row.absorbed ?? [])];
    return {
      ...d,
      rows: d.rows
        .map((r) => (r.key === next
          ? { ...r, count: r.count + row.count, keepExact: true, absorbed: [...(r.absorbed ?? []), ...took] }
          : r.key === key ? { ...r, count: 0, absorbed: undefined } : r))
        .filter((r) => r.count > 0 || r.saved > 0),
    };
  }
  const back = origin && origin.printing.scryfall_id === p.scryfall_id && origin.finish === fin;
  return {
    ...d,
    rows: d.rows.map((r) => (r.key === key ? { ...r, key: next, printing: p, finish: fin, keepExact: true, origin: back ? undefined : origin } : r)),
  };
}

/** Undo an art swap: copies that merged in go back to their rows, and the row
 *  itself returns to the saved printing and finish. */
export function restorePrinting(d: Draft, key: string): Draft {
  let cur = d;
  const row = cur.rows.find((r) => r.key === key);
  if (!row) return d;
  if (row.absorbed?.length) {
    const back = new Map<string, number>();
    let left = row.count;
    for (const a of row.absorbed) {
      const n = Math.min(a.count, left);
      left -= n;
      back.set(a.key, (back.get(a.key) ?? 0) + n);
    }
    const gone = row.absorbed.filter((a, i, all) => !cur.rows.some((r) => r.key === a.key) && all.findIndex((b) => b.key === a.key) === i);
    const revived: DraftRow[] = gone.map((a) => {
      const [, board, finish] = a.key.split('|');
      return { key: a.key, printing: a.printing, board: board as Board, finish: finish as DraftFinish, count: back.get(a.key) ?? 0, saved: 0, keepExact: a.keepExact, savedExact: false };
    });
    cur = {
      ...cur,
      rows: [
        ...cur.rows.map((r) => (r.key === key ? { ...r, count: left, keepExact: row.absorbed![0]!.intoExact, absorbed: undefined } : back.has(r.key) ? { ...r, count: r.count + back.get(r.key)! } : r)),
        ...revived,
      ].filter((r) => r.count > 0 || r.saved > 0),
    };
  }
  const now = cur.rows.find((r) => r.key === key);
  if (!now?.origin) return cur;
  const { printing, finish, keepExact } = now.origin;
  // Landing on a row already there keeps the merge's pin; else the row gets its own back.
  const home = rowKey(printing.scryfall_id, now.board, finish);
  const back = swapPrinting(cur, key, printing, finish);
  return cur.rows.some((r) => r.key === home) ? back : setExact(back, home, keepExact);
}

export type DraftStats = { size: number; target: number | null; added: number; removed: number; swapped: number; repinned: number; dirty: boolean };

/** Deck size (commander + main + companion) vs the format's target, and the
 *  card-quantity diff vs the saved version. Per card and board, copies that
 *  only moved to another printing or finish count as `swapped`, not +/−;
 *  `repinned` = saved rows whose only change is keeping (or not) their printing. */
export function draftStats(d: Draft, format: string | null | undefined): DraftStats {
  let size = 0, added = 0, removed = 0, swapped = 0;
  const groups = new Map<string, Map<string, number>>();
  const bump = (g: string, k: string, n: number) => {
    const m = groups.get(g) ?? new Map<string, number>();
    m.set(k, (m.get(k) ?? 0) + n);
    groups.set(g, m);
  };
  for (const r of d.rows) {
    if (COUNTED.includes(r.board)) size += r.count;
    const g = `${r.printing.oracle_id ?? r.printing.scryfall_id}|${r.board}`;
    bump(g, `${r.printing.scryfall_id}|${r.finish}`, r.count);
    const was = r.origin ?? { printing: r.printing, finish: r.finish };
    bump(g, `${was.printing.scryfall_id}|${was.finish}`, -r.saved);
  }
  for (const m of groups.values()) {
    let plus = 0, minus = 0;
    for (const n of m.values()) {
      if (n > 0) plus += n;
      else minus -= n;
    }
    const moved = Math.min(plus, minus);
    swapped += moved;
    added += plus - moved;
    removed += minus - moved;
  }
  const f = (format ?? '').toLowerCase();
  const target = ['commander', 'edh', 'brawl', 'paupercommander'].includes(f) ? 100 : f === 'oathbreaker' ? 60 : f ? 60 : null;
  const repinned = d.rows.filter((r) => r.count > 0 && r.saved > 0 && !r.origin && r.keepExact !== r.savedExact).length;
  return { size, target, added, removed, swapped, repinned, dirty: added + removed + swapped + repinned > 0 };
}

export type DraftSection = { key: string; label: string; count: number; rows: DraftRow[] };

/** Rows grouped like the deck view (Commander · Creatures · … · Sideboard · Maybe), name order within. */
export function draftSections(d: Draft): DraftSection[] {
  const m = new Map<string, DraftRow[]>();
  for (const r of d.rows) {
    const s = deckSection({ board: r.board, type_line: r.printing.type_line ?? null });
    m.set(s, [...(m.get(s) ?? []), r]);
  }
  return DECK_SECTIONS.filter((s) => m.has(s)).map((s) => {
    const rows = m.get(s)!.sort((a, b) => a.printing.name.localeCompare(b.printing.name));
    return { key: s, label: s, count: rows.reduce((t, r) => t + r.count, 0), rows };
  });
}

/** Save payload: every live row (count 0 rows are dropped = removed), plus the
 *  saved token board unchanged. */
export const draftCards = (d: Draft): DraftCardIn[] => [
  ...d.rows.filter((r) => r.count > 0).map((r) => ({ scryfall_id: r.printing.scryfall_id, board: r.board, finish: r.finish, count: r.count, keep_exact: r.keepExact })),
  ...(d.tokens ?? []),
];

/** Oracle ids already in the deck (any board), to mark search/suggestion hits. */
export const draftOracles = (d: Draft): Set<string> =>
  new Set(d.rows.filter((r) => r.count > 0 && r.printing.oracle_id).map((r) => r.printing.oracle_id!));

export const commanderName = (d: Draft): string | null =>
  d.rows.find((r) => r.board === 'commander' && r.count > 0)?.printing.name ?? null;

/** Could this printing lead a Commander deck? (legendary creature / "can be your commander"). */
export const canCommand = (p: Pick<PrintingOut, 'type_line'>): boolean =>
  /\bLegendary\b.*\b(Creature|Planeswalker)\b/.test(p.type_line ?? '') || /\bBackground\b/.test(p.type_line ?? '');

/** Owned-and-free first, then owned, then the rest (stable). */
export function collectionFirst(items: readonly PrintingOut[]): PrintingOut[] {
  const rank = (p: PrintingOut) => ((p.free ?? 0) > 0 ? 0 : Object.values(p.owned ?? {}).some((n) => n > 0) ? 1 : 2);
  return [...items].map((x, i) => [x, i] as const).sort((a, b) => rank(a[0]) - rank(b[0]) || a[1] - b[1]).map(([x]) => x);
}
