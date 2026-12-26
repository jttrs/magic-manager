import { defaultRangeExtractor, useVirtualizer, type Range } from '@tanstack/react-virtual';
import { useCallback, useMemo, useRef } from 'react';
import { useRovingFocus } from '../../app/useRovingFocus';
import { ListRow } from '../../components/controls/ListRow';
import { EmptyNote } from '../../components/States';
import type { RecipeOut } from '../../core/api';
import { coverage, readiness, SOURCE_LABEL, ownershipLabel, type DeckGroup } from '../../core/decks';
import { fmtCount, fmtInt, fmtUsd } from '../../core/format';
import { GroupHead } from '../../components/GroupHead';

const crop = (url: string) => url.replace('/normal/', '/art_crop/');

type Item = { type: 'head'; g: DeckGroup } | { type: 'row'; r: RecipeOut };

/** Every recipe as ruled rows under group heads — virtualized (the catalog runs to ~1,300 rows),
 *  the current group head pinned. One tab stop for the list (↑/↓, Home/End, Enter opens). */
export function RecipeList({ groups, total, active, threshold, onPick }: { groups: DeckGroup[]; total: number; active?: string; threshold: number; onPick: (key: string) => void }) {
  const items = useMemo<Item[]>(() => groups.flatMap((g) => [{ type: 'head', g } as Item, ...g.decks.map((r) => ({ type: 'row', r }) as Item)]), [groups]);
  const heads = useMemo(() => items.flatMap((it, i) => (it.type === 'head' ? [i] : [])), [items]);
  const keys = useMemo(() => items.flatMap((it) => (it.type === 'row' ? [it.r.key] : [])), [items]);
  const index = useMemo(() => new Map(items.flatMap((it, i) => (it.type === 'row' ? [[it.r.key, i] as const] : []))), [items]);
  const activeKey = active && index.has(active) ? active : groups.flatMap((g) => g.decks).find((r) => active && r.slugs.includes(active))?.key;

  const scrollRef = useRef<HTMLElement | null>(null);
  const stickyRef = useRef(0);
  const virtRef = useRef<{ scrollToIndex: (i: number, o: { align: 'auto' }) => void } | null>(null);
  const reveal = useCallback((key: string) => {
    const i = index.get(key);
    if (i != null) virtRef.current?.scrollToIndex(i, { align: 'auto' });
  }, [index]);
  const { navRef, tabKey, setFocusKey, onKeyDown } = useRovingFocus(keys, activeKey, 'data-recipe', reveal);
  // The roving tab stop is always rendered, so Tab can enter the list and a focused row
  // never unmounts while scrolled away.
  const tabIndex = tabKey ? index.get(tabKey) : undefined;
  const rangeExtractor = useCallback(
    (range: Range) => {
      stickyRef.current = [...heads].reverse().find((i) => range.startIndex >= i) ?? 0;
      const keep = [stickyRef.current, ...defaultRangeExtractor(range)];
      if (tabIndex != null) keep.push(tabIndex);
      return [...new Set(keep)].sort((a, b) => a - b);
    },
    [heads, tabIndex],
  );
  const estimate = (i: number) => (items[i]?.type === 'head' ? 36 : 57);
  const virt = useVirtualizer({
    count: items.length,
    getScrollElement: () => scrollRef.current,
    estimateSize: estimate,
    // A deep link opens with its recipe in view (a little below the top).
    initialOffset: () => {
      const at = activeKey ? index.get(activeKey) : undefined;
      if (!at) return 0;
      let y = 0;
      for (let i = 0; i < at; i++) y += estimate(i);
      return Math.max(0, y - 120);
    },
    overscan: 12,
    rangeExtractor,
    getItemKey: (i) => (items[i].type === 'head' ? `h:${(items[i] as { g: DeckGroup }).g.key}` : (items[i] as { r: RecipeOut }).r.key),
  });
  virtRef.current = virt;
  const setRefs = useCallback((el: HTMLElement | null) => {
    scrollRef.current = el;
    (navRef as { current: HTMLElement | null }).current = el;
  }, [navRef]);

  if (!total) return <EmptyNote title="No recipes match">Clear the search, show more of what you own, or pick more kinds, deck types or sets.</EmptyNote>;
  return (
    <nav ref={setRefs} aria-label="Deck recipes" onKeyDown={onKeyDown} className="h-full min-h-0 overflow-y-auto overscroll-contain px-4 pb-6 [scrollbar-gutter:stable]">
      <div className="relative w-full" style={{ height: virt.getTotalSize() }}>
        {virt.getVirtualItems().map((vi) => {
          const it = items[vi.index];
          const sticky = it.type === 'head' && stickyRef.current === vi.index;
          return (
            <div
              key={vi.key}
              data-index={vi.index}
              ref={virt.measureElement}
              className={sticky ? 'sticky top-0 z-10' : 'absolute inset-x-0 top-0'}
              style={sticky ? undefined : { transform: `translateY(${vi.start}px)` }}
            >
              {it.type === 'head' ? (
                <GroupHead sticky={false} label={it.g.label} meta={`${fmtCount(it.g.decks.length, 'recipe')}${it.g.ready ? ` · ${fmtInt(it.g.ready)} ready` : ''}`} />
              ) : (
                <RecipeRow r={it.r} threshold={threshold} active={it.r.key === activeKey} tabbable={it.r.key === tabKey} onFocus={() => setFocusKey(it.r.key)} onPick={() => onPick(it.r.key)} />
              )}
            </div>
          );
        })}
      </div>
    </nav>
  );
}

