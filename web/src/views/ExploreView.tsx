import { useQuery } from '@tanstack/react-query';
import { getRouteApi, Link, useNavigate } from '@tanstack/react-router';
import { useMemo, useState, type ComponentType, type ReactNode, type SVGProps } from 'react';
import { compareQuery, exploreCardQuery } from '../app/queries';
import { useSelection } from '../app/selection';
import { ViewLayout } from '../components/AppShell';
import { Button } from '../components/Button';
import { Pressable } from '../components/controls/Pressable';
import { useInspect } from '../app/inspect';
import { CommanderPicker, type PickedCard } from '../components/CommanderPicker';
import { GuideColumns, type Column } from '../components/GuideColumns';
import { InfoTip } from '../components/InfoTip';
import { MultiSelect } from '../components/MultiSelect';
import { ChipToggles, Segmented, SideSection, TextField } from '../components/Sidebar';
import { GroupControl, SortControl, ViewToggle } from '../components/ArrangeControls';
import { EmptyNote, ErrorNote, GridSkeleton, GuideSheet } from '../components/States';
import { CardCombos } from '../components/Combos';
import { ComboMark, EdhrecMark, ScryfallMark } from '../components/icons/marks';
import { VirtualGuide, type GuideSection } from '../components/VirtualGuide';
import type { CardExploreOut, CardProfileOut, CompareOut, OracleTagOut } from '../core/api';
import { bucketCards, COMPARE_SORT, COMPARE_SORT_PRESETS, matches, tagCounts, tagLabel } from '../core/compare';
import { coplayGroups, deckShare, pairedSections, profileCard, profileSections, resolveRole, roleTags } from '../core/explore';
import { fmtInt, fmtUsd } from '../core/format';
import { exportLines, fromCompare, type GuideCard } from '../core/guideCard';
import { compareSections, hasFunctionData } from '../core/groupBy';
import { BUCKETS, type Bucket, type CardSource, type CompareSearch, type GroupBy, type Role, COMPARE_SORT_DEFAULT } from '../core/search';
import { decodeSort, encodeSort, sortBy } from '../core/sort';
import { exploreMode } from '../core/rankings';
import { useCommanderCards } from './explore/CommanderCards';
import { ExploreTabs } from './explore/ExploreTabs';
import { CardSurfer } from './explore/surf/CardSurfer';
import { EdhrecHealth } from '../components/EdhrecHealth';

const COMMANDER_HEALTH = ['edhrec-commander/edhrec'];
const CARD_HEALTH = ['edhrec-card/edhrec'];
import { RankingsExplore } from './explore/RankingsExplore';
import { EarmarkedExplore } from './explore/EarmarkedExplore';

const route = getRouteApi('/explore');
const cleanName = (n: string) => n.replace(/\s*\((?:Commander|Partner|Card)\)\s*$/i, '');
const shortName = (n: string) => cleanName(n).split(',')[0].split(' // ')[0];

/** Explore: a card in the role you choose — leading a deck (commander) or one of
 *  the 99 (card) — from EDHREC's community data joined to what you own; add a
 *  second card to compare, in the same role. */
