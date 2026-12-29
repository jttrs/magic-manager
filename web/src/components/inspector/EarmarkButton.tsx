import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Popover, ToggleGroup } from 'radix-ui';
import { useEffect, useRef, useState } from 'react';
import { cardEarmarksQuery, decksQuery, unwrap } from '../../app/queries';
import { cardEarmarkRemove, cardEarmarkSave, type CardEarmarkIn, type CardEarmarkOut } from '../../core/api';
import { findEarmark, REASON_LABEL, type EarmarkReason } from '../../core/cardEarmarks';
import type { GuideCard } from '../../core/guideCard';
import { Button } from '../Button';
import { Check } from '../controls/Check';
import { SelectInput } from '../controls/Select';
import { paperPopoverClass } from '../controls/surfaces';
import { TextInput } from '../controls/TextField';
import { CaretMark, EarmarkMark } from '../icons/marks';

type Draft = Omit<CardEarmarkIn, 'card'>;
const fromMark = (m: CardEarmarkOut): Draft => ({ printing: m.scryfall_id, finish: m.finish, reason: m.reason, deck: m.deck_slug, note: m.note });

/** Saves and removes run one after another, in the order pressed. */
const SCOPE = { id: 'card-earmark' };

/** The inspector's earmark button: mark a card you're interested in (owned or not) in one
 *  press; once marked it opens the details — why (to collect, or a deck idea, optionally for
 *  one deck), a preferred printing, a note — and Remove. Every change saves at once. */
export function EarmarkButton({ card }: { card: GuideCard }) {
  const qc = useQueryClient();
  const list = useQuery(cardEarmarksQuery());
  const hit = findEarmark(list.data, card.name);
  const mark = hit?.earmark;
  const [open, setOpen] = useState(false);
  const [error, setError] = useState('');
  // Set by Remove: a late save (the note saving as its field closes) must not bring it back.
  const removed = useRef(false);
  // Only the earmark list is waited for: a Collection refetch can be slow, and the next save queues behind this.
  const done = () => {
    void qc.invalidateQueries({ queryKey: ['collection'] });
    return qc.invalidateQueries({ queryKey: ['cardEarmarks'] });
  };
  const save = useMutation({
    scope: SCOPE,
    mutationFn: async (d: Draft) => unwrap(await cardEarmarkSave({ body: { card: card.scryfallId ?? card.name, ...d } })),
    onMutate: () => setError(''),
    onError: (e) => setError((e as Error).message),
    onSettled: done,
  });
  const remove = useMutation({
    scope: SCOPE,
    mutationFn: async (oracleId: string) => unwrap(await cardEarmarkRemove({ path: { oracle_id: oracleId } })),
    onMutate: () => setError(''),
    onError: (e) => {
      removed.current = false;
      setError((e as Error).message);
    },
    onSuccess: () => setOpen(false),
    onSettled: done,
  });
  const busy = save.isPending || remove.isPending;
  const cur: Draft = mark ? fromMark(mark) : {};
  const change = (patch: Partial<Draft>) => {
    if (!removed.current) save.mutate({ ...cur, ...patch });
  };
  const here = card.scryfallId && card.setCode ? `${card.setCode.toUpperCase()} #${card.cn}` : null;
  const prefersHere = Boolean(mark?.scryfall_id && mark.scryfall_id === card.scryfallId);
  const shown = open && Boolean(mark);
  const alert = error && <p role="alert" className="text-sm text-danger">{error}</p>;

  return (
    <div className="flex min-w-0 flex-1 flex-col gap-1">
      <Popover.Root open={shown} onOpenChange={setOpen}>
        <Popover.Trigger asChild>
          <Button
            tone="paper"
            emphasis={mark ? 'primary' : 'quiet'}
            title={mark ? undefined : 'Save this card for later: to collect, or for a deck idea'}
            disabled={list.isPending}
            aria-disabled={!mark && busy}
            // Not yet earmarked it is a plain button: the press saves and opens nothing.
            {...(mark ? {} : { 'aria-haspopup': undefined, 'aria-expanded': undefined, 'aria-controls': undefined })}
            onClick={(e) => {
              if (mark) return;
              e.preventDefault();
              if (busy) return;
              removed.current = false;
              save.mutate({});
            }}
            className="w-full min-w-0 max-sm:gap-1 max-sm:px-1 max-sm:text-xs"
          >
            {/* Phones: the filled button already says so, and the words need the room. */}
            <EarmarkMark on={Boolean(mark)} className={`size-icon-sm shrink-0 ${mark ? 'max-sm:hidden' : ''}`} />
            {mark ? 'Earmarked' : 'Earmark'}
            {mark && <CaretMark className="size-icon-xs shrink-0" />}
          </Button>
        </Popover.Trigger>
        {mark && (
          <Popover.Portal>
            <Popover.Content
              aria-label="Earmark details"
              align="start"
              sideOffset={6}
              collisionPadding={12}
              className={`${paperPopoverClass} flex max-h-[var(--radix-popover-content-available-height)] w-[min(19rem,calc(100vw-1.5rem))] flex-col gap-2 overflow-y-auto p-3 text-sm`}
            >
              <ToggleGroup.Root
                type="single"
                value={mark.reason ?? ''}
                onValueChange={(v) => change({ reason: (v || null) as EarmarkReason | null, deck: v === 'deck' ? cur.deck : null })}
                aria-label="Why"
                className="inline-grid grid-flow-col self-start rounded-sm border border-rule p-0.5"
              >
                {(Object.keys(REASON_LABEL) as EarmarkReason[]).map((r) => (
                  <ToggleGroup.Item key={r} value={r} disabled={busy} className="min-h-8 cursor-pointer rounded-xs px-2.5 text-xs voice-semi text-ink-muted hover:text-ink data-[state=on]:bg-paper-sunk data-[state=on]:text-ink">
                    {REASON_LABEL[r]}
                  </ToggleGroup.Item>
                ))}
              </ToggleGroup.Root>
              {mark.reason === 'deck' && <DeckPick value={mark.deck_slug} disabled={busy} onChange={(deck) => change({ deck })} />}
              {here && (
                <Check
                  checked={prefersHere}
                  disabled={busy}
                  onChange={(on) => change(on ? { printing: card.scryfallId, finish: null } : { printing: null, finish: null })}
                >
                  Prefer this printing ({here})
                </Check>
              )}
              {mark.scryfall_id && !prefersHere && <p className="text-xs text-ink-muted">Prefers another printing.</p>}
              {prefersHere && card.finishes?.includes('foil') && card.finishes.includes('nonfoil') && (
                <Check checked={mark.finish === 'foil'} disabled={busy} onChange={(on) => change({ finish: on ? 'foil' : 'nonfoil' })}>
                  Foil
                </Check>
              )}
              <NoteField key={mark.updated_at} value={mark.note ?? ''} disabled={busy} onSave={(note) => change({ note: note || null })} />
              {alert}
              <div className="flex justify-end border-t border-rule pt-2">
                {/* Not held back by a save in flight (the note saves as you press this): they queue. */}
                <Button
                  tone="paper"
                  emphasis="danger"
                  disabled={remove.isPending}
                  onClick={() => {
                    removed.current = true;
                    remove.mutate(mark.oracle_id);
                  }}
                >
                  Remove earmark
                </Button>
              </div>
            </Popover.Content>
          </Popover.Portal>
        )}
      </Popover.Root>
      {!shown && alert}
    </div>
  );
}