/** Where the recipe comes from, printed like a guide's product code: hairline, no fill, never amber. */
export function SourceMark({ origin }: { origin: RecipeOut['origin'] }) {
  return (
    <span className="shrink-0 rounded-xs border border-rule px-1 text-2xs leading-[1.15rem] voice-condensed font-medium uppercase tracking-caps-wide text-ink-muted">
      {SOURCE_LABEL[origin]}
    </span>
  );
}

/** What you own of it: built copies in accent ink, loose / not built in ink, not owned muted. */
function OwnMark({ r }: { r: Pick<RecipeOut, 'ownership' | 'built' | 'loose' | 'origin'> }) {
  const tone = r.ownership === 'built' ? 'text-accent-ink' : r.ownership === 'loose' ? 'text-ink' : 'text-ink-muted';
  return <span className={`shrink-0 text-xs voice-condensed uppercase tracking-caps ${tone}`}>{ownershipLabel(r)}</span>;
}

function RecipeRow({ r, threshold, active, tabbable, onFocus, onPick }: { r: RecipeOut; threshold: number; active: boolean; tabbable: boolean; onFocus: () => void; onPick: () => void }) {
  const cover = coverage(r, threshold);
  const unowned = r.ownership === 'none';
  return (
    <ListRow
      data-recipe={r.key}
      tabIndex={tabbable ? 0 : -1}
      onFocus={onFocus}
      onClick={onPick}
      active={active}
      className="py-2"
    >
      {r.image_uri ? (
        <img src={crop(r.image_uri)} alt="" loading="lazy" decoding="async" className={`size-10 shrink-0 rounded-xs object-cover ${unowned ? 'opacity-55 grayscale' : ''}`} />
      ) : (
        <span aria-hidden className="size-10 shrink-0 rounded-xs border border-rule bg-paper-sunk" />
      )}
      <span className="flex min-w-0 flex-1 flex-col">
        <span className="flex min-w-0 items-baseline gap-3">
          <span className={`min-w-0 flex-1 truncate text-md voice-semi font-medium ${unowned ? 'text-ink-muted' : 'text-ink'}`}>{r.name}</span>
          <span className="shrink-0 text-xs tabular">
            {r.read ? <span className="text-ink">{fmtUsd(r.value_usd)}</span> : <span className="text-ink-muted" title="Open it to read its card list">not read</span>}
          </span>
        </span>
        {/* The facts (w-0, growing) give way first; the coverage drops to its own line when the marks leave it no room. */}
        <span className="flex min-w-0 flex-wrap items-baseline gap-x-3">
          <span className="flex min-w-0 grow flex-wrap items-baseline gap-x-1.5">
            <SourceMark origin={r.origin} />
            <OwnMark r={r} />
            <span className="w-0 min-w-0 grow truncate text-xs tabular text-ink-muted">
              {[r.deck_type, r.set_code?.toUpperCase(), r.released?.slice(0, 4)].filter(Boolean).join(' · ')}
            </span>
          </span>
          {cover && <span className={`ml-auto shrink-0 text-xs tabular ${readiness(r, threshold) === 'far' ? 'text-ink-muted' : 'voice-semi text-accent-ink'}`}>{cover}</span>}
        </span>
      </span>
    </ListRow>
  );
}
