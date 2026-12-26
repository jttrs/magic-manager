import { useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useDeferredValue, useMemo, type ReactNode } from 'react';
import { commanderCardsQuery } from '../../app/queries';
import { InfoTip } from '../../components/InfoTip';
import { MultiSelect } from '../../components/MultiSelect';
import { ChipToggles, Segmented } from '../../components/Sidebar';
import { EmptyNote, ErrorNote, GridSkeleton } from '../../components/States';
import { VirtualGuide } from '../../components/VirtualGuide';
import { commanderSections, FIRST_CARDS, PICKED_CARDS, RELATIONS } from '../../core/commanderCards';
import type { GuideCard } from '../../core/guideCard';
import type { CompareSearch, RankOwn } from '../../core/search';

type Args = {
  /** The commander as the catalog names it (what was typed may differ). */
  name: string;
  search: CompareSearch;
  set: (patch: Partial<CompareSearch>) => void;
  active: boolean;
  /** The card itself has been read (or failed to), so `name` is settled. */
  ready: boolean;
  retry: () => void;
  selected: ReadonlySet<string>;
  toggle: (key: string) => void;
};

/** Explore, As commander, Cards from Rules text: the rail filters, the sheet and the cards on it. */
export function useCommanderCards({ name, search, set, active, ready, retry, selected, toggle }: Args): { filters: ReactNode; sectionFilter: ReactNode; body: ReactNode; cards: GuideCard[] } {
  const q = useDeferredValue(search.q.trim());
  const ask = { name, skip: search.skip, own: search.fits, q };
  const res = useQuery({ ...commanderCardsQuery({ ...ask, only: search.only, limit: search.only.length ? PICKED_CARDS : FIRST_CARDS }), enabled: active && ready });
  // Every section, so the picker still offers the others once some are picked.
  const all = useQuery({ ...commanderCardsQuery({ ...ask, only: [], limit: FIRST_CARDS }), enabled: active && ready });
  const d = res.data;
  const sections = useMemo(() => (active && d ? commanderSections(d) : []), [active, d]);
  const cards = useMemo(() => sections.flatMap((s) => s.items), [sections]);

  const functions = d?.functions ?? [];
  const relation = Object.fromEntries(RELATIONS.map((r) => [r.id, r.label]));
  const filters = (
    <>
      {functions.length > 1 && (
        <ChipToggles
          label="What this commander does"
          showLabel
          value={functions.filter((f) => !search.skip.includes(f.id)).map((f) => f.id)}
          // At least one stays on: with none there is nothing to look for.
          onChange={(on) => on.length && set({ skip: functions.filter((f) => !on.includes(f.id)).map((f) => f.id), only: [] })}
          options={functions.map((f) => ({ value: f.id, label: f.label }))}
        />
      )}
      <Segmented<RankOwn>
        label="Ownership"
        showLabel
        value={search.fits}
        onChange={(fits) => set({ fits })}
        options={[{ value: 'all', label: 'All' }, { value: 'owned', label: 'You own' }, { value: 'unused', label: 'Unused' }]}
      />
    </>
  );
  const sectionFilter = (
    <MultiSelect
      label="Functions"
      noun="functions"
      keepOrder
      loading={all.isPending}
      labelExtra={<InfoTip label="What does picking functions do?">Shows only those sections, with up to {PICKED_CARDS} cards each instead of {FIRST_CARDS}.</InfoTip>}
      value={search.only}
      onChange={(only) => set({ only })}
      options={(all.data?.sections ?? []).map((s) => ({ value: s.id, label: s.label, count: s.total, group: relation[s.relation] }))}
    />
  );

  let body: ReactNode;
  if (res.isPending) body = <GridSkeleton label="Finding cards that suit it…" />;
  else if (res.isError) body = <ErrorNote error={res.error} onRetry={() => { retry(); void res.refetch(); }} />;
  else if (!res.data.synced) {
    body = <EmptyNote title="No card functions stored yet">Run <Link to="/jobs" className="text-ink underline">Sync card functions</Link>, then come back.</EmptyNote>;
  } else if (!functions.length) {
    body = <EmptyNote title="No known function for this card">Its rules text does nothing the function list covers yet. Choose Cards from: Decks to see what people play with it.</EmptyNote>;
  } else {
    body = (
      <div className="flex h-full min-h-0 flex-col">
        <p className="mx-sheet my-2 text-sm leading-relaxed text-ink-muted">
          {res.data.rule}. A card that does several things is listed under each.
        </p>
        <div className="min-h-0 flex-1">
          {sections.length
            ? <VirtualGuide sections={sections} density={search.view} selected={selected} onToggle={toggle} label={`Cards that suit ${res.data.name}`} />
            : <EmptyNote title="Nothing matches">Clear the name filter, or widen the functions or ownership.</EmptyNote>}
        </div>
      </div>
    );
  }
  return { filters, sectionFilter, body, cards };
}