export function ExploreView() {
  const search = route.useSearch();
  const navigate = useNavigate({ from: '/explore' });
  const set = (patch: Partial<CompareSearch>) => navigate({ search: (s) => ({ ...s, ...patch }), replace: true });
  const { selected, toggle, clear } = useSelection('explore');
  // Eligibility of the card just picked from the suggestions, so the commander
  // request can start alongside the card profile instead of after it.
  const [picked, setPicked] = useState<PickedCard | null>(null);

  const mode = exploreMode(search.mode, search.a, search.surf);
  const tabs = <ExploreTabs mode={mode} />;
  const cards = useQuery({ ...exploreCardQuery(search.a, search.b), enabled: Boolean(search.a) && mode === 'card' });
  const prof = cards.data;
  const hint = !search.b && picked && picked.name === search.a ? picked.commander_eligible : undefined;
  const canLead = prof ? prof.a.commander_eligible && (!prof.b || prof.b.commander_eligible) : hint;
  // A Rules text link means the commander role, also when EDHREC can't say whether the card leads.
  const chosen = search.role ?? (search.by === 'text' && !search.b ? 'commander' : undefined);
  const role = resolveRole(chosen, canLead, Boolean(search.a) && mode === 'card' && cards.isPending);
  // A commander's cards by its rules text (one card only; comparing stays on what decks run).
  const byText = search.by === 'text' && !search.b && mode === 'card' && role === 'commander' && canLead !== false;
  const text = useCommanderCards({ name: prof?.a.name ?? search.a ?? '', search, set, active: byText, ready: !cards.isPending, retry: () => { if (cards.isError) void cards.refetch(); }, selected, toggle });
  const cmd = useQuery({ ...compareQuery(search.a, search.b), enabled: Boolean(search.a) && mode === 'card' && role === 'commander' && canLead !== false && !byText });

  const names = {
    a: prof ? shortName(prof.a.name) : search.a ? shortName(search.a) : 'A',
    b: prof?.b ? shortName(prof.b.name) : search.b ? shortName(search.b) : 'B',
  };
  const comparing = Boolean(search.b);

  // ---- commander role: recommended cards (today's compare, or one commander) ----
  const rules = useMemo(() => decodeSort(search.sort, COMPARE_SORT), [search.sort]);
  const cmdView = useMemo(() => (cmd.data && role === 'commander' ? buildCommander(cmd.data, search, rules) : null), [cmd.data, role, search, rules]);
  const plateCards = useMemo(() => (prof ? [prof.a, ...(prof.b ? [prof.b] : [])].map(profileCard) : []), [prof]);
  const openCard = useInspect();
  const inspect = (c: GuideCard) => openCard(c, { list: plateCards });
  const cardGroups = useMemo(() => (prof ? coplayGroups(prof) : []), [prof]);
  const cardTags = useMemo(() => roleTags(search.tags, cardGroups.map(([g]) => g)), [search.tags, cardGroups]);

  // ---- card role: commanders that run it, played alongside, similar ----
  const cardView = useMemo(() => {
    if (!prof || role !== 'card') return null;
    if (!prof.b) return { single: withTotals(profileSections(prof.a, search.q, cardTags)) };
    return {
      cols: {
        a_only: pairedSections(prof, 'a_only', search.q, cardTags) as GuideSection[],
        both: pairedSections(prof, 'both', search.q, cardTags) as GuideSection[],
        b_only: pairedSections(prof, 'b_only', search.q, cardTags) as GuideSection[],
      },
    };
  }, [prof, role, search.q, cardTags]);

  const byKey = useMemo(() => {
    const m = new Map<string, GuideCard>();
    const all = [...text.cards, ...(cmdView?.all ?? []), ...(cardView?.single ?? []).flatMap((s) => s.items), ...Object.values(cardView?.cols ?? {}).flat().flatMap((s) => s.items)];
    for (const c of all) m.set(c.key, c);
    return m;
  }, [cmdView, cardView, text.cards]);
  const marked = [...selected].map((k) => byKey.get(k)).filter((c) => c != null);

  const titles: Record<Bucket, string> = { a_only: `${names.a} only`, both: 'Both', b_only: `${names.b} only` };
  const columns = (sectionsOf: (b: Bucket) => GuideSection[], count: (b: Bucket) => number, metric: string): Column[] =>
    BUCKETS.map((b) => ({
      id: b,
      title: titles[b],
      count: count(b),
      legend: b === 'both' ? <BarLegend a={names.a} b={names.b} metric={metric} /> : undefined,
      body: <VirtualGuide sections={sectionsOf(b)} density={search.view} selected={selected} onToggle={toggle} barLabels={[names.a, names.b]} label={`${titles[b]} cards`} />,
    }));

  const sidebar = (
    <>
      <SideSection title="Cards" quiet>
        <div className="flex flex-col gap-3">
          <CommanderPicker scope="any" name="card-a" label="Card" value={search.a} onCommit={(a, p) => { setPicked(p ?? null); set({ a, skip: [], only: [] }); }} />
          <CommanderPicker scope="any" name="card-b" label="Compare with" placeholder="Add a second card…" value={search.b} onCommit={(b) => set({ b })} />
          {search.b && (
            <Button emphasis="link" onClick={() => set({ b: undefined })} className="self-start text-sm">
              Stop comparing
            </Button>
          )}
        </div>
      </SideSection>
      <SideSection title="Find" quiet>
        <TextField name="q" label="Card name" value={search.q} placeholder="e.g. Sol Ring…" onChange={(q) => set({ q })} />
        {byText && text.sectionFilter}
        {!byText && role === 'commander' && cmdView && cmdView.tags.length > 0 && (
          <MultiSelect label="EDHREC lists" noun="lists" value={cmdView.activeTags} onChange={(tags) => set({ tags })} options={cmdView.tags.map(([t, n]) => ({ value: t, label: tagLabel(t), count: n }))} />
        )}
        {role === 'card' && prof && (
          <MultiSelect label="Played alongside · card types" noun="card types" searchable={false} keepOrder value={cardTags} onChange={(tags) => set({ tags })} options={cardGroups.map(([g, n]) => ({ value: g, label: g, count: n }))} />
        )}
      </SideSection>
      <SideSection title="Show" quiet>
        {role === null ? (
          <div role="status" aria-label="Checking whether it can lead a deck" className="h-16 animate-pulse rounded-sm bg-chrome-raised motion-reduce:animate-none" />
        ) : <Segmented<Role>
          label="Explore as"
          showLabel
          labelExtra={
            <InfoTip label="What do the roles mean?">
              <b>As commander</b>: cards for a deck it leads. <b>As a card</b>: the commanders that run it, what it’s played alongside, and similar cards. Comparisons use one role for both cards.
            </InfoTip>
          }
          value={role}
          onChange={(r) => set({ role: r, tags: [] })}
          options={[
            { value: 'commander', label: 'As commander', disabled: canLead === false, title: canLead === false ? (comparing ? 'One of these cards can’t be a commander' : 'This card can’t be a commander') : undefined },
            { value: 'card', label: 'As a card' },
          ]}
        />}
        {role === 'commander' && !comparing && (
          <Segmented<CardSource>
            label="Cards from"
            showLabel
            labelExtra={
              <InfoTip label="Where do the cards come from?">
                <b>Decks</b>: what people play in decks led by this commander. <b>Rules text</b>: every legal card that does what this commander does, pays it off or feeds it, popular or not.
              </InfoTip>
            }
            value={search.by}
            onChange={(by) => set({ by })}
            options={[{ value: 'decks', label: 'Decks' }, { value: 'text', label: 'Rules text' }]}
          />
        )}
        {byText && text.filters}
        {comparing && (
          <ChipToggles
            label="Visible columns"
            showLabel
            value={search.show}
            onChange={(show) => set({ show: BUCKETS.filter((b) => show.includes(b)) })}
            options={BUCKETS.map((b) => ({ value: b, label: titles[b] }))}
          />
        )}
      </SideSection>
    </>
  );

  let body: ReactNode;
  if (!search.a) {
    body = (
      <EmptyNote title="Explore a card">
        Type a card in the sidebar — any card. Explore it as a commander (what its decks run) or as a card (which commanders run it and what it’s played with), then add a second card to compare.
      </EmptyNote>
    );
  } else if (byText && !cards.isPending) {
    body = text.body;
  } else if (cards.isPending) {
    body = <GridSkeleton label={`Reading EDHREC for ${search.a}${search.b ? ` and ${search.b}` : ''}… cards not cached yet are fetched first.`} />;
  } else if (cards.isError) {
    body = <ErrorNote error={cards.error} onRetry={() => cards.refetch()} />;
  } else if (role === 'commander') {
    if (cmd.isPending) body = <GridSkeleton label="Loading the cards its decks run…" />;
    else if (cmd.isError) body = <ErrorNote error={cmd.error} onRetry={() => cmd.refetch()} />;
    else if (cmdView && !comparing) body = <VirtualGuide sections={cmdView.sections.a_only} density={search.view} selected={selected} onToggle={toggle} label={`${names.a} recommended cards`} />;
    else if (cmdView) body = <GuideColumns columns={columns((b) => cmdView.sections[b], (b) => cmdView.buckets[b].length, 'inclusion')} visible={search.show} onHide={(id) => set({ show: search.show.filter((s) => s !== id) })} storageKey="explore-commander" />;
  } else if (cardView?.single) {
    body = cardView.single.length ? <VirtualGuide sections={cardView.single} density={search.view} selected={selected} onToggle={toggle} label={`${names.a} on EDHREC`} /> : <EmptyNote title="Nothing matches">Clear the name filter or pick more card types.</EmptyNote>;
  } else if (cardView?.cols) {
    const cols = cardView.cols;
    body = <GuideColumns columns={columns((b) => cols[b], (b) => cols[b].reduce((n, s) => n + s.items.length, 0), 'share of decks')} visible={search.show} onHide={(id) => set({ show: search.show.filter((s) => s !== id) })} storageKey="explore-card" />;
  }

  if (mode === 'rankings') return <RankingsExplore search={search} set={set} subnav={tabs} />;
  if (mode === 'earmarked') return <EarmarkedExplore search={search} set={set} subnav={tabs} />;
  if (mode === 'surf') return <CardSurfer raw={search.surf} onChange={(surf) => set({ mode: 'surf', surf })} subnav={tabs} />;

  return (
    <ViewLayout label="Explore controls" summary={search.a ? `${search.a}${search.b ? ` vs ${search.b}` : ''}${role ? ` · ${role === 'commander' ? 'as commander' : 'as a card'}` : ''}` : undefined} sidebar={sidebar} startOpen={!search.a} subnav={tabs}>
      <GuideSheet
        title={search.a ? `Explore ${search.a}${search.b ? ` and ${search.b}` : ''}` : 'Explore'}
        arrange={
          <>
            <ViewToggle value={search.view} onChange={(view) => set({ view })} />
            {role === 'commander' && !byText && (
              <>
                <GroupControl<GroupBy>
                  value={search.groupBy}
                  defaultValue="lists"
                  onChange={(groupBy) => set({ groupBy })}
                  options={[{ value: 'lists', label: 'Card type' }, { value: 'function', label: 'Function' }]}
                />
                <SortControl
                  keys={COMPARE_SORT}
                  rules={rules}
                  presets={COMPARE_SORT_PRESETS}
                  defaultRules={decodeSort(COMPARE_SORT_DEFAULT, COMPARE_SORT)}
                  onChange={(r) => set({ sort: encodeSort(r, COMPARE_SORT) })}
                />
              </>
            )}
          </>
        }
        marked={{ count: marked.length, getText: () => exportLines(marked), onClear: clear }}
      >
        <div className="flex h-full min-h-0 flex-col">
          {!byText && role === 'commander' && search.groupBy === 'function' && cmdView && (
            cmdView.tagged ? (
              <p className="mx-sheet mb-2 text-sm leading-relaxed text-ink-muted">
                Deck roles from each card’s rules text and Scryfall Tagger. A card with several roles is listed under each; column totals count it once.
              </p>
            ) : (
              <p role="note" className="mx-sheet mb-2 text-sm leading-relaxed text-ink-muted">
                No card functions yet — run <Link to="/jobs" className="text-ink underline">Sync card functions</Link> and <Link to="/jobs" className="text-ink underline">Sync card and art tags</Link>, then reload.
              </p>
            )
          )}
          <EdhrecHealth keys={role === 'commander' ? COMMANDER_HEALTH : CARD_HEALTH} />
          {prof && role && <Plates r={prof} role={role} onInspect={(p) => inspect(profileCard(p))} />}
          <div className="min-h-0 flex-1">{body}</div>
        </div>
      </GuideSheet>
    </ViewLayout>
  );
}

