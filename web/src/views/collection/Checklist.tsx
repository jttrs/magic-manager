import { CardRef } from '../../components/CardRef';
import { CARD_REF_NAME } from '../../components/cardRefClass';
import { memo, useCallback, useContext, useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import { Button } from '../../components/Button';
import { ConfirmDialog } from '../../components/ConfirmDialog';
import { CountInput } from '../../components/controls/Inputs';
import { PageScroll } from '../../components/pageScroll';
import { useSheetVirtualizer } from '../../components/useSheetVirtualizer';
import type { GuideSection } from '../../components/VirtualGuide';
import type { CollectionCardOut } from '../../core/api';
import { cellKey, cellText, cellValue, countFinishes, nextCell, ownedOf, parseCount, pledgedOf, type Draft, type EditMode, type Finish } from '../../core/checklist';
import { fmtInt, fmtUsd } from '../../core/format';
import { rarityLetter, treatmentLabels, type GuideCard } from '../../core/guideCard';
import { ReviewChanges } from './ReviewChanges';
import type { Checklist } from './useChecklist';

type Line = { kind: 'line'; key: string; card: GuideCard; data: CollectionCardOut; family: string; finishes: Finish[]; n: number };
type Row = { kind: 'head'; key: string; label: string; level: 1 | 2; meta?: string } | Line;
/** The cell keyboard navigation goes to — keyed by card, so filtering never moves it onto another card. */
type Target = { id: string; finish: Finish };

const LINE_H = 40;

/** Checklist mode's sheet body: one ruled line per printing with a count cell
 *  per finish. Enter/Tab walk down the finish column (Shift goes up), ←/→ switch
 *  finish, Esc puts the cell back. Virtualized for whole set families. */
export function ChecklistTable({ sections, byId, familyNames, checklist, mode }: {
  sections: GuideSection[];
  byId: ReadonlyMap<string, CollectionCardOut>;
  familyNames: ReadonlyMap<string, string>;
  checklist: Checklist;
  mode: EditMode;
}) {
  const pageScrolls = useContext(PageScroll);
  const [region, setRegion] = useState<HTMLDivElement | null>(null);
  const [target, setTarget] = useState<Target | null>(null);
  // Set by keyboard navigation and consumed by the cell that takes focus, so a
  // row remounting (scroll, refetch, filter) never steals focus on its own.
  const pendingFocus = useRef(false);
  const grabFocus = useCallback(() => {
    const take = pendingFocus.current;
    pendingFocus.current = false;
    return take;
  }, []);

  const { rows, lines } = useMemo(() => {
    const rows: Row[] = [];
    const lines: Line[] = [];
    for (const s of sections) {
      rows.push({ kind: 'head', key: `h:${s.key}`, label: s.label, level: s.level ?? 2, meta: s.level === 1 ? undefined : `${fmtInt(s.items.length)}` });
      for (const card of s.items) {
        const data = byId.get(card.key);
        if (!data) continue;
        const line: Line = { kind: 'line', key: `${s.key}:${card.key}`, card, data, family: familyNames.get(data.family) ?? data.family.toUpperCase(), finishes: countFinishes(data), n: lines.length };
        rows.push(line);
        lines.push(line);
      }
    }
    return { rows, lines };
  }, [sections, byId, familyNames]);

  const rowOf = useMemo(() => {
    const m = new Map<number, number>();
    rows.forEach((r, i) => r.kind === 'line' && m.set(r.n, i));
    return m;
  }, [rows]);

  const { virt, page, top } = useSheetVirtualizer(region, {
    count: rows.length,
    estimateSize: (i) => (rows[i].kind === 'line' ? LINE_H : (rows[i] as { level: number }).level === 1 ? 52 : 34),
    getItemKey: (i) => rows[i].key,
    overscan: 20,
    // The page scrolls under the column heads and the pending bar: keep the cell you move to clear of both.
    scrollPaddingStart: pageScrolls ? 32 : 0,
    scrollPaddingEnd: pageScrolls ? 120 : 0,
  });

  const go = (to: { row: number; finish: Finish } | null) => {
    const line = to ? lines[to.row] : undefined;
    if (!to || !line) return false;
    pendingFocus.current = true;
    setTarget({ id: line.data.scryfall_id, finish: to.finish });
    const r = rowOf.get(to.row);
    if (r != null) virt.scrollToIndex(r, { align: 'auto' });
    return true;
  };

  const onKey = (line: Line, finish: Finish) => (e: KeyboardEvent<HTMLInputElement>) => {
    const move =
      e.key === 'Enter' || e.key === 'Tab' ? (e.shiftKey ? 'up' : 'down')
      : e.key === 'ArrowDown' ? 'down'
      : e.key === 'ArrowUp' ? 'up'
      : e.key === 'ArrowLeft' ? 'left'
      : e.key === 'ArrowRight' ? 'right'
      : null;
    if (e.key === 'Escape') {
      e.preventDefault();
      checklist.set(line.data, finish, null, line.family);
      return;
    }
    if (!move) return;
    // Enter/Tab on a flagged cell keeps your count.
    if (e.key === 'Enter' || e.key === 'Tab') checklist.confirm(line.data, finish);
    if (go(nextCell(lines, line.n, finish, move))) e.preventDefault();
    else if (e.key === 'Enter') e.preventDefault();
  };

  return (
    <div className="@container flex h-full min-h-0 flex-col">
      <div aria-hidden className={`mx-sheet items-end ${page ? 'sticky top-0 z-10 bg-paper pt-1' : ''} border-b-2 border-rule-strong pb-1 text-xs voice-semi font-medium uppercase tracking-caps-wide text-ink-muted ${GRID}`}>
        <span className="@[26rem]:hidden">Printing</span>
        <span className="hidden @[26rem]:block">Set</span>
        <span className="hidden @[26rem]:block">CN</span>
        <span className="hidden @[26rem]:block">Name</span>
        <span className="hidden @[26rem]:block">R</span>
        <span className="hidden @[48rem]:block">Treatment</span>
        <span className="hidden text-right @[48rem]:block">$</span>
        <span className="hidden text-right @[48rem]:block">$ foil ✦</span>
        <span className="text-right">Nonfoil</span>
        <span className="text-right">Foil ✦</span>
      </div>
      <div ref={setRegion} role="region" aria-label="Your counts" className={`min-h-0 flex-1 px-sheet pb-6 ${page ? '' : 'overflow-y-auto overscroll-contain'}`}>
        <div className="relative w-full" style={{ height: virt.getTotalSize() }}>
          {virt.getVirtualItems().map((vi) => {
            const row = rows[vi.index];
            return (
              <div key={vi.key} data-index={vi.index} ref={virt.measureElement} className="absolute left-0 top-0 w-full" style={{ transform: `translateY(${top(vi.start)}px)` }}>
                {row.kind === 'head' ? (
                  <div className={row.level === 1 ? 'flex items-end border-b-2 border-rule-strong pb-1.5 pt-5 text-ink' : 'flex items-center border-b border-rule pb-1 pt-3 text-ink-muted'}>
                    <span className={row.level === 1 ? 'text-2xl voice-condensed font-bold uppercase leading-none' : 'text-sm voice-condensed font-medium uppercase tracking-caps'}>{row.label}</span>
                    {row.meta && <span className="ml-auto text-sm tabular">{row.meta}</span>}
                  </div>
                ) : (
                  <CountLine
                    line={row}
                    draft={checklist.draft}
                    mode={mode}
                    focus={target?.id === row.data.scryfall_id ? target.finish : null}
                    grabFocus={grabFocus}
                    onFocusCell={(finish) => setTarget({ id: row.data.scryfall_id, finish })}
                    onSet={(finish, qty) => checklist.type(row.data, finish, qty, mode, row.family)}
                    onKey={(finish) => onKey(row, finish)}
                  />
                )}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}

/** Column templates by container width: compact (name + two counts), spreadsheet (set · CN · name · rarity · counts),
 *  wide (adds treatment and both prices). */
const GRID = 'grid gap-2 grid-cols-[minmax(0,1fr)_repeat(2,5.25rem)] @[26rem]:grid-cols-[3rem_3rem_minmax(0,1fr)_1.25rem_repeat(2,6.5rem)] @[48rem]:grid-cols-[3rem_3rem_minmax(0,1fr)_1.25rem_8rem_4rem_4.5rem_repeat(2,6.5rem)]';

type LineProps = {
  line: Line;
  draft: Draft;
  mode: EditMode;
  focus: Finish | null;
  grabFocus: () => boolean;
  onFocusCell: (f: Finish) => void;
  onSet: (f: Finish, qty: number | null) => void;
  onKey: (f: Finish) => (e: KeyboardEvent<HTMLInputElement>) => void;
};

const CountLine = memo(function CountLine({ line, draft, mode, focus, grabFocus, onFocusCell, onSet, onKey }: LineProps) {
  const { card, data } = line;
  const edited = line.finishes.some((f) => draft[cellKey(data.scryfall_id, f)]);
  return (
    <div className={`min-h-10 items-center ruled ${GRID} ${edited ? 'highlighter' : ''}`}>
      <span className="flex min-w-0 flex-col leading-tight @[26rem]:hidden">
        <CardRef card={card} className={`${CARD_REF_NAME} text-sm voice-semi`} />
        <span className="truncate text-2xs tabular text-ink-muted" translate="no">
          {[card.setCode, card.cn, rarityLetter(card.rarity)].filter(Boolean).join(' · ')}
          {card.tags.length > 0 && ` · ${card.tags.join(' · ')}`}
        </span>
      </span>
      <span className="hidden truncate text-xs tabular uppercase text-ink-muted @[26rem]:block" translate="no">{data.set_code}</span>
      <span className="hidden truncate text-xs tabular text-ink-muted @[26rem]:block" translate="no">{data.collector_number}</span>
      <span className="hidden min-w-0 @[26rem]:block">
        <CardRef card={card} className={`${CARD_REF_NAME} block max-w-full text-sm voice-semi`} />
      </span>
      <span className="hidden text-xs tabular text-ink-muted @[26rem]:block" title={data.rarity}>{rarityLetter(data.rarity)}</span>
      <span className="hidden truncate text-xs text-ink-muted @[48rem]:block">{treatmentLabels(data.treatment).join(' · ')}</span>
      <span className="hidden text-right text-xs tabular text-ink-muted @[48rem]:block">{fmtUsd(data.price_usd)}</span>
      <span className="hidden text-right text-xs tabular text-ink-muted @[48rem]:block">{data.finishes.includes('foil') || data.finishes.includes('etched') ? fmtUsd(data.price_usd_foil) : '—'}</span>
      {(['nonfoil', 'foil'] as const).map((f) =>
        line.finishes.includes(f) ? (
          <CountCell
            key={f}
            label={`${card.name} ${card.setCode ?? ''} ${card.cn ?? ''} ${f}`}
            mode={mode}
            text={cellText(draft, data, f, mode)}
            was={draft[cellKey(data.scryfall_id, f)]?.was ?? ownedOf(data, f)}
            value={cellValue(draft, data, f)}
            isAdd={!!draft[cellKey(data.scryfall_id, f)]?.adds}
            pledged={pledgedOf(data, f)}
            moved={!!draft[cellKey(data.scryfall_id, f)]?.moved}
            focused={focus === f}
            grabFocus={grabFocus}
            onFocus={() => onFocusCell(f)}
            onSet={(q) => onSet(f, q)}
            onKeyDown={onKey(f)}
          />
        ) : (
          <span key={f} className="text-right text-sm text-ink-muted" title={`No ${f} printing`}>—</span>
        ),
      )}
    </div>
  );
});

function CountCell({ label, mode, text: shown, was, value, isAdd, pledged, moved, focused, grabFocus, onFocus, onSet, onKeyDown }: {
  label: string;
  mode: EditMode;
  /** What the input shows when you aren't typing (`cellText`). */
  text: string;
  was: number;
  value: number;
  /** The cell stages copies to add (not a set count). */
  isAdd: boolean;
  pledged: number;
  /** The collection changed under this cell: recheck it (Enter keeps your count). */
  moved: boolean;
  focused: boolean;
  grabFocus: () => boolean;
  onFocus: () => void;
  onSet: (qty: number | null) => void;
  onKeyDown: (e: KeyboardEvent<HTMLInputElement>) => void;
}) {
  const ref = useRef<HTMLInputElement | null>(null);
  const [text, setText] = useState(shown);
  const [bad, setBad] = useState(false);
  const active = useRef(false);

  // Follow the draft (discard, save, Esc, a mode switch) unless you're mid-typing.
  useEffect(() => {
    if (!active.current) setText(shown);
  }, [shown]);
  useEffect(() => {
    // Only keyboard navigation moves focus here; a remount never steals it.
    if (focused && document.activeElement !== ref.current && grabFocus()) {
      ref.current?.focus({ preventScroll: true });
      ref.current?.select();
    }
  }, [focused, grabFocus]);

  const delta = value - was;
  const low = value < pledged;
  const adding = mode === 'add';
  // Add mode: "+n" for copies to add, "= n" for a cell set to a count in Modify mode.
  const badge = moved ? `now ${was}` : adding && delta !== 0 && !isAdd ? `= ${value}` : delta > 0 ? `+${delta}` : delta < 0 ? `−${-delta}` : '';
  const tone = moved || delta > 0 || (adding && !isAdd) ? 'text-accent-ink' : 'text-danger';
  return (
    <span className="flex items-center justify-end gap-1.5">
      <span className={`min-w-6 whitespace-nowrap text-right text-2xs tabular voice-semi ${tone}`} aria-hidden={!badge}>
        {badge}
      </span>
      <CountInput
        ref={ref}
        state={bad || low ? 'invalid' : moved ? 'moved' : 'ok'}
        changed={delta !== 0}
        aria-label={label}
        aria-invalid={bad || low || undefined}
        aria-description={moved ? `Changed to ${was} since you started editing counts` : undefined}
        placeholder={adding ? '+0' : undefined}
        title={
          moved ? `Your collection now has ${was} — retype the count, or press Enter to keep ${value}`
          : pledged ? `You own ${was} · ${pledged} in built decks — break those down to count fewer`
          : adding ? `You own ${was}`
          : undefined
        }
        value={text}
        onFocus={(e) => {
          active.current = true;
          e.currentTarget.select();
          onFocus();
        }}
        onBlur={() => {
          active.current = false;
          setBad(false);
          setText(shown);
        }}
        onChange={(e) => {
          const t = e.target.value;
          setText(t);
          const n = parseCount(t);
          setBad(n === 'invalid');
          if (n !== 'invalid') onSet(n);
        }}
        onKeyDown={(e) => {
          if (e.key === 'Escape') setText(adding ? '' : String(was));
          onKeyDown(e);
        }}
      />
    </span>
  );
}

/** Discard (confirmed) + the one commit: "Review N changes…" (adds only: "Review N copies to add…"), which opens
 *  the review dialog — nothing is written until Approve there. */
export function ChecklistActions({ checklist: c }: { checklist: Checklist }) {
  const [confirm, setConfirm] = useState(false);
  const [review, setReview] = useState(false);
  const low = c.summary.belowPledged;
  const n = c.summary.cells;
  const adds = c.summary.addsOnly;
  const copies = c.summary.added;
  const commit = adds ? `Review ${fmtInt(copies)} ${copies === 1 ? 'copy' : 'copies'} to add…` : n ? `Review ${fmtInt(n)} ${n === 1 ? 'change' : 'changes'}…` : 'Review changes…';
  const thrown = adds ? `${fmtInt(copies)} ${copies === 1 ? 'copy' : 'copies'}` : `${fmtInt(n)} ${n === 1 ? 'count' : 'counts'}`;
  return (
    <>
      <Button tone="paper" disabled={!c.dirty || c.saving} onClick={() => setConfirm(true)}>Discard</Button>
      <Button
        emphasis="primary"
        disabled={!c.dirty || c.saving || low.length > 0 || c.summary.moved > 0}
        title={c.summary.moved ? 'Recheck the flagged counts first' : low.length ? `${low[0].name} can’t go below the ${low[0].min} in built decks` : undefined}
        onClick={() => setReview(true)}
      >
        {c.saving ? 'Saving…' : commit}
      </Button>
      <ReviewChanges open={review && c.dirty} onOpenChange={setReview} checklist={c} />
      <ConfirmDialog open={confirm} onOpenChange={setConfirm} title={`Discard ${thrown}?`} confirmLabel={adds ? 'Discard copies' : 'Discard counts'} onConfirm={async () => c.discard()}>
        <p>{adds ? 'Your collection stays as it was. The copies you staged are thrown away.' : 'Your collection stays as it was. The counts you typed are thrown away.'}</p>
      </ConfirmDialog>
    </>
  );
}

/** Save errors (stale counts, pledged copies) and the below-pledged hint, above the table. */
export function ChecklistNotes({ checklist: c }: { checklist: Checklist }) {
  const low = c.summary.belowPledged;
  const moved = c.summary.moved;
  const unsynced = c.syncError !== null && c.summary.cells > 0;
  if (!c.error && !low.length && !moved && !unsynced) return null;
  return (
    <div className="mx-sheet mb-2 flex flex-col gap-1 text-sm">
      {c.error && <p role="alert" className="text-danger">Couldn’t save: {c.error}</p>}
      {moved > 0 && (
        <p role="status" className="flex flex-wrap items-center gap-x-3 gap-y-1 text-ink">
          <span>
            {fmtInt(moved)} {moved === 1 ? 'count changed' : 'counts changed'} in your collection since you started editing counts. Each flagged cell shows the new number — retype it, or press Enter to keep yours.
          </span>
          <Button tone="paper" emphasis="nav" onClick={() => c.confirm()}>Keep all my counts</Button>
        </p>
      )}
      {unsynced && (
        <p role="status" className="text-ink-muted">
          {c.syncError
            ? `Your draft couldn’t be saved to your account: ${c.syncError.replace(/\.?$/, '.')} It’s kept in this browser.`
            : 'Your draft isn’t saved to your account yet — it’s kept in this browser and will sync when the connection is back.'}
        </p>
      )}
      {low.length > 0 && (
        <p className="text-danger">
          {low[0].name} has {low[0].min} {low[0].min === 1 ? 'copy' : 'copies'} in built decks — break {low[0].min === 1 ? 'it' : 'them'} down before setting fewer{low.length > 1 ? ` (and ${low.length - 1} more)` : ''}.
        </p>
      )}
    </div>
  );
}

/** Asks before leaving Collection with unsaved counts (your draft is kept either way). */
export function ChecklistLeaveGuard({ checklist: c }: { checklist: Checklist }) {
  const b = c.blocker;
  return (
    <ConfirmDialog
      open={b.status === 'blocked'}
      onOpenChange={(o) => !o && b.reset?.()}
      title="Leave with unsaved counts?"
      confirmLabel="Leave"
      onConfirm={async () => b.proceed?.()}
    >
      <p>{fmtInt(c.summary.cells)} {c.summary.cells === 1 ? 'count isn’t' : 'counts aren’t'} saved yet. They’re kept as your draft — come back to Collection to save or discard them.</p>
    </ConfirmDialog>
  );
}
