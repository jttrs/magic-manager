import { CardRef } from '../components/CardRef';
import { CARD_REF_NAME } from '../components/cardRefClass';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { getRouteApi, Link, useBlocker, useNavigate } from '@tanstack/react-router';
import { DropdownMenu, Popover, Tabs } from 'radix-ui';
import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { Group, Panel, Separator, useDefaultLayout } from 'react-resizable-panels';
import { cardPicksQuery, deckByFunctionQuery, deckCheckQuery, functionCardsQuery, deckEarmarksQuery, deckQuery, draftCombosQuery, printingSearchQuery, suggestionsQuery, unwrap } from '../app/queries';
import { useDebounced } from '../app/useDebounced';
import { useMediaQuery } from '../app/useMediaQuery';
import { Button } from '../components/Button';
import { Check } from '../components/controls/Check';
import { SelectInput } from '../components/controls/Select';
import { Pressable } from '../components/controls/Pressable';
import { TitleInput } from '../components/controls/Inputs';
import { TextInput } from '../components/controls/TextField';
import { useInspect } from '../app/inspect';
import { Chevron } from '../components/icons/Chevron';
import { DeckCombosBody } from '../components/Combos';
import { ConfirmDialog } from '../components/ConfirmDialog';
import { FunctionPicker } from '../components/FunctionPicker';
import { EmptyNote, ErrorNote, GridSkeleton } from '../components/States';
import { deckPreview, deckSave, type ArtTagRefOut, type CheckOut, type DeckDetailOut, type PickOut, type PreviewOut, type PrintingOut, type SuggestionOut, type SwapLineOut } from '../core/api';
import {
  addCard, BOARD_LABEL, BULK_EMPTY, canCommand, collectionFirst, commanderName, draftCards, draftFromDeck, draftOracles, draftSections, draftStats,
  moveCard, POLICY_LABEL, restorePrinting, rowView, setCount, setExact, setFinish, takesAny,
  type Board, type BulkState, type Draft, type DraftFinish, type DraftRow, type PrintingPolicy, type RowView,
} from '../core/deckDraft';
import { earmarkLine, hiddenSummary, reasonsText } from '../core/cardEarmarks';
import { doesFunctions, NO_CHOICE, type FunctionChoice } from '../core/cardFunctions';
import { fmtCount, fmtInt, fmtUsd } from '../core/format';
import { fromPrinting } from '../core/guideCard';
import { draftPrintingIds } from '../core/artSwap';
import { ArtSwapTab } from './decks/ArtSwapTab';
import { BulkAddTab } from './decks/BulkAddTab';
import { GroupHead } from '../components/GroupHead';

const route = getRouteApi('/decks/$slug/edit');
const crop = (url: string) => url.replace('/normal/', '/art_crop/');

/** Deck editor: the draft decklist on the left, "Find cards" on the right.
 *  Edits stay a draft until Save cuts a new version; a built deck first shows
 *  the physical swap (pull · sleeve · missing). */
export function DeckEditorView() {
  const { slug } = route.useParams();
  const q = useQuery(deckQuery(slug));
  if (q.isPending) return <Frame><GridSkeleton label="Loading deck…" /></Frame>;
  if (q.isError) return <Frame><ErrorNote error={q.error} onRetry={() => q.refetch()} /></Frame>;
  if (!q.data.editable) {
    return (
      <Frame>
        <EmptyNote title="This decklist is read-only">
          Precon decklists stay as released. <Link to="/decks" search={(s) => ({ ...s, deck: slug })} className="text-accent-ink underline">Back to the deck</Link> and use Copy to edit.
        </EmptyNote>
      </Frame>
    );
  }
  return <Editor key={`${slug}:${q.data.version_id}`} slug={slug} detail={q.data} />;
}

function Frame({ children }: { children: ReactNode }) {
  return <main id="main" tabIndex={-1} className="min-h-0 min-w-0 p-2 sm:p-3 lg:h-[calc(100dvh-var(--size-topbar))] lg:p-4"><div className="paper-grain h-full rounded-sm bg-paper text-ink">{children}</div></main>;
}