function DeckPick({ value, disabled, onChange }: { value: string | null; disabled: boolean; onChange: (slug: string | null) => void }) {
  const q = useQuery(decksQuery());
  const decks = (q.data ?? []).filter((d) => d.origin !== 'precon').sort((a, b) => a.name.localeCompare(b.name));
  return (
    <label className="flex flex-col gap-1 text-ink-muted">
      For deck
      <SelectInput value={value ?? ''} disabled={disabled} onChange={(e) => onChange(e.target.value || null)}>
        <option value="">Any deck</option>
        {decks.map((d) => <option key={d.slug} value={d.slug}>{d.name}</option>)}
      </SelectInput>
    </label>
  );
}

function NoteField({ value, disabled, onSave }: { value: string; disabled: boolean; onSave: (v: string) => void }) {
  const [text, setText] = useState(value);
  const commit = () => text.trim() !== value && onSave(text.trim());
  // Closing the inspector (Escape) unmounts the field without a blur: save what was typed then.
  const latest = useRef({ text, value, onSave });
  useEffect(() => {
    latest.current = { text, value, onSave };
  });
  useEffect(() => () => {
    const l = latest.current;
    if (l.text.trim() !== l.value) l.onSave(l.text.trim());
  }, []);
  return (
    <label className="flex flex-col gap-1 text-ink-muted">
      Note
      <TextInput
        tone="paper"
        value={text}
        maxLength={500}
        disabled={disabled}
        placeholder="Why it caught your eye"
        onChange={(e) => setText(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => e.key === 'Enter' && commit()}
      />
    </label>
  );
}
