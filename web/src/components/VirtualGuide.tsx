import { useVirtualizer } from '@tanstack/react-virtual';
import { useCallback, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Chevron } from './icons/Chevron';
import { Pressable } from './controls/Pressable';
import type { GuideCard, GuideGroup } from '../core/guideCard';
import { CardRow } from './CardRow';
import { CardInspector } from './CardInspector';
import { useInspector } from '../app/useInspector';
import { CardTile } from './CardTile';
import type { Tally } from './TallyControls';

type Density = 'grid' | 'list';

export type GuideSection = GuideGroup & {
  level?: 1 | 2;
  /** Shown right after the label (e.g. a progress meter or a set name). */
  detail?: ReactNode;
  /** Right-aligned facts; defaults to the card count. */
  meta?: ReactNode;
  /** Plain-text noun for jump buttons, e.g. "set family" (default "section"). */
  noun?: string;
};

type Head = { kind: 'head'; key: string; section: GuideSection; level: 1 | 2; collapsed: boolean };
type VRow = Head | { kind: 'cards'; key: string; items: GuideCard[] };

type Props = {
  sections: GuideSection[];
  density: Density;
  selected: ReadonlySet<string>;
  onToggle: (key: string) => void;
  barLabels?: [string, string];
  /** Accessible name for the scroll region. */
  label: string;
  minCardWidth?: number;
  /** Rendered after the last row, inside the scroll region (e.g. a "Load more" button). */
  footer?: ReactNode;
  /** Collection: add buttons on every card (see TallyControls); other views pass nothing. */
  tally?: Tally;
};

const GAP = 12;

/** A card's pending copies as primitives, so a memoized tile re-renders only when its own numbers change. */
const pendingOf = (tally: Tally | undefined, card: GuideCard) => {
  const p = tally?.pending(card);
  return p ? { pendingNf: p.nonfoil, pendingFo: p.foil } : {};
};