function Editor({ slug, detail }: { slug: string; detail: DeckDetailOut }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const narrow = useMediaQuery('(max-width: 63.99rem)');
  const [draft, setDraft] = useState<Draft>(() => draftFromDeck(detail.cards));
  const [name, setName] = useState(detail.deck.name);
  const [policy, setPolicy] = useState<PrintingPolicy>(detail.deck.printing_policy);
  const [pane, setPane] = useState<'deck' | 'find'>('deck');
  const [review, setReview] = useState<PreviewOut | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const openCard = useInspect();
  const [bulk, setBulk] = useState<BulkState>(BULK_EMPTY);
  // Each pane passes the printings in the order it lists them, so the inspector steps through that list.
  const inspect: Inspect = (p, list) => openCard(fromPrinting(p), { list: list ? uniqueIds(list).map(fromPrinting) : undefined });
  const stats = draftStats(draft, detail.deck.format);
  const renamed = name.trim() !== detail.deck.name && name.trim().length > 0;
  const repolicied = policy !== detail.deck.printing_policy;
  const dirty = stats.dirty || renamed || repolicied;
  const printing_policy = repolicied ? policy : null;
  const picks = useStandIns(draft, policy, detail);

  const blocker = useBlocker({ shouldBlockFn: () => dirty && !saving, enableBeforeUnload: () => dirty, withResolver: true });

  const commit = async () => {
    setSaving(true);
    setSaveError(null);
    try {
      unwrap(await deckSave({ path: { slug }, body: { cards: draftCards(draft), expected_version_id: detail.version_id, name: renamed ? name.trim() : null, printing_policy } }));
      await Promise.all(['decks', 'collection', 'holdings', 'history'].map((k) => qc.invalidateQueries({ queryKey: [k] })));
      navigate({ to: '/decks', search: (s) => ({ ...s, deck: slug }) });
    } catch (e) {
      setSaving(false);
      throw e;
    }
  };
  const onSave = async () => {
    setSaveError(null);
    try {
      if ((stats.dirty || repolicied) && detail.deck.built > 0) {
        const pv = unwrap(await deckPreview({ path: { slug }, body: { cards: draftCards(draft), printing_policy } }));
        if (pv.swap && (pv.swap.pull.length || pv.swap.sleeve.length || pv.swap.short.length)) {
          setReview(pv);
          return;
        }
      }
      await commit();
    } catch (e) {
      setSaveError((e as Error).message);
    }
  };

  const edit = (fn: (d: Draft) => Draft) => setDraft((d) => fn(d));
  const deckPane = <DraftList draft={draft} policy={policy} picks={picks} onEdit={edit} onInspect={inspect} />;
  const findPane = <FindCards slug={slug} draft={draft} policy={policy} format={detail.deck.format} onAdd={(p, board) => edit((d) => addCard(d, p, board))} onEdit={edit} onInspect={inspect} bulk={bulk} onBulk={setBulk} />;

  return (
    <main id="main" tabIndex={-1} className="min-h-0 min-w-0 p-2 sm:p-3 lg:h-[calc(100dvh-var(--size-topbar))] lg:p-4">
      <div className="paper-grain flex h-full min-h-[70dvh] flex-col rounded-sm bg-paper text-ink shadow-[0_1px_0_var(--theme-chrome-line),0_18px_40px_-28px_var(--theme-scrim)]">
        <header className="flex flex-wrap items-end gap-x-5 gap-y-2 border-b-2 border-rule-strong px-sheet pb-2 pt-3">
          <div className="flex min-w-0 flex-1 flex-col gap-1">
            <h1 className="sr-only">Edit {detail.deck.name}</h1>
            <Link to="/decks" search={(s) => ({ ...s, deck: slug })} className="inline-flex items-center gap-0.5 self-start text-sm voice-semi text-accent-ink">
              <Chevron dir="left" className="size-icon-xs" /> Back to deck
            </Link>
            <label className="sr-only" htmlFor="deck-name">Deck name</label>
            <TitleInput
              id="deck-name"
              value={name}
              maxLength={120}
              onChange={(e) => setName(e.target.value)}
            />
          </div>
          <dl className="flex items-baseline gap-4 text-sm tabular">
            <div className="flex flex-col items-end">
              <dt className="text-ink-muted">Cards</dt>
              <dd className={`text-xl voice-condensed font-bold ${stats.target && stats.size !== stats.target ? 'text-accent-ink' : 'text-ink'}`}>
                {fmtInt(stats.size)}{stats.target && <span className="text-md font-regular text-ink-muted"> / {stats.target}</span>}
              </dd>
            </div>
            <DeckChecks slug={slug} draft={draft} />
            <div className="flex flex-col items-end">
              <dt className="text-ink-muted">Changes</dt>
              <dd className="text-xl voice-condensed font-bold" aria-live="polite">
                {stats.dirty ? <>{stats.added > 0 && <span className="text-accent-ink">+{stats.added}</span>} {stats.removed > 0 && <span className="text-danger">−{stats.removed}</span>} {stats.swapped > 0 && <span className="text-accent-ink">{stats.swapped} swapped</span>} {stats.repinned > 0 && <span className="text-accent-ink">{fmtCount(stats.repinned, 'printing')} changed</span>}</> : <span className="text-ink-muted">none</span>}
              </dd>
            </div>
          </dl>
          <label className="flex flex-col gap-0.5 text-sm text-ink-muted" title="Cheapest and Newest: any copy you own counts, and the deck shows that printing. Exact: only the printings in the list.">
            Printings
            <SelectInput value={policy} onChange={(e) => setPolicy(e.target.value as PrintingPolicy)}>
              {(Object.keys(POLICY_LABEL) as PrintingPolicy[]).map((p) => <option key={p} value={p}>{POLICY_LABEL[p]}</option>)}
            </SelectInput>
          </label>
          <div className="flex items-center gap-2">
            <Button tone="paper" disabled={!dirty} onClick={() => { setDraft(draftFromDeck(detail.cards)); setName(detail.deck.name); setPolicy(detail.deck.printing_policy); }}>Discard changes</Button>
            <Button emphasis="primary" disabled={!dirty || saving} onClick={onSave}>{saving ? 'Saving…' : 'Save deck'}</Button>
          </div>
          {saveError && <p role="alert" className="w-full text-sm text-danger">{saveError}</p>}
        </header>

        {narrow ? (
          <Tabs.Root value={pane} onValueChange={(v) => setPane(v as 'deck' | 'find')} className="flex min-h-0 flex-1 flex-col">
            <Tabs.List aria-label="Editor panes" className="mx-sheet mt-2 flex gap-px overflow-hidden rounded-sm border border-rule-strong bg-rule">
              <PaneTab value="deck">Deck · {fmtInt(stats.size)}</PaneTab>
              <PaneTab value="find">Find cards</PaneTab>
            </Tabs.List>
            <Tabs.Content value="deck" className="min-h-0 flex-1">{deckPane}</Tabs.Content>
            <Tabs.Content value="find" className="min-h-0 flex-1">{findPane}</Tabs.Content>
          </Tabs.Root>
        ) : (
          <EditorSplit left={deckPane} right={findPane} />
        )}
      </div>

      <ConfirmDialog
        open={review != null}
        onOpenChange={(o) => !o && setReview(null)}
        title="Update your built deck"
        confirmLabel="Save and update"
        onConfirm={commit}
      >
        {review?.swap && <SwapList swap={review.swap} />}
      </ConfirmDialog>
      <ConfirmDialog
        open={blocker.status === 'blocked'}
        onOpenChange={(o) => !o && blocker.reset?.()}
        title="Leave without saving?"
        confirmLabel="Discard changes"
        onConfirm={async () => blocker.proceed?.()}
      >
        <p>Your edits to {detail.deck.name} haven’t been saved.</p>
      </ConfirmDialog>
    </main>
  );
}

/** Stand-ins for the draft's any-printing rows, by stored printing. Until the answer for the
 *  current list arrives, the saved deck's own (same policy only). */
