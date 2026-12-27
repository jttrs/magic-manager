import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useId, useMemo, useState, type ReactNode } from 'react';
import { artSwapsQuery, artTagsQuery, invalidateCardTags } from '../../app/queries';
import { useJobAllowed } from '../../app/jobAccess';
import { useDebounced } from '../../app/useDebounced';
import { useJob } from '../../app/useJob';
import { Button } from '../../components/Button';
import { Pressable } from '../../components/controls/Pressable';
import { TextInput } from '../../components/controls/TextField';
import { Chevron } from '../../components/icons/Chevron';
import { ProgressRule } from '../../components/ProgressRule';
import { EmptyNote } from '../../components/States';
import type { ArtTagRefOut, PrintingOut } from '../../core/api';
import { artView, choiceFor, choiceNote, draftPrintingIds, isKeep, swapAllFree, wasPrinting, type ArtRow } from '../../core/artSwap';
import { restorePrinting, swapPrinting, type Draft, type PrintingPolicy } from '../../core/deckDraft';
import { fmtCount, fmtInt } from '../../core/format';
import { ADMIN_JOB_NOTE } from '../../core/jobs';
import { GroupHead } from '../../components/GroupHead';

const crop = (url: string) => url.replace('/normal/', '/art_crop/');
const QUICK = ['cat', 'moon', 'ocean', 'dragon', 'forest'];

type Edit = (fn: (d: Draft) => Draft) => void;
type Inspect = (p: PrintingOut, list?: readonly PrintingOut[]) => void;

/** Find cards → Art: pick a Scryfall Tagger art tag and put each card in the
 *  draft on an on-theme printing — yours with unused copies first, else the
 *  cheapest. A swapped card keeps that printing. Swaps only change the draft;
 *  Save writes them as usual. */
export function ArtSwapTab({ draft, policy, onEdit, onInspect, tag, onTag }: { draft: Draft; policy: PrintingPolicy; onEdit: Edit; onInspect: Inspect; tag: ArtTagRefOut | null; onTag: (t: ArtTagRefOut | null) => void }) {
  const sids = useDebounced(draftPrintingIds(draft), 400);
  const q = useQuery(artSwapsQuery(tag?.id ?? null, sids));
  const tagsQ = useQuery(artTagsQuery(''));
  // The answer for the current key is fresh; a kept-previous one only while it's for the same tag
  // (a quick pick names the tag by slug, whose label may differ — the answer carries its id).
  const fresh = q.data && tag && (!q.isPlaceholderData || q.data.tag.id === tag.id) ? q.data : undefined;
  const view = useMemo(() => artView(draft, fresh, policy), [draft, fresh, policy]);
  // Swap the quick pick's slug for the server's tag so the answer keeps matching.
  const answered = q.data?.tag;
  useEffect(() => {
    if (answered && fresh && tag && (answered.id !== tag.id || answered.label !== tag.label)) onTag({ id: answered.id, label: answered.label });
  }, [answered, fresh, tag, onTag]);

  if (tagsQ.data && !tagsQ.data.synced) return <SyncTags />;

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <TagPicker tag={tag} onTag={onTag} />
      {!tag ? (
        <p className="mx-4 mt-4 max-w-measure-narrow text-sm text-ink-muted">
          Pick an art theme and each card in the deck that has a printing with that art shows up here, on a printing you have unused, else the cheapest.
        </p>
      ) : q.isError ? (
        <p role="alert" className="mx-4 mt-4 text-sm text-danger">{(q.error as Error).message}</p>
      ) : !fresh ? (
        <p role="status" className="mx-4 mt-4 text-sm text-ink-muted">Looking for {tag.label} art…</p>
      ) : (
        <Results tag={tag} sids={sids} view={view} onEdit={onEdit} onInspect={onInspect} />
      )}
    </div>
  );
}