/** One virtualized scroll region for any grouped card list, in grid or list view. */
export function VirtualGuide({ sections, density, selected, onToggle, barLabels, label, minCardWidth = 120, footer, tally }: Props) {
  const scrollRef = useRef<HTMLDivElement | null>(null);
  // Track the element in state too, so the width observer re-attaches whenever
  // the scroll region remounts (otherwise the grid can stick at one column).
  const [regionEl, setRegionEl] = useState<HTMLDivElement | null>(null);
  const setRegion = useCallback((el: HTMLDivElement | null) => {
    scrollRef.current = el;
    setRegionEl(el);
  }, []);
  const [width, setWidth] = useState(0);

  useLayoutEffect(() => {
    if (!regionEl) return;
    setWidth(regionEl.getBoundingClientRect().width);
    const ro = new ResizeObserver(([e]) => setWidth(e.contentRect.width));
    ro.observe(regionEl);
    return () => ro.disconnect();
  }, [regionEl]);

  const columns = density === 'list' ? 1 : Math.max(1, Math.floor((width + GAP) / (minCardWidth + GAP)));
  const [collapsed, setCollapsed] = useState<ReadonlySet<string>>(() => new Set());
  const toggleSection = (key: string) =>
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (!next.delete(key)) next.add(key);
      return next;
    });

  // A collapsed level-1 section hides every level-2 section under it.
  const rows = useMemo<VRow[]>(() => {
    const out: VRow[] = [];
    let parentClosed = false;
    for (const s of sections) {
      const level = s.level ?? 2;
      if (level === 1) parentClosed = false;
      else if (parentClosed) continue;
      const closed = collapsed.has(s.key);
      out.push({ kind: 'head', key: `h:${s.key}`, section: s, level, collapsed: closed });
      if (level === 1) parentClosed = closed;
      if (closed) continue;
      for (let i = 0; i < s.items.length; i += columns) {
        out.push({ kind: 'cards', key: `c:${s.key}:${i}`, items: s.items.slice(i, i + columns) });
      }
    }
    return out;
  }, [sections, columns, collapsed]);

  const cardH = width ? ((width - GAP * (columns - 1)) / columns) * (680 / 488) + 52 : 220;
  const virt = useVirtualizer({
    count: rows.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: (i) => {
      const r = rows[i];
      return r.kind === 'head' ? (r.level === 1 ? 72 : 38) : density === 'list' ? 33 : cardH + GAP;
    },
    getItemKey: (i) => rows[i].key,
    // Keep ~a screen of rows mounted either side so short scroll-backs never remount.
    overscan: density === 'list' ? 24 : 6,
  });

  // The cards the inspector steps through: what the sheet shows, so not those under a collapsed section.
  const visibleCards = useMemo(() => {
    const out: GuideCard[] = [];
    let parentClosed = false;
    for (const s of sections) {
      const level = s.level ?? 2;
      if (level === 1) parentClosed = false;
      else if (parentClosed) continue;
      const closed = collapsed.has(s.key);
      if (level === 1) parentClosed = closed;
      if (!closed) out.push(...s.items);
    }
    return out;
  }, [sections, collapsed]);
  const scrollToCard = useCallback((c: GuideCard) => {
    const i = rows.findIndex((r) => r.kind === 'cards' && r.items.some((x) => x.key === c.key));
    if (i >= 0) virt.scrollToIndex(i, { align: 'auto' });
  }, [rows, virt]);
  const { inspecting, open: inspect, close: closeInspector, nav } = useInspector(visibleCards, scrollToCard);

  /** Scroll to the previous/next head of the same level, then focus its toggle. */
  const jump = (from: number, dir: 1 | -1) => {
    const level = (rows[from] as Head).level;
    for (let i = from + dir; i >= 0 && i < rows.length; i += dir) {
      const r = rows[i];
      if (r.kind === 'head' && r.level === level) {
        virt.scrollToIndex(i, { align: 'start' });
        window.setTimeout(() => scrollRef.current?.querySelector<HTMLButtonElement>(`[data-head="${CSS.escape(r.key)}"] button[aria-expanded]`)?.focus({ preventScroll: true }), 80);
        return;
      }
    }
  };
  const neighbor = (from: number, dir: 1 | -1) => {
    const level = (rows[from] as Head).level;
    for (let i = from + dir; i >= 0 && i < rows.length; i += dir) {
      const r = rows[i];
      if (r.kind === 'head' && r.level === level) return true;
    }
    return false;
  };

  return (
    <>
    <CardInspector card={inspecting} onClose={closeInspector} nav={nav} />
    <div ref={setRegion} role="region" aria-label={label} tabIndex={0} className="@container h-full min-h-0 overflow-y-auto overscroll-contain px-sheet pb-6 focus-visible:outline-offset-[-2px]">
      <div className="relative w-full" style={{ height: virt.getTotalSize() }}>
        {virt.getVirtualItems().map((vi) => {
          const row = rows[vi.index];
          return (
            <div
              key={vi.key}
              data-index={vi.index}
              ref={virt.measureElement}
              className="absolute left-0 top-0 w-full"
              style={{ transform: `translateY(${vi.start}px)` }}
            >
              {row.kind === 'head' ? (
                <SectionHead
                  row={row}
                  first={vi.index === 0}
                  onToggle={() => toggleSection(row.section.key)}
                  onPrev={neighbor(vi.index, -1) ? () => jump(vi.index, -1) : undefined}
                  onNext={neighbor(vi.index, 1) ? () => jump(vi.index, 1) : undefined}
                />
              ) : density === 'list' ? (
                row.items.map((c) => <CardRow key={c.key} card={c} selected={selected.has(c.key)} onToggle={onToggle} onInspect={inspect} barLabels={barLabels} tally={tally} {...pendingOf(tally, c)} />)
              ) : (
                <div className="grid pb-3" style={{ gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))`, columnGap: GAP }}>
                  {row.items.map((c) => (
                    <CardTile key={c.key} card={c} selected={selected.has(c.key)} onToggle={onToggle} onInspect={inspect} barLabels={barLabels} tally={tally} {...pendingOf(tally, c)} />
                  ))}
                </div>
              )}
            </div>
          );
        })}
      </div>
      {footer}
    </div>
    </>
  );
}

function SectionHead({ row, first = false, onToggle, onPrev, onNext }: { row: Head; first?: boolean; onToggle: () => void; onPrev?: () => void; onNext?: () => void }) {
  const { section: s, level, collapsed } = row;
  const top = level === 1;
  const H = top ? 'h2' : 'h3';
  const noun = s.noun ?? 'section';
  return (
    <div
      data-head={row.key}
      className={
        top
          ? `flex flex-wrap items-end gap-x-4 gap-y-1 border-b-2 border-rule-strong pb-1.5 text-ink ${first ? 'pt-1' : 'pt-6'}`
          : 'flex items-center gap-x-3 border-b border-rule pb-1 pt-3 text-ink-muted'
      }
    >
      <div className="min-w-0">
        <H className="m-0">
          <Pressable
            aria-expanded={!collapsed}
            onClick={onToggle}
            className={`group flex items-center gap-1.5 ${top ? 'text-2xl voice-condensed font-bold uppercase leading-none' : 'text-sm voice-condensed font-medium uppercase tracking-caps hover:text-ink'}`}
          >
            <Chevron dir={collapsed ? 'right' : 'down'} className={`shrink-0 text-ink-muted transition-transform group-hover:text-ink ${top ? 'size-5' : 'size-icon-sm'}`} />
            {s.label}
          </Pressable>
        </H>
      </div>
      {s.detail}
      <span className={`ml-auto tabular ${top ? 'text-sm text-ink-muted' : 'text-sm'}`}>{s.meta ?? s.items.length}</span>
      <span className="flex shrink-0 items-center text-ink-muted">
        <JumpButton dir="up" label={`Previous ${noun}`} onClick={onPrev} />
        <JumpButton dir="down" label={`Next ${noun}`} onClick={onNext} />
      </span>
    </div>
  );
}

function JumpButton({ dir, label, onClick }: { dir: 'up' | 'down'; label: string; onClick?: () => void }) {
  return (
    <Pressable
      aria-label={label}
      title={label}
      disabled={!onClick}
      onClick={onClick}
      className="touch-hit grid size-7 place-items-center rounded-sm hover:bg-paper-sunk hover:text-ink disabled:cursor-default disabled:opacity-30 disabled:hover:bg-transparent"
    >
      <Chevron dir={dir} className="size-icon-sm" />
    </Pressable>
  );
}