function useStandIns(draft: Draft, policy: PrintingPolicy, detail: DeckDetailOut): Readonly<Record<string, PickOut>> {
  const sids = useDebounced(draftPrintingIds(draft), 200);
  const q = useQuery(cardPicksQuery(sids, policy));
  return useMemo(() => {
    const saved: Record<string, PickOut> = {};
    if (policy === detail.deck.printing_policy) {
      for (const c of detail.cards) if (c.shown && c.shown_finish) saved[c.printing.scryfall_id] = { printing: c.shown, finish: c.shown_finish, owned: c.owned, free: c.free };
    }
    // The saved answer wins: in a built deck it is the copy actually in the deck.
    return { ...q.data?.picks, ...saved };
  }, [q.data, policy, detail]);
}

function PaneTab({ value, children }: { value: string; children: ReactNode }) {
  return (
    <Tabs.Trigger value={value} className="min-h-control flex-1 cursor-pointer whitespace-nowrap bg-paper-raised px-3 text-sm voice-semi text-ink data-[state=active]:bg-accent data-[state=active]:text-on-accent">
      {children}
    </Tabs.Trigger>
  );
}

function EditorSplit({ left, right }: { left: ReactNode; right: ReactNode }) {
  const layout = useDefaultLayout({ id: 'mm.deck-editor.split', panelIds: ['draft', 'find'], storage: localStorage });
  return (
    <Group orientation="horizontal" className="min-h-0 flex-1" defaultLayout={layout.defaultLayout ?? { draft: 56, find: 44 }} onLayoutChanged={layout.onLayoutChanged}>
      <Panel id="draft" minSize="34" className="flex min-w-0 flex-col">{left}</Panel>
      <Separator aria-label="Resize editor panes" className="group relative w-4 shrink-0 cursor-col-resize outline-none">
        <span className="absolute inset-y-2 left-1/2 w-px -translate-x-1/2 bg-rule-strong/40 transition-colors ease-guide group-hover:bg-rule-strong group-focus-visible:bg-focus group-data-[separator=active]:bg-focus" />
      </Separator>
      <Panel id="find" minSize="28" className="flex min-w-0 flex-col">{right}</Panel>
    </Group>
  );
}

// ---------- left: the draft decklist ----------

const FINISH_LABEL: Record<DraftFinish, string> = { either: 'Any finish', nonfoil: 'Nonfoil', foil: 'Foil' };

type Inspect = (p: PrintingOut, list?: readonly PrintingOut[]) => void;

/** A list once per printing, first place kept (a card can sit in two boards). */
const uniqueIds = (list: readonly PrintingOut[]): PrintingOut[] => {
  const seen = new Set<string>();
  return list.filter((p) => !seen.has(p.scryfall_id) && seen.add(p.scryfall_id));
};

function DraftList({ draft, policy, picks, onEdit, onInspect }: { draft: Draft; policy: PrintingPolicy; picks: Readonly<Record<string, PickOut>>; onEdit: (fn: (d: Draft) => Draft) => void; onInspect: Inspect }) {
  const sections = useMemo(() => draftSections(draft), [draft]);
  const inList = useMemo(() => sections.flatMap((s) => s.rows.map((r) => rowView(r, policy, picks).printing)), [sections, policy, picks]);
  const inspectIn: Inspect = (p) => onInspect(p, inList);
  if (!sections.length) {
    return <EmptyNote title="An empty deck">Search for cards on the right{'\u00a0'}— add a commander first to get EDHREC suggestions.</EmptyNote>;
  }
  return (
    <div className="h-full min-h-0 overflow-y-auto overscroll-contain px-sheet pb-8 [scrollbar-gutter:stable]">
      {sections.map((s) => (
        <section key={s.key} aria-labelledby={`ds-${s.key}`}>
          <GroupHead id={`ds-${s.key}`} label={s.label} meta={s.count} />
          <ul>
            {s.rows.map((r) => <DraftLine key={r.key} row={r} view={rowView(r, policy, picks)} policy={policy} onEdit={onEdit} onInspect={inspectIn} />)}
          </ul>
        </section>
      ))}
    </div>
  );
}

function DraftLine({ row, view, policy, onEdit, onInspect }: { row: DraftRow; view: RowView; policy: PrintingPolicy; onEdit: (fn: (d: Draft) => Draft) => void; onInspect: Inspect }) {
  const p = view.printing;
  const removed = row.count === 0;
  const delta = row.count - row.saved;
  const free = view.free;
  return (
    <li className={`ruled flex items-center gap-2 py-1 ${removed ? 'opacity-55' : ''}`}>
      <span className="flex shrink-0 items-center rounded-sm border border-rule" role="group" aria-label={`${p.name} count`}>
        <StepButton label={`One fewer ${p.name}`} onClick={() => onEdit((d) => setCount(d, row.key, row.count - 1))} disabled={removed}>−</StepButton>
        <span className="w-7 text-center text-sm tabular" aria-live="polite">{row.count}</span>
        <StepButton label={`One more ${p.name}`} onClick={() => onEdit((d) => setCount(d, row.key, row.count + 1))}>+</StepButton>
      </span>
      <span className="flex min-w-0 flex-1 flex-col">
        <CardName p={p} onInspect={onInspect} struck={removed} />
        <span className="truncate text-xs tabular text-ink-muted">
          {[p.set_code.toUpperCase(), `#${p.collector_number}`, !view.any && row.finish !== 'either' && FINISH_LABEL[row.finish], row.keepExact && policy !== 'exact' && 'exact printing', free > 0 ? `${free} unused` : view.owned > 0 ? 'owned, all in built decks' : 'not owned'].filter(Boolean).join(' · ')}
        </span>
      </span>
      {delta !== 0 ? (
        <span className={`shrink-0 text-xs voice-condensed font-bold uppercase tracking-caps ${delta > 0 ? 'text-accent-ink' : 'text-danger'}`}>
          {row.saved === 0 ? 'New' : removed ? 'Removed' : delta > 0 ? `+${delta}` : `−${-delta}`}
        </span>
      ) : row.origin && !removed && (
        <span className="shrink-0 text-xs voice-condensed font-bold uppercase tracking-caps text-accent-ink" title={`Was ${row.origin.printing.set_code.toUpperCase()} #${row.origin.printing.collector_number}`}>New art</span>
      )}
      <span className="w-14 shrink-0 text-right text-xs tabular text-ink-muted">{fmtUsd((view.finish === 'foil' ? p.price_usd_foil : p.price_usd) ?? p.price_usd_foil)}</span>
      <RowMenu row={row} policy={policy} onEdit={onEdit} />
    </li>
  );
}