/** Level-1 heads count the cards in their level-2 groups (their own item list is empty). */
function withTotals(sections: GuideSection[]): GuideSection[] {
  return sections.map((s, i) => {
    if (s.level !== 1) return s;
    let n = 0;
    for (let j = i + 1; j < sections.length && sections[j].level !== 1; j++) n += sections[j].items.length;
    return { ...s, meta: fmtInt(n) };
  });
}

function buildCommander(data: CompareOut, search: CompareSearch, rules: ReturnType<typeof decodeSort>) {
  const tags = tagCounts(data.cards);
  const activeTags = roleTags(search.tags, tags.map(([t]) => t));
  const shown = sortBy(data.cards.filter((c) => matches(c, search.q, activeTags)), rules, COMPARE_SORT);
  const buckets = bucketCards(shown);
  const roots = data.functions ?? [];
  const noun = search.groupBy === 'function' ? 'function' : 'card type';
  const sec = (b: Bucket) => compareSections(buckets[b], search.groupBy, roots).map((g) => ({ ...g, level: 2 as const, noun }));
  return {
    buckets,
    sections: { a_only: sec('a_only'), both: sec('both'), b_only: sec('b_only') },
    tags,
    activeTags,
    all: shown.map((c) => fromCompare(c)),
    tagged: hasFunctionData(data.cards),
  };
}