function TagPicker({ tag, onTag }: { tag: ArtTagRefOut | null; onTag: (t: ArtTagRefOut | null) => void }) {
  const id = useId();
  const [text, setText] = useState(tag?.label ?? '');
  // The server's label replaces a quick pick's slug; show it rather than treat it as an edit.
  const label = tag?.label;
  useEffect(() => {
    if (label) setText(label);
  }, [label]);
  const needle = useDebounced(text.trim(), 200);
  const editing = needle.length > 0 && needle !== tag?.label;
  const res = useQuery({ ...artTagsQuery(needle), enabled: editing });
  const choose = (t: ArtTagRefOut) => {
    setText(t.label);
    onTag({ id: t.id, label: t.label });
  };
  const hits = editing ? res.data?.tags ?? [] : [];
  return (
    <div className="mx-4 mt-3 flex flex-col gap-1.5">
      <label htmlFor={id} className="text-sm voice-semi text-ink-muted">Art theme</label>
      <TextInput
        tone="paper"
        id={id}
        type="search"
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          if (!e.target.value.trim()) onTag(null);
        }}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && hits[0]) choose(hits[0]);
        }}
        placeholder="cat, moon, ocean…"
        autoComplete="off"
        spellCheck={false}
        aria-describedby={`${id}-hint`}
      />
      <div id={`${id}-hint`} className={`flex flex-wrap items-center gap-1.5 ${editing || !tag ? 'min-h-8' : ''}`} aria-live="polite">
        {editing ? (
          res.isFetching && !res.data ? <span className="text-xs text-ink-muted">Looking…</span>
            : hits.length === 0 ? <span className="text-xs text-ink-muted">No art tag matches “{needle}”.</span>
              : hits.map((t) => (
                <Chip key={t.id} onClick={() => choose(t)} title={`${fmtInt(t.illustrations)} artworks tagged ${t.label}`}>
                  {t.label} <span className="tabular opacity-70">{fmtInt(t.illustrations)}</span>
                </Chip>
              ))
        ) : !tag ? (
          <>
            <span className="text-xs text-ink-muted">Try</span>
            {QUICK.map((s) => <Chip key={s} onClick={() => choose({ id: s, label: s })}>{s}</Chip>)}
          </>
        ) : null}
      </div>
    </div>
  );
}

function Chip({ children, onClick, title }: { children: ReactNode; onClick: () => void; title?: string }) {
  return (
    <Pressable onClick={onClick} title={title} className="inline-flex min-h-7 items-center gap-1 rounded-pill border border-rule px-2.5 text-sm text-ink hover:border-rule-strong hover:bg-paper-sunk focus-visible:border-accent">
      {children}
    </Pressable>
  );
}

function Results({ tag, sids, view, onEdit, onInspect }: { tag: ArtTagRefOut; sids: string[]; view: ReturnType<typeof artView>; onEdit: Edit; onInspect: Inspect }) {
  const total = view.swap.length + view.onTheme.length + view.none.length;
  // Stepping goes through the printings each line shows, top to bottom.
  const inList = [...view.swap, ...view.onTheme].flatMap((r) => { const t = r.status === 'swap' ? r.pick : r.row.printing; return t ? [t] : []; });
  const inspectIn: Inspect = (p) => onInspect(p, inList);
  return (
    <>
      <div className="mx-4 mt-1 flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-rule pb-2">
        <p className="min-w-0 flex-1 text-sm text-ink-muted" aria-live="polite">
          <b className="voice-semi font-medium text-ink">{fmtInt(view.onTheme.length)}</b> of {fmtCount(total, 'card')} on theme
          {view.swap.length > 0 && <> · <b className="voice-semi font-medium text-ink">{fmtInt(view.swap.length)}</b> can swap</>}
        </p>
        <Button tone="paper" disabled={view.freeSwaps === 0} onClick={() => onEdit((d) => swapAllFree(d, view))} title="Swap every card whose on-theme printing you have unused">
          Swap all unused · {fmtInt(view.freeSwaps)}
        </Button>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 pb-8 [scrollbar-gutter:stable]">
        {total > 0 && view.swap.length === 0 && view.onTheme.length === 0 && (
          <p className="mt-4 text-sm text-ink-muted">No card in this deck has a {tag.label} printing in your catalog yet.</p>
        )}
        <Group title="Can swap" count={view.swap.length}>
          {view.swap.map((r) => <ArtLine key={r.row.key} r={r} onEdit={onEdit} onInspect={inspectIn} />)}
        </Group>
        <Group title="On theme" count={view.onTheme.length}>
          {view.onTheme.map((r) => <ArtLine key={r.row.key} r={r} onEdit={onEdit} onInspect={inspectIn} />)}
        </Group>
        <Lookup key={tag.id} tag={tag} sids={sids} without={view.none.length} />
      </div>
    </>
  );
}