function StepButton({ label, onClick, disabled, children }: { label: string; onClick: () => void; disabled?: boolean; children: ReactNode }) {
  return (
    <Pressable aria-label={label} onClick={onClick} disabled={disabled} className="touch-hit grid size-7 place-items-center text-md text-accent-ink hover:bg-paper-sunk disabled:cursor-not-allowed disabled:text-ink-muted disabled:hover:bg-transparent">
      {children}
    </Pressable>
  );
}

const MOVE_TO: Board[] = ['main', 'commander', 'companion', 'side', 'maybe'];

function RowMenu({ row, policy, onEdit }: { row: DraftRow; policy: PrintingPolicy; onEdit: (fn: (d: Draft) => Draft) => void }) {
  const item = 'flex min-h-8 cursor-pointer select-none items-center gap-2 rounded-xs px-2 text-sm text-on-chrome outline-none data-[highlighted]:bg-chrome data-[disabled]:cursor-default data-[disabled]:text-on-chrome-muted';
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger aria-label={`More for ${row.printing.name}`} className="touch-hit grid size-8 shrink-0 cursor-pointer place-items-center rounded-sm text-ink-muted hover:bg-paper-sunk hover:text-ink data-[state=open]:bg-paper-sunk">
        <span aria-hidden="true" className="text-lg leading-none">⋯</span>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content align="end" sideOffset={4} collisionPadding={12} className="z-50 min-w-[12rem] rounded-sm border border-chrome-line bg-chrome-raised p-1 shadow-popover">
          <DropdownMenu.Label className="px-2 pb-1 pt-1.5 text-xs voice-semi text-on-chrome-muted">Move to</DropdownMenu.Label>
          {MOVE_TO.map((b) => (
            <DropdownMenu.Item key={b} disabled={b === row.board} className={item} onSelect={() => onEdit((d) => moveCard(d, row.key, b))}>
              {BOARD_LABEL[b]}{b === row.board && <span className="ml-auto text-xs">current</span>}
            </DropdownMenu.Item>
          ))}
          <DropdownMenu.Separator className="my-1 h-px bg-chrome-line" />
          {policy !== 'exact' && (
            <>
              <DropdownMenu.Label className="px-2 pb-1 pt-1.5 text-xs voice-semi text-on-chrome-muted">Printing</DropdownMenu.Label>
              {[false, true].map((exact) => (
                <DropdownMenu.Item key={String(exact)} disabled={row.keepExact === exact} className={item} onSelect={() => onEdit((d) => setExact(d, row.key, exact))}>
                  {exact ? `Only ${row.printing.set_code.toUpperCase()} #${row.printing.collector_number}` : 'Any printing'}{row.keepExact === exact && <span className="ml-auto text-xs">current</span>}
                </DropdownMenu.Item>
              ))}
              <DropdownMenu.Separator className="my-1 h-px bg-chrome-line" />
            </>
          )}
          {!takesAny(row, policy) && <DropdownMenu.Label className="px-2 pb-1 pt-1.5 text-xs voice-semi text-on-chrome-muted">Finish when building</DropdownMenu.Label>}
          {!takesAny(row, policy) && (['either', 'nonfoil', 'foil'] as DraftFinish[]).filter((f) => f === 'either' || row.printing.finishes.includes(f as 'nonfoil' | 'foil')).map((f) => (
            <DropdownMenu.Item key={f} disabled={f === row.finish} className={item} onSelect={() => onEdit((d) => setFinish(d, row.key, f))}>
              {FINISH_LABEL[f]}{f === row.finish && <span className="ml-auto text-xs">current</span>}
            </DropdownMenu.Item>
          ))}
          {!takesAny(row, policy) && <DropdownMenu.Separator className="my-1 h-px bg-chrome-line" />}
          {row.origin && row.count > 0 && (
            <DropdownMenu.Item className={item} onSelect={() => onEdit((d) => restorePrinting(d, row.key))}>
              Back to {row.origin.printing.set_code.toUpperCase()} #{row.origin.printing.collector_number}
            </DropdownMenu.Item>
          )}
          {row.count > 0 ? (
            <DropdownMenu.Item className={item} onSelect={() => onEdit((d) => setCount(d, row.key, 0))}>Remove from deck</DropdownMenu.Item>
          ) : (
            <DropdownMenu.Item className={item} onSelect={() => onEdit((d) => setCount(d, row.key, row.saved))}>Undo remove</DropdownMenu.Item>
          )}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}

// ---------- right: find cards ----------