// ---------- the card plate(s) ----------

function Plates({ r, role, onInspect }: { r: CardExploreOut; role: Role; onInspect: (p: CardProfileOut) => void }) {
  // Commander Spellbook combos for one plate's card, fetched when asked for.
  const [combosFor, setCombosFor] = useState<string | null>(null);
  const shown = combosFor && [r.a.name, r.b?.name].includes(combosFor) ? cleanName(combosFor) : null;
  const toggle = (name: string) => setCombosFor((c) => (c === name ? null : name));
  return (
    <div className="mx-sheet flex flex-col gap-3 border-b-2 border-rule-strong pb-3">
      <div className={`grid gap-4 ${r.b ? 'md:grid-cols-[1fr_auto_1fr]' : ''}`}>
        <Plate p={r.a} role={role} side={r.b ? 'A' : null} compact={Boolean(r.b)} onInspect={onInspect} combosOpen={combosFor === r.a.name} onCombos={() => toggle(r.a.name)} />
        {r.b && <span aria-hidden="true" className="hidden self-center text-2xl voice-condensed font-bold text-ink-muted md:block">vs</span>}
        {r.b && <Plate p={r.b} role={role} side="B" compact onInspect={onInspect} combosOpen={combosFor === r.b.name} onCombos={() => toggle(r.b!.name)} />}
      </div>
      {r.b && role === 'card' && <TagSplit tags={r.tags ?? {}} a={shortName(r.a.name)} b={shortName(r.b.name)} />}
      {shown && (
        <section id="card-combos" aria-labelledby="card-combos-h" className="flex max-h-[40dvh] flex-col">
          <h3 id="card-combos-h" className="flex items-baseline gap-2 border-b border-rule pb-0.5 text-sm voice-semi font-medium text-ink">
            <span className="min-w-0 truncate">Combos with {shown}</span><span className="ml-auto hidden shrink-0 text-xs font-regular text-ink-muted sm:inline">most played first · Commander Spellbook</span>
          </h3>
          <div className="min-h-0 overflow-y-auto overscroll-contain pr-1 [scrollbar-gutter:stable]"><CardCombos name={shown} /></div>
        </section>
      )}
    </div>
  );
}