function Group({ title, count, children }: { title: string; count: number; children: ReactNode }) {
  const id = useId();
  if (!count) return null;
  return (
    <section aria-labelledby={id}>
      <GroupHead as="h3" id={id} label={title} meta={count} />
      <ul>{children}</ul>
    </section>
  );
}

function Thumb({ p, size }: { p: PrintingOut; size: 'sm' | 'md' }) {
  const box = size === 'md' ? 'h-11 w-16' : 'h-8 w-11 opacity-70';
  return p.image_uri
    ? <img src={crop(p.image_uri)} alt="" loading="lazy" decoding="async" className={`${box} shrink-0 rounded-xs object-cover`} />
    : <span aria-hidden="true" className={`${box} shrink-0 rounded-xs border border-rule bg-paper-sunk`} />;
}

const where = (p: PrintingOut) => `${p.set_code.toUpperCase()} #${p.collector_number}`;

function ArtLine({ r, onEdit, onInspect }: { r: ArtRow; onEdit: Edit; onInspect: Inspect }) {
  const [open, setOpen] = useState(false);
  const cur = r.row.printing;
  const target = r.status === 'swap' ? r.pick : cur;
  const others = r.candidates.filter((c) => c.scryfall_id !== target?.scryfall_id);
  const listId = useId();
  if (!target) return null;
  const swapTo = (p: PrintingOut) => onEdit((d) => swapPrinting(d, r.row.key, p, p.scryfall_id === cur.scryfall_id ? undefined : choiceFor(r, p).finish));
  const keep = isKeep(r);
  const note = (p: PrintingOut) => {
    const c = choiceFor(r, p);
    return { text: choiceNote(p, c.covered ? c.free : 0), free: c.covered };
  };
  const was = wasPrinting(r.row);
  return (
    <li className="ruled py-1.5">
      <div className="flex items-center gap-2">
        {r.status === 'swap' && !keep && (
          <>
            <Thumb p={cur} size="sm" />
            <Chevron dir="right" className="size-3.5 shrink-0 text-ink-muted" />
          </>
        )}
        <Pressable onClick={() => onInspect(target)} className="shrink-0 rounded-xs" aria-label={`Inspect ${target.name}, ${where(target)}`}>
          <Thumb p={target} size="md" />
        </Pressable>
        <span className="flex min-w-0 flex-1 flex-col">
          <span className="truncate text-md voice-semi font-medium text-ink">{cur.name}{r.row.count > 1 && <span className="tabular text-ink-muted"> ×{r.row.count}</span>}</span>
          <span className="truncate text-xs tabular text-ink-muted">
            {where(target)} · <span className={note(target).free ? 'text-accent-ink' : ''}>{note(target).text}</span>
            {r.status === 'swapped' && was && <> · <span className="voice-semi text-accent-ink">was {where(was)}</span></>}
          </span>
          {others.length > 0 && (
            <Pressable aria-expanded={open} aria-controls={listId} onClick={() => setOpen((o) => !o)} className="-ml-1 inline-flex items-center gap-0.5 self-start rounded-xs px-1 text-xs voice-semi text-ink-muted hover:bg-paper-sunk hover:text-ink">
              {others.length} other {others.length === 1 ? 'printing' : 'printings'} <Chevron dir={open ? 'up' : 'down'} className="size-3" />
            </Pressable>
          )}
        </span>
        {r.status === 'swap' && (
          <Pressable onClick={() => swapTo(target)} aria-label={keep ? `Keep ${cur.name} ${where(target)}` : `Swap ${cur.name} to ${where(target)}`} className="shrink-0 rounded-sm px-2 py-1 text-sm voice-semi text-accent-ink hover:bg-paper-sunk">{keep ? 'Keep' : 'Swap'}</Pressable>
        )}
        {r.status === 'swapped' && (
          <Pressable onClick={() => onEdit((d) => restorePrinting(d, r.row.key))} aria-label={`Undo swap of ${cur.name}`} className="shrink-0 rounded-sm px-2 py-1 text-sm voice-semi text-ink-muted hover:bg-paper-sunk hover:text-ink">Undo</Pressable>
        )}
      </div>
      {open && (
        <ul id={listId} aria-label={`Other ${cur.name} printings with this art`} className="mt-1.5 flex gap-2 overflow-x-auto pb-1 pl-[calc(2.75rem+1.375rem)]">
          {others.map((p) => (
            <li key={p.scryfall_id} className="shrink-0">
              <Pressable onClick={() => { swapTo(p); setOpen(false); }} aria-label={`Use ${where(p)}, ${note(p).text}`} className="flex w-24 flex-col gap-0.5 rounded-sm p-1 text-left hover:bg-paper-sunk focus-visible:bg-paper-sunk">
                {p.image_uri ? <img src={crop(p.image_uri)} alt="" loading="lazy" decoding="async" className="h-16 w-full rounded-xs object-cover" /> : <span aria-hidden="true" className="h-16 w-full rounded-xs border border-rule bg-paper-sunk" />}
                <span className="truncate text-xs tabular text-ink">{where(p)}</span>
                <span className={`truncate text-xs tabular ${note(p).free ? 'text-accent-ink' : 'text-ink-muted'}`}>{note(p).text}</span>
              </Pressable>
            </li>
          ))}
        </ul>
      )}
    </li>
  );
}