function FindCards({ slug, draft, policy, format, onAdd, onEdit, onInspect, bulk, onBulk }: { slug: string; draft: Draft; policy: PrintingPolicy; format: string | null; onAdd: (p: PrintingOut, board: Board) => void; onEdit: (fn: (d: Draft) => Draft) => void; onInspect: Inspect; bulk: BulkState; onBulk: (fn: (s: BulkState) => BulkState) => void }) {
  const commander = commanderName(draft);
  const [tab, setTab] = useState<FindTab>(commander ? 'suggest' : 'search');
  const [artTag, setArtTag] = useState<ArtTagRefOut | null>(null);
  const inDeck = useMemo(() => draftOracles(draft), [draft]);
  const wantsCommander = !commander && ['commander', 'brawl', 'paupercommander', 'oathbreaker', 'edh'].includes((format ?? '').toLowerCase());
  return (
    <Tabs.Root value={tab} onValueChange={(v) => setTab(v as FindTab)} className="flex h-full min-h-0 flex-col">
      <Tabs.List aria-label="Find cards" className="mx-sheet mt-3 flex max-w-[calc(100%-2*var(--spacing-sheet))] gap-px self-start overflow-x-auto rounded-sm border border-rule-strong bg-rule">
        <PaneTab value="search">Search</PaneTab>
        <PaneTab value="bulk">Bulk Add</PaneTab>
        <PaneTab value="suggest">Suggestions</PaneTab>
        <PaneTab value="earmarked">Earmarked</PaneTab>
        <PaneTab value="combos">Combos</PaneTab>
        <PaneTab value="art">Art</PaneTab>
      </Tabs.List>
      <Tabs.Content value="search" className="flex min-h-0 flex-1 flex-col">
        <SearchTab slug={slug} draft={draft} inDeck={inDeck} wantsCommander={wantsCommander} onAdd={onAdd} onInspect={onInspect} />
      </Tabs.Content>
      <Tabs.Content value="bulk" className="flex min-h-0 flex-1 flex-col">
        <BulkAddTab state={bulk} onState={onBulk} onEdit={onEdit} />
      </Tabs.Content>
      <Tabs.Content value="suggest" className="flex min-h-0 flex-1 flex-col">
        <SuggestTab commander={commander} inDeck={inDeck} onAdd={onAdd} onInspect={onInspect} />
      </Tabs.Content>
      <Tabs.Content value="earmarked" className="flex min-h-0 flex-1 flex-col">
        <EarmarkTab slug={slug} draft={draft} onAdd={onAdd} onInspect={onInspect} />
      </Tabs.Content>
      <Tabs.Content value="combos" className="flex min-h-0 flex-1 flex-col">
        <CombosTab draft={draft} onAdd={onAdd} />
      </Tabs.Content>
      <Tabs.Content value="art" className="flex min-h-0 flex-1 flex-col">
        <ArtSwapTab draft={draft} policy={policy} onEdit={onEdit} onInspect={onInspect} tag={artTag} onTag={setArtTag} />
      </Tabs.Content>
    </Tabs.Root>
  );
}

type FindTab = 'search' | 'bulk' | 'suggest' | 'earmarked' | 'combos' | 'art';

/** Commander Spellbook over the unsaved draft: what one more card would complete, then what's in. */
function CombosTab({ draft, onAdd }: { draft: Draft; onAdd: (p: PrintingOut, board: Board) => void }) {
  const cards = useDebounced(draftCards(draft), 600);
  const q = useQuery(draftCombosQuery(cards));
  return (
    <div className="mt-3 min-h-0 flex-1 overflow-y-auto overscroll-contain px-sheet pb-8 [scrollbar-gutter:stable]">
      <DeckCombosBody data={q.data} pending={q.isFetching} error={q.error} onAdd={(p) => onAdd(p, 'main')} />
    </div>
  );
}

function SearchTab({ slug, draft, inDeck, wantsCommander, onAdd, onInspect }: { slug: string; draft: Draft; inDeck: Set<string>; wantsCommander: boolean; onAdd: (p: PrintingOut, board: Board) => void; onInspect: Inspect }) {
  const [text, setText] = useState('');
  const [q, setQ] = useState('');
  useEffect(() => {
    const t = setTimeout(() => setQ(text), 220);
    return () => clearTimeout(t);
  }, [text]);
  const [fns, setFns] = useState<FunctionChoice>(NO_CHOICE);
  const byFunction = fns.ids.length > 0;
  const res = useQuery({ ...printingSearchQuery(q), enabled: !byFunction && q.trim().length >= 2 });
  const hits = useMemo(() => collectionFirst(res.data?.printings ?? []), [res.data]);
  const inspectIn: Inspect = (p) => onInspect(p, hits);
  return (
    <>
      <label className="mx-sheet mt-3 flex flex-col gap-1.5 text-sm voice-semi text-ink-muted">
        {wantsCommander ? 'Search all cards — start with your commander' : 'Search all cards'}
        <TextInput
          type="search"
          tone="paper"
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="e.g. Sol Ring, Tifa…"
          autoComplete="off"
          spellCheck={false}
        />
      </label>
      <div className="mx-sheet mt-3"><FunctionPicker tone="paper" value={fns} onChange={setFns} /></div>
      {byFunction ? <FunctionResults slug={slug} draft={draft} choice={fns} name={q} inDeck={inDeck} wantsCommander={wantsCommander} onAdd={onAdd} onInspect={onInspect} /> : <>
      <p className="mx-sheet mt-1 text-xs text-ink-muted">Your unused cards are listed first.</p>
      <ResultList
        empty={q.trim().length < 2 ? 'Type at least two letters, or pick a card function.' : res.isPending ? null : 'No cards match.'}
        loading={q.trim().length >= 2 && res.isFetching && !res.data}
        error={res.isError ? (res.error as Error).message : null}
      >
        {hits.map((p) => (
          <ResultLine key={p.scryfall_id} p={p} inDeck={!!p.oracle_id && inDeck.has(p.oracle_id)} note={freeNote(p.free ?? 0, owned(p))} onAdd={onAdd} onInspect={inspectIn} offerCommander={wantsCommander && canCommand(p)} />
        ))}
      </ResultList>
      </>}
    </>
  );
}

const FUNCTION_PAGE = 100;
/** The most the server lists at once. */
const FUNCTION_MAX = 1000;

/** Cards that do the chosen functions and fit this deck (its format, its commander's colors),
 *  narrowed by the typed name. */