function Plate({ p, role, side, compact = false, onInspect, combosOpen, onCombos }: { p: CardProfileOut; role: Role; side: 'A' | 'B' | null; compact?: boolean; onInspect: (p: CardProfileOut) => void; combosOpen: boolean; onCombos: () => void }) {
  const f = p.facts;
  const share = deckShare(p);
  const mix = [...p.deck_mix].sort((x, y) => (y.value as number) - (x.value as number)).slice(0, 5);
  const edhrec = `https://edhrec.com/${role === 'commander' && p.commander_eligible ? 'commanders' : 'cards'}/${p.slug}`;
  return (
    <section aria-label={cleanName(p.name)} className="flex min-w-0 gap-4">
      <Pressable onClick={() => onInspect(p)} aria-label={`Inspect ${cleanName(p.name)}`} className={`shrink-0 self-start ${compact ? 'w-[4.5rem] sm:w-[5.5rem]' : 'w-[6.5rem] sm:w-[7.5rem]'}`}>
        {f.image_uri ? (
          <img src={f.image_uri} alt="" width={488} height={680} className="aspect-card h-auto w-full rounded-card bg-paper-sunk shadow-[0_8px_20px_-12px_var(--theme-scrim)]" />
        ) : (
          <span className="grid aspect-card w-full place-items-center rounded-sm border border-rule bg-paper-sunk p-2 text-center text-xs text-ink-muted">{p.name}</span>
        )}
      </Pressable>
      <div className="flex min-w-0 flex-1 flex-col gap-1.5">
        <div className="flex items-baseline gap-2">
          {side && <span className="shrink-0 rounded-xs border border-rule-strong px-1 text-xs voice-condensed font-bold text-ink-muted">{side}</span>}
          <h2 className="min-w-0 truncate text-2xl voice-condensed font-bold leading-tight text-ink">{cleanName(p.name)}</h2>
        </div>
        <p className="text-sm text-ink-muted">{f.type_line ?? '—'}{p.commander_eligible ? ' · can lead a deck' : ''}</p>
        <dl className="flex flex-wrap gap-x-4 gap-y-0.5 text-sm tabular">
          {share && <Fact k="Played in">{share}</Fact>}
          {p.salt != null && (
            <Fact k="Salt" tip="EDHREC players’ average rating (0–4) of how unfun this card is to play against.">{p.salt.toFixed(2)}</Fact>
          )}
          <Fact k="From">{fmtUsd(f.lowest_usd)}</Fact>
          <Fact k="You own">{f.owned ? <>{fmtInt(f.owned)} <span className={f.free ? 'text-accent-ink' : 'text-ink-muted'}>· {fmtInt(f.free)} unused</span></> : <span className="text-ink-muted">none</span>}</Fact>
        </dl>
        {!(compact && role === 'card') && (p.functions.length > 0 || p.tags.length > 0) && (
          <ul aria-label="Scryfall tags" className="flex flex-wrap gap-1">
            {p.tags.slice(0, 10).map((t) => <li key={t.id} className="rounded-xs border border-rule px-1.5 py-0.5 text-xs text-ink-muted">{t.label}</li>)}
          </ul>
        )}
        {!compact && mix.length > 0 && role === 'card' && (
          <p className="text-xs text-ink-muted">Typical deck it’s in: {mix.map((m) => `${m.value} ${String(m.label).toLowerCase()}`).join(' · ')}</p>
        )}
        <nav aria-label={`${cleanName(p.name)} elsewhere`} className="-ml-2 mt-auto flex flex-wrap gap-x-1">
          <OutLink href={edhrec} label="EDHREC" Mark={EdhrecMark} />
          {f.scryfall_url && <OutLink href={f.scryfall_url} label="Scryfall" Mark={ScryfallMark} />}
          <Pressable aria-expanded={combosOpen} aria-controls="card-combos" onClick={onCombos} className="inline-flex min-h-8 items-center gap-1.5 rounded-sm px-2 text-sm voice-semi font-medium text-accent-ink transition-colors duration-150 ease-guide hover:bg-paper-sunk focus-visible:bg-paper-sunk aria-expanded:bg-paper-sunk">
            <ComboMark className="size-icon-sm" />
            {combosOpen ? 'Hide combos' : 'Combos'}
          </Pressable>
        </nav>
      </div>
    </section>
  );
}