/** Cards without a local on-theme printing, and the way to ask Scryfall for more (the `art.lookup` job). */
function Lookup({ tag, sids, without }: { tag: ArtTagRefOut; sids: string[]; without: number }) {
  const qc = useQueryClient();
  const { live, start } = useJob();
  const [err, setErr] = useState<string | null>(null);
  const busy = Boolean(live && live.status !== 'succeeded' && live.status !== 'failed');
  useEffect(() => {
    if (live?.status === 'succeeded') void qc.invalidateQueries({ queryKey: ['art', 'swaps'] });
  }, [live?.status, qc]);
  const allowed = useJobAllowed('art.lookup');
  const run = async () => {
    setErr(await start('art.lookup', { tag: tag.id, cards: sids.map((scryfall_id) => ({ scryfall_id, board: 'main', finish: 'either', count: 1 })) }));
  };
  const found = (live?.artifacts as { label: string; data: { added: number } }[] | undefined)?.find((a) => a.label === 'lookup')?.data;
  const failed = err ?? (live?.status === 'failed' ? live.error ?? 'the look-up failed' : null);
  const msg = failed ? `Couldn’t reach Scryfall: ${failed}`
    : live?.status === 'succeeded' && found ? (found.added ? `Found ${fmtCount(found.added, 'more printing')}.` : 'Scryfall has nothing new for these cards.')
      : null;
  return (
    <div className="mt-4 flex flex-col gap-2 border-t border-rule pt-3 text-sm text-ink-muted">
      {without > 0 && <p>{fmtCount(without, 'card')} {without === 1 ? 'has' : 'have'} no {tag.label} printing in your catalog.</p>}
      <div className="flex flex-wrap items-center gap-3">
        {allowed
          ? <Button tone="paper" disabled={busy} onClick={run}>{busy ? 'Looking for more…' : 'Look for more printings'}</Button>
          : <span>{ADMIN_JOB_NOTE}</span>}
        {msg && <span role={failed ? 'alert' : 'status'} className={failed ? 'text-danger' : ''}>{msg}</span>}
      </div>
    </div>
  );
}

/** Art tags aren't loaded yet: one click runs the tag sync job. */
function SyncTags() {
  const qc = useQueryClient();
  const { live, start } = useJob();
  const [err, setErr] = useState<string | null>(null);
  const running = Boolean(live && live.status !== 'succeeded' && live.status !== 'failed');
  const allowed = useJobAllowed('cards.sync_tags');
  useEffect(() => {
    if (live?.status === 'succeeded' || live?.status === 'failed') void invalidateCardTags(qc);
  }, [live?.status, qc]);
  if (!allowed) {
    return <EmptyNote title="Art themes aren’t loaded yet">Art themes come from Scryfall’s tags. {ADMIN_JOB_NOTE}</EmptyNote>;
  }
  return (
    <EmptyNote title="Art themes aren’t loaded yet">
      <span className="flex flex-col items-start gap-3">
        <span>Art themes come from Scryfall’s tags. Load them once (a few minutes) to find on-theme printings.</span>
        <Button tone="paper" emphasis="primary" disabled={running} onClick={async () => setErr(await start('cards.sync_tags', { refresh: false }))}>
          {running ? 'Loading art themes…' : 'Load art themes'}
        </Button>
        {live && running && <ProgressRule label="Loading art tags" done={live.done} total={live.total} message={live.log.at(-1)?.msg} verb="Loading" />}
        {(err || live?.error) && <span role="alert" className="text-danger">{err ?? live?.error}</span>}
      </span>
    </EmptyNote>
  );
}