function FunctionResults({ slug, draft, choice, name, inDeck, wantsCommander, onAdd, onInspect }: { slug: string; draft: Draft; choice: FunctionChoice; name: string; inDeck: Set<string>; wantsCommander: boolean; onAdd: (p: PrintingOut, board: Board) => void; onInspect: Inspect }) {
  const [unusedOnly, setUnusedOnly] = useState(false);
  // "Show more" counts for one search only; any other search starts at the first page.
  const scope = JSON.stringify([choice, name, unusedOnly]);
  const [paged, setPaged] = useState({ scope, limit: FUNCTION_PAGE });
  const limit = paged.scope === scope ? paged.limit : FUNCTION_PAGE;
  const cards = useDebounced(draftCards(draft), 400);
  const res = useQuery(deckByFunctionQuery(slug, { cards, functions: choice.ids, match: choice.match, q: name.trim(), unused_only: unusedOnly, limit }));
  const found = res.data?.cards ?? [];
  const inspectIn: Inspect = (p) => onInspect(p, found.map((c) => c.printing));
  return (
    <>
      <div className="mx-sheet mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-ink-muted">
        <span role="status" className="min-w-0">{res.isPlaceholderData ? 'Updating…' : res.data ? `${fmtCount(res.data.total, 'card')} · ${res.data.rule}` : ''}</span>
        <div className="ml-auto"><Check checked={unusedOnly} onChange={setUnusedOnly}>Only unused cards</Check></div>
      </div>
      <ResultList
        empty={res.isPending ? null : 'No cards that fit this deck do that.'}
        loading={res.isPending}
        error={res.isError ? (res.error as Error).message : null}
        more={!res.data || res.data.total <= limit ? null : limit < FUNCTION_MAX
          ? <Button tone="paper" disabled={res.isFetching} onClick={() => setPaged({ scope, limit: limit + FUNCTION_PAGE })}>Show more</Button>
          : <span className="text-sm text-ink-muted">Showing the first {fmtInt(FUNCTION_MAX)}. Type part of a name to narrow the list.</span>}
      >
        {found.map((c) => (
          <ResultLine
            key={c.printing.scryfall_id}
            p={c.printing}
            inDeck={!!c.printing.oracle_id && inDeck.has(c.printing.oracle_id)}
            note={[c.inclusion_pct != null ? `in ${Math.round(c.inclusion_pct)}% of decks` : null, freeNote(c.free, c.owned)].filter(Boolean).join(' · ') || null}
            onAdd={onAdd}
            onInspect={inspectIn}
            offerCommander={wantsCommander && canCommand(c.printing)}
          />
        ))}
      </ResultList>
    </>
  );
}

const owned = (p: PrintingOut) => Object.values(p.owned ?? {}).reduce((s, n) => s + n, 0);
const freeNote = (free: number, own: number) => (free > 0 ? `${free} unused` : own > 0 ? 'owned, all in built decks' : null);

function SuggestTab({ commander, inDeck, onAdd, onInspect }: { commander: string | null; inDeck: Set<string>; onAdd: (p: PrintingOut, board: Board) => void; onInspect: Inspect }) {
  const [freeOnly, setFreeOnly] = useState(false);
  const [hideInDeck, setHideInDeck] = useState(true);
  const [fns, setFns] = useState<FunctionChoice>(NO_CHOICE);
  const fnCards = useQuery(functionCardsQuery(fns));
  const fnIds = useMemo(() => (fns.ids.length ? new Set(fnCards.data?.oracle_ids) : undefined), [fns.ids, fnCards.data]);
  const res = useQuery(suggestionsQuery(commander));
  const cards = useMemo(
    () => (res.data?.cards ?? []).filter((c: SuggestionOut) => (!freeOnly || c.free > 0) && (!hideInDeck || !c.printing.oracle_id || !inDeck.has(c.printing.oracle_id)) && doesFunctions(c.printing.oracle_id, fnIds)),
    [res.data, freeOnly, hideInDeck, inDeck, fnIds],
  );
  const inspectIn: Inspect = (p) => onInspect(p, cards.map((c) => c.printing));
  if (!commander) return <EmptyNote title="No commander yet">Add a commander from Search to see what EDHREC players run with it.</EmptyNote>;
  return (
    <>
      <div className="mx-sheet mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm">
        <span className="min-w-0 truncate text-ink-muted">EDHREC picks for <b className="text-ink">{res.data?.commander ?? commander}</b></span>
        <div className="ml-auto"><Check checked={freeOnly} onChange={setFreeOnly}>Only unused cards</Check></div>
        <Check checked={hideInDeck} onChange={setHideInDeck}>Hide cards in deck</Check>
      </div>
      <div className="mx-sheet mt-3"><FunctionPicker tone="paper" value={fns} onChange={setFns} /></div>
      <ResultList
        empty={res.isPending ? null : 'No suggestions match.'}
        loading={res.isPending || (fns.ids.length > 0 && fnCards.isPending)}
        error={res.isError ? (res.error as Error).message : fnCards.isError ? (fnCards.error as Error).message : null}
      >
        {cards.map((c) => (
          <ResultLine
            key={c.printing.scryfall_id}
            p={c.printing}
            inDeck={!!c.printing.oracle_id && inDeck.has(c.printing.oracle_id)}
            lead={c.inclusion_pct != null ? `${Math.round(c.inclusion_pct)}%` : '—'}
            note={freeNote(c.free, c.owned)}
            onAdd={onAdd}
            onInspect={inspectIn}
          />
        ))}
      </ResultList>
    </>
  );
}

/** Your earmarked cards that fit this deck — legal in its format and, for Commander, within the
 *  commander's colours (judged on the unsaved draft). Cards earmarked for this deck come first,
 *  always; the rest that don't fit are summarised, with each card's reason on request. */