function Fact({ k, tip, children }: { k: string; tip?: string; children: ReactNode }) {
  return (
    <div className="flex items-baseline gap-1.5">
      <dt className="shrink-0 whitespace-nowrap text-ink-muted">{k}</dt>
      <dd className="text-ink">{children}</dd>
      {tip && <span className="self-center"><InfoTip label={`What is ${k.toLowerCase()}?`} tone="paper">{tip}</InfoTip></span>}
    </div>
  );
}

function OutLink({ href, label, Mark }: { href: string; label: string; Mark: ComponentType<SVGProps<SVGSVGElement>> }) {
  return (
    <a href={href} target="_blank" rel="noreferrer" title={`Open on ${label}`} className="inline-flex min-h-8 items-center gap-1.5 rounded-sm px-2 text-sm voice-semi font-medium text-accent-ink no-underline transition-colors duration-150 ease-guide hover:bg-paper-sunk focus-visible:bg-paper-sunk">
      <Mark className="size-4" />
      {label}
      <span className="sr-only">(opens in a new tab)</span>
    </a>
  );
}

/** Scryfall Tagger tags split: only A · both · only B. */
function TagSplit({ tags, a, b }: { tags: Record<string, OracleTagOut[]>; a: string; b: string }) {
  const groups: [string, OracleTagOut[]][] = [[`Only ${a}`, tags.a_only ?? []], ['Both', tags.both ?? []], [`Only ${b}`, tags.b_only ?? []]];
  if (!groups.some(([, ts]) => ts.length)) return null;
  return (
    <section aria-label="Tags compared" className="grid gap-3 sm:grid-cols-3">
      {groups.map(([label, ts]) => (
        <div key={label} className="flex min-w-0 flex-col gap-1">
          <h3 className="text-xs voice-semi text-ink-muted">{label} · tags</h3>
          {ts.length ? (
            <ul className="flex flex-wrap gap-1">
              {ts.map((t) => <li key={t.id} className={`rounded-xs border px-1.5 py-0.5 text-xs ${label === 'Both' ? 'border-rule-strong text-ink' : 'border-rule text-ink-muted'}`}>{t.label}</li>)}
            </ul>
          ) : (
            <p className="text-xs text-ink-muted">—</p>
          )}
        </div>
      ))}
    </section>
  );
}

/** Identifies the two stacked bars in the Both column. */
function BarLegend({ a, b, metric }: { a: string; b: string; metric: string }) {
  return (
    <p className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-ink-muted">
      <span className="flex items-center gap-1.5"><span className="h-bar w-5 rounded-pill bg-rule-strong" />{a} (top)</span>
      <span className="flex items-center gap-1.5"><span className="h-bar w-5 rounded-pill bg-ink-muted" />{b} (bottom)</span>
      <span>bars = {metric}</span>
    </p>
  );
}
