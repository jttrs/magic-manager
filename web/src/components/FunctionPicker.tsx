import { useQuery } from '@tanstack/react-query';
import { Popover } from 'radix-ui';
import { useId, useMemo, useState } from 'react';
import { cardFunctionsQuery } from '../app/queries';
import { choiceSummary, functionLabels, NO_CHOICE, searchFunctions, type FunctionChoice, type FunctionMatch } from '../core/cardFunctions';
import { fmtInt } from '../core/format';
import { Button } from './Button';
import { Check } from './controls/Check';
import { triggerClass } from './controls/fieldClass';
import { RailField } from './controls/RailField';
import { menuPanelClass } from './controls/surfaces';
import { TextInput } from './controls/TextField';
import { CaretMark } from './icons/marks';
import { InfoTip } from './InfoTip';
import { Segmented } from './Sidebar';

const INDENT = ['pl-3', 'pl-8', 'pl-13'] as const;

/** Pick what a card's text does (the card-function catalog): families open one at a time,
 *  typing searches them all. Two or more choices offer *Any* / *All*. */
export function FunctionPicker({ value, onChange, tone = 'chrome' }: {
  value: FunctionChoice;
  onChange: (v: FunctionChoice) => void;
  tone?: 'chrome' | 'paper';
}) {
  const id = useId();
  const [text, setText] = useState('');
  const q = useQuery(cardFunctionsQuery());
  const families = useMemo(() => q.data?.families ?? [], [q.data]);
  const labels = useMemo(() => functionLabels(families), [families]);
  const shown = useMemo(() => searchFunctions(families, text), [families, text]);
  const chosen = new Set(value.ids);
  const gone = q.data?.synced ? value.ids.filter((x) => !labels.has(x)) : [];
  const searching = text.trim().length > 0;
  const toggle = (fn: string) => onChange({ ...value, ids: chosen.has(fn) ? value.ids.filter((x) => x !== fn) : [...value.ids, fn] });
  const row = (fn: string, label: string, pad: string, owned: number | null, about?: string) => (
    <label key={fn} title={about} className={`flex cursor-pointer items-start gap-2.5 py-1.5 pr-3 text-sm hover:bg-chrome-line ${pad}`}>
      <Check checked={chosen.has(fn)} onChange={() => toggle(fn)} />
      <span className="min-w-0 flex-1">{label}</span>
      {owned != null && <span className="tabular text-xs text-on-chrome-muted">{fmtInt(owned)}</span>}
    </label>
  );

  return (
    <RailField
      label="Card functions"
      labelId={`${id}-l`}
      tone={tone}
      extra={
        <InfoTip label="What are card functions?" tone={tone}>
          What a card does, worked out from <b>its own rules text</b>. A function includes its more specific ones, and the number beside each is how many different cards you <b>own</b> that do it.
        </InfoTip>
      }
    >
      <Popover.Root onOpenChange={(o) => { if (!o) setText(''); }}>
        <Popover.Trigger aria-labelledby={`${id}-l ${id}-s`} className={triggerClass(tone)}>
          <span id={`${id}-s`} className={`min-w-0 flex-1 truncate ${value.ids.length ? '' : tone === 'paper' ? 'text-ink-muted' : 'text-on-chrome-muted'}`}>
            {q.isPending && value.ids.length ? 'Loading…' : choiceSummary(value.ids, labels)}
          </span>
          <CaretMark className={`size-icon-sm shrink-0 ${tone === 'paper' ? 'text-ink-muted' : 'text-on-chrome-muted'}`} />
        </Popover.Trigger>
        <Popover.Portal>
          <Popover.Content
            align="start"
            sideOffset={4}
            collisionPadding={12}
            className={`flex max-h-[min(32rem,75dvh)] w-[max(var(--radix-popover-trigger-width),20rem)] max-w-[calc(100vw-1.5rem)] flex-col focus:outline-none ${menuPanelClass}`}
          >
            <div className="flex flex-col gap-2 border-b border-chrome-line p-2">
              <TextInput
                type="search"
                aria-label="Search card functions"
                placeholder="Search: board wipe, sacrifice…"
                autoComplete="off"
                spellCheck={false}
                value={text}
                onChange={(e) => setText(e.target.value)}
              />
              {value.ids.length > 1 && (
                <Segmented<FunctionMatch>
                  label="Match"
                  value={value.match}
                  onChange={(match) => onChange({ ...value, match })}
                  options={[{ value: 'any', label: 'Does any' }, { value: 'all', label: 'Does all' }]}
                />
              )}
              <div className="flex gap-3 text-xs">
                {value.ids.length > 0 && <Button emphasis="link" onClick={() => onChange(NO_CHOICE)}>Clear</Button>}
                <span className="ml-auto tabular text-on-chrome-muted">{value.ids.length ? `${value.ids.length} chosen` : 'Any'}</span>
              </div>
            </div>
            <div className="min-h-0 overflow-y-auto overscroll-contain py-1">
              {q.isPending && <p role="status" className="px-3 py-1.5 text-sm text-on-chrome-muted">Loading…</p>}
              {q.isError && <p role="alert" className="px-3 py-1.5 text-sm text-danger">Couldn’t load the functions: {(q.error as Error).message}</p>}
              {q.data?.synced === false && <p className="px-3 py-1.5 text-sm text-on-chrome-muted">No card functions stored yet: run “Sync card functions” in Jobs.</p>}
              {q.data?.synced && shown.length === 0 && <p role="status" className="px-3 py-1.5 text-sm text-on-chrome-muted">No function matches “{text.trim()}”.</p>}
              {gone.map((x) => row(x, `${x} (no longer exists)`, INDENT[0], null))}
              {shown.map((fam) => {
                const picked = fam.functions.filter((f) => chosen.has(f.id)).length;
                return (
                  // Remounted when a search starts or ends, so each search opens on its results.
                  <details key={`${fam.id}-${searching}`} className="group/fam" open={searching || undefined}>
                    <summary className="flex cursor-pointer list-none items-center gap-2 px-3 [&::-webkit-details-marker]:hidden py-1.5 text-sm voice-semi hover:bg-chrome-line">
                      <CaretMark className="size-icon-sm shrink-0 -rotate-90 text-on-chrome-muted transition-transform ease-guide group-open/fam:rotate-0" />
                      <span className="min-w-0 flex-1">{fam.label}</span>
                      <span className="tabular text-xs text-on-chrome-muted">{picked ? `${picked} chosen` : ''}</span>
                    </summary>
                    {fam.functions.map((f) => row(f.id, f.label, INDENT[searching ? 0 : Math.min(f.depth, INDENT.length - 1)]!, f.owned, f.about))}
                  </details>
                );
              })}
            </div>
          </Popover.Content>
        </Popover.Portal>
      </Popover.Root>
    </RailField>
  );
}