function EarmarkTab({ slug, draft, onAdd, onInspect }: { slug: string; draft: Draft; onAdd: (p: PrintingOut, board: Board) => void; onInspect: Inspect }) {
  const cards = useDebounced(draftCards(draft), 400);
  const q = useQuery(deckEarmarksQuery(slug, cards));
  if (q.isError) return <p role="alert" className="mx-sheet mt-4 text-sm text-danger">{(q.error as Error).message}</p>;
  if (q.isPending) return <p role="status" className="mx-sheet mt-4 text-sm text-ink-muted">Looking…</p>;
  const d = q.data;
  if (!d.for_deck.length && !d.legal.length && !d.hidden.length) {
    return <EmptyNote title="No earmarked cards yet">Open any card and press Earmark{'\u00a0'}— mark it as a deck idea for this deck and it’s listed here first.</EmptyNote>;
  }
  const inList = [...d.for_deck, ...d.legal, ...d.hidden].flatMap((e) => (e.printing ? [e.printing] : []));
  const inspectIn: Inspect = (p) => onInspect(p, inList);
  const line = (e: (typeof d.legal)[number]) => !e.printing ? (
    <li key={e.earmark.oracle_id} className="ruled flex items-baseline gap-3 py-1.5">
      <span className="voice-semi text-ink">{e.earmark.name}</span>
      <span className="ml-auto text-right text-xs text-danger">{reasonsText(e)}</span>
    </li>
  ) : (
    <ResultLine
      key={e.earmark.oracle_id}
      p={e.printing}
      inDeck={e.in_deck}
      note={[earmarkLine(e.earmark), freeNote(e.free, e.owned)].filter(Boolean).join(' · ') || null}
      warn={reasonsText(e) || null}
      onAdd={onAdd}
      onInspect={inspectIn}
    />
  );
  return (
    <div className="mt-2 min-h-0 flex-1 overflow-y-auto overscroll-contain px-sheet pb-8 [scrollbar-gutter:stable]">
      <p className="text-sm text-ink-muted">{d.rule}</p>
      {d.for_deck.length > 0 && (
        <section aria-label="For this deck" className="mt-3">
          <h4 className="text-sm voice-condensed font-bold uppercase tracking-caps-tight text-ink-muted">For this deck · {d.for_deck.length}</h4>
          <ul>{d.for_deck.map(line)}</ul>
        </section>
      )}
      <section aria-label="Earmarked cards that fit" className="mt-3">
        <h4 className="text-sm voice-condensed font-bold uppercase tracking-caps-tight text-ink-muted">Fits this deck · {d.legal.length}</h4>
        {d.legal.length ? <ul>{d.legal.map(line)}</ul> : <p className="py-2 text-sm text-ink-muted">None of your other earmarked cards fit this deck.</p>}
      </section>
      {d.hidden.length > 0 && (
        <details className="mt-3 border-t border-rule pt-2 text-sm">
          <summary className="cursor-pointer text-ink-muted">{hiddenSummary(d.hidden)}</summary>
          <ul aria-label="Hidden earmarked cards" className="mt-1">
            {d.hidden.map((e) => (
              <li key={e.earmark.oracle_id} className="ruled flex items-baseline gap-3 py-1.5">
                {e.printing ? <CardName p={e.printing} onInspect={inspectIn} /> : <span className="voice-semi text-ink">{e.earmark.name}</span>}
                <span className="ml-auto text-right text-xs text-ink-muted">{reasonsText(e)}</span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

function ResultList({ children, empty, loading, error, more }: { children: ReactNode[]; empty: string | null; loading: boolean; error: string | null; more?: ReactNode }) {
  if (error) return <p role="alert" className="mx-sheet mt-4 text-sm text-danger">{error}</p>;
  if (loading) return <p role="status" className="mx-sheet mt-4 text-sm text-ink-muted">Looking…</p>;
  if (!children.length) return empty ? <p className="mx-sheet mt-4 text-sm text-ink-muted">{empty}</p> : null;
  return <ul className="mt-2 min-h-0 flex-1 overflow-y-auto overscroll-contain px-sheet pb-8 [scrollbar-gutter:stable]">{children}{more && <li className="py-3">{more}</li>}</ul>;
}

function ResultLine({ p, inDeck, lead, note, warn, onAdd, onInspect, offerCommander = false }: { p: PrintingOut; inDeck: boolean; lead?: string; note: string | null; warn?: string | null; onAdd: (p: PrintingOut, board: Board) => void; onInspect: Inspect; offerCommander?: boolean }) {
  return (
    <li className="ruled flex items-center gap-3 py-1.5">
      {p.image_uri ? <img src={crop(p.image_uri)} alt="" loading="lazy" decoding="async" className="size-10 shrink-0 rounded-xs object-cover" /> : <span aria-hidden="true" className="size-10 shrink-0 rounded-xs border border-rule bg-paper-sunk" />}
      {lead && <span className="w-10 shrink-0 text-right text-sm voice-condensed font-bold tabular text-ink">{lead}</span>}
      <span className="flex min-w-0 flex-1 flex-col">
        <CardName p={p} onInspect={onInspect} />
        <span className="truncate text-xs tabular text-ink-muted">
          {[p.type_line?.split(' — ')[0], `${p.set_code.toUpperCase()} #${p.collector_number}`].filter(Boolean).join(' · ')}
          {note && <> · <span className={note.endsWith('unused') ? 'text-accent-ink' : ''}>{note}</span></>}
          {inDeck && <> · <span className="voice-semi text-ink">in deck</span></>}
        </span>
        {warn && <span className="truncate text-xs text-danger">{warn}</span>}
      </span>
      {offerCommander && (
        <Pressable onClick={() => onAdd(p, 'commander')} className="shrink-0 rounded-sm px-2 py-1 text-sm voice-semi text-accent-ink hover:bg-paper-sunk">
          As commander
        </Pressable>
      )}
      <Pressable aria-label={`Add ${p.name}`} onClick={() => onAdd(p, 'main')} className="touch-hit grid size-9 shrink-0 place-items-center rounded-sm text-xl text-accent-ink hover:bg-paper-sunk">+</Pressable>
    </li>
  );
}

// ---------- save review: the physical swap ----------

function SwapList({ swap }: { swap: NonNullable<PreviewOut['swap']> }) {
  const n = (ls: SwapLineOut[]) => ls.reduce((t, l) => t + l.qty, 0);
  return (
    <>
      <p>This deck is built, so saving moves cards in and out of it to match the new list.</p>
      <SwapGroup title={`Take out · ${n(swap.pull)}`} lines={swap.pull} note="These go back to your collection as unused copies." />
      <SwapGroup title={`Put in · ${n(swap.sleeve)}`} lines={swap.sleeve} note="Unused copies from your collection." />
      <SwapGroup title={`Missing · ${n(swap.short)}`} lines={swap.short} note="You have no unused copies — get these to finish the deck." tone="danger" />
    </>
  );
}

function SwapGroup({ title, lines, note, tone }: { title: string; lines: SwapLineOut[]; note: string; tone?: 'danger' }) {
  if (!lines.length) return null;
  const cards = lines.map((l) => fromPrinting(l.printing));
  return (
    <section className="flex flex-col gap-1">
      <h3 className={`border-b border-rule pb-0.5 text-sm voice-semi font-medium ${tone === 'danger' ? 'text-danger' : 'text-ink'}`}>{title}</h3>
      <p className="text-xs text-ink-muted">{note}</p>
      <ul className="max-h-36 overflow-y-auto text-sm">
        {lines.map((l, i) => (
          <li key={`${l.printing.scryfall_id}|${l.finish}`} className="flex gap-2 py-0.5">
            <CardRef card={cards[i]} list={cards} className={`${CARD_REF_NAME} flex-1`} />
            <span className="tabular text-ink-muted">{l.printing.set_code.toUpperCase()} · ×{l.qty}{l.finish === 'foil' ? ' ✦' : ''}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** The card name opens the inspector (bigger art, facts, your copies). */
function CardName({ p, onInspect, struck = false }: { p: PrintingOut; onInspect: Inspect; struck?: boolean }) {
  return (
    <Pressable
      onClick={() => onInspect(p)}
      className={`min-w-0 self-start truncate text-left text-md voice-semi font-medium text-ink underline-offset-4 decoration-rule-strong hover:underline focus-visible:underline ${struck ? 'line-through' : ''}`}
    >
      {p.name}
    </Pressable>
  );
}

// ---------- checks: format legality + bracket floor ----------

const FORMAT_NAME: Record<string, string> = { commander: 'Commander', brawl: 'Brawl', paupercommander: 'Pauper Commander', oathbreaker: 'Oathbreaker' };
const formatName = (f: string) => FORMAT_NAME[f] ?? f.charAt(0).toUpperCase() + f.slice(1);

const BRACKET_NAME: Record<number, string> = { 1: 'Exhibition', 2: 'Core', 3: 'Upgraded', 4: 'Optimized' };

/** Legality (Scryfall's per-format legality) and, for Commander, the bracket
 *  FLOOR from Wizards' published criteria. Advisory — never blocks saving. */
function DeckChecks({ slug, draft }: { slug: string; draft: Draft }) {
  const [combos, setCombos] = useState(false);
  const cards = useDebounced(draftCards(draft), 450);
  const q = useQuery(deckCheckQuery(slug, cards, combos));
  const r: CheckOut | undefined = q.data;
  const errors = r?.legality.violations.filter((v) => v.severity === 'error') ?? [];
  const b = r?.bracket;
  return (
    <div className="flex flex-col items-end">
      <dt className="text-ink-muted">Checks</dt>
      <dd>
        <Popover.Root>
          <Popover.Trigger className="cursor-pointer rounded-sm px-1 text-xl voice-condensed font-bold hover:bg-paper-sunk data-[state=open]:bg-paper-sunk" aria-label="Deck checks">
            {!r ? <span className="text-ink-muted">…</span> : !r.format ? <span className="text-ink-muted">No format</span> : (
              <>
                <span className={errors.length ? 'text-danger' : 'text-ink'}>{errors.length ? `${errors.length} issue${errors.length > 1 ? 's' : ''}` : 'Legal'}</span>
                {b?.suggested_bracket != null && <span className="text-ink"> · B{b.suggested_bracket}+</span>}
              </>
            )}
          </Popover.Trigger>
          <Popover.Portal>
            <Popover.Content align="end" sideOffset={6} collisionPadding={12} className="z-50 flex max-h-[70dvh] w-[min(24rem,calc(100vw-1.5rem))] flex-col gap-3 overflow-y-auto rounded-sm border border-chrome-line bg-chrome-raised p-3 text-sm text-on-chrome shadow-popover">
              {!r ? <p className="text-on-chrome-muted">Checking…</p> : (
                <>
                  <section className="flex flex-col gap-1">
                    <h3 className="voice-semi font-medium">{r.format ? `${errors.length ? 'Not legal' : 'Legal'} in ${formatName(r.format)}` : 'Legality not checked'}</h3>
                    {r.legality.violations.length === 0 && <p className="text-on-chrome-muted">No problems found.</p>}
                    <ul className="flex flex-col gap-1">
                      {r.legality.violations.map((v, i) => (
                        <li key={`${v.code}-${i}`} className={v.severity === 'error' ? 'text-danger' : 'text-on-chrome-muted'}>{v.message}</li>
                      ))}
                    </ul>
                  </section>
                  {b && (
                    <section className="flex flex-col gap-1 border-t border-chrome-line pt-2">
                      <h3 className="voice-semi font-medium">
                        {b.suggested_bracket != null ? `Bracket ${b.suggested_bracket} or higher · ${BRACKET_NAME[b.suggested_bracket]}` : 'Bracket needs a commander'}
                      </h3>
                      <p className="text-on-chrome-muted">
                        Wizards’ Commander Brackets are guidelines for talking about power, not rules. This is the lowest bracket the list allows by their published criteria; how strong it plays is still your call.
                      </p>
                      {b.game_changers.length > 0 && <p>Game Changers: {b.game_changers.join(', ')}</p>}
                      {b.mass_land_denial.length > 0 && <p>Mass land denial: {b.mass_land_denial.join(', ')}</p>}
                      {b.extra_turns.length > 0 && <p>Extra turns: {b.extra_turns.join(', ')}</p>}
                      {combos
                        ? <p className="text-on-chrome-muted">{b.spellbook_available ? `Two-card combos: ${b.two_card_combos}` : 'Commander Spellbook didn’t answer; combos not counted.'}</p>
                        : <Pressable onClick={() => setCombos(true)} className="self-start text-accent underline-offset-4 hover:underline">Also check two-card combos</Pressable>}
                    </section>
                  )}
                </>
              )}
            </Popover.Content>
          </Popover.Portal>
        </Popover.Root>
      </dd>
    </div>
  );
}
