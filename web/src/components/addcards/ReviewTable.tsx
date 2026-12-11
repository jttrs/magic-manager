import { useMemo } from 'react';
import { ToggleGroup } from 'radix-ui';
import { chosenPrinting, sourceLine, type Finish, type ReviewLine } from '../../core/ingest';
import { fmtUsd } from '../../core/format';
import { fromPrinting, type GuideCard } from '../../core/guideCard';
import { CardRef } from '../CardRef';
import { CARD_REF_NAME } from '../cardRefClass';
import { Check } from '../controls/Check';
import { NumberField } from '../controls/TextField';
import { CloseMark } from '../icons/marks';
import { IconAction } from '../IconAction';
import { PrintingPicker, PrintingThumb } from './PrintingPicker';

type Patch = Partial<Pick<ReviewLine, 'qty' | 'finish' | 'chosen' | 'include'>>;

const FINISH_LABEL: Record<Finish, string> = { nonfoil: 'Nonfoil', foil: 'Foil' };

/** The checklist every add-cards mode ends in: one ruled row per line, with the
 *  printing, finish and count editable and a checkbox to leave a line out.
 *  Wide containers lay every row on the list's own column tracks (rows are subgrids),
 *  so printing, finish, price and count line up down the list whatever each row holds. */
export function ReviewTable({ lines, onChange, onRemove, label }: { lines: ReviewLine[]; onChange: (key: string, patch: Patch) => void; onRemove?: (key: string) => void; label: string }) {
  // A line's name opens the card inspector once a printing is chosen; the inspector steps
  // through every chosen printing in list order.
  const cards = useMemo(() => new Map(lines.flatMap((l) => {
    const p = chosenPrinting(l);
    return p ? [[l.key, fromPrinting(p)] as const] : [];
  })), [lines]);
  const list = useMemo(() => [...cards.values()], [cards]);
  return (
    <ul aria-label={label} className="flex flex-col @[44rem]:grid @[44rem]:grid-cols-[auto_auto_minmax(0,1fr)_minmax(0,15rem)_auto_auto_auto] @[44rem]:gap-x-3">
      {lines.map((l) => (
        <ReviewRow key={l.key} line={l} card={cards.get(l.key)} list={list} onChange={(p) => onChange(l.key, p)} onRemove={onRemove ? () => onRemove(l.key) : undefined} />
      ))}
    </ul>
  );
}

function ReviewRow({ line: l, card, list, onChange, onRemove }: { line: ReviewLine; card?: GuideCard; list: readonly GuideCard[]; onChange: (p: Patch) => void; onRemove?: () => void }) {
  const p = chosenPrinting(l);
  const dead = l.status === 'unresolved';
  const unit = p ? (l.finish === 'foil' ? p.price_usd_foil : p.price_usd) : null;
  const source = sourceLine(l);
  return (
    <li className={`ruled grid grid-cols-[auto_auto_minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1.5 py-2 @[44rem]:col-span-full @[44rem]:grid-cols-subgrid ${!l.include ? 'opacity-55' : ''}`}>
      <label className="-m-2 grid size-9 cursor-pointer place-items-center has-disabled:cursor-default">
        <Check
          checked={l.include}
          disabled={dead}
          onChange={(include) => onChange({ include })}
          aria-label={`Include ${l.name}`}
        />
      </label>
      <PrintingThumb p={p} />
      <div className="min-w-0">
        <p className="flex min-w-0 items-baseline gap-2">
          {card
            ? <CardRef card={card} list={list} className={`${CARD_REF_NAME} text-md voice-semi font-medium`}>{l.name}</CardRef>
            : <span className="truncate text-md voice-semi font-medium text-ink">{l.name}</span>}
          {l.status === 'ambiguous' && <span className="shrink-0 text-2xs voice-condensed uppercase tracking-caps text-accent-ink">Best guess</span>}
          {dead && <span className="shrink-0 text-2xs voice-condensed uppercase tracking-caps text-danger">Not found</span>}
        </p>
        {source && <p className="truncate text-xs text-ink-muted" title={source}>{source}</p>}
      </div>
      {/* Narrow: count on the name line, printing · finish · price on a line under it.
          Wide: every cell takes its column on the list's shared tracks. */}
      {!dead && (
        <>
          <span className="flex items-center gap-2 @[44rem]:col-start-7 @[44rem]:row-start-1">
            <NumberField
              min={1}
              max={9999}
              value={l.qty}
              onChange={(qty) => onChange({ qty })}
              aria-label={`Copies of ${l.name}`}
            />
            {onRemove && (
              <IconAction label={`Remove ${l.name}`} Icon={CloseMark} onClick={onRemove} />
            )}
          </span>
          <div className="col-span-full flex min-w-0 items-center gap-2 pl-7 @[44rem]:contents">
            <span className="min-w-0 @[44rem]:col-start-4 @[44rem]:row-start-1"><PrintingPicker name={l.name} candidates={l.candidates} value={l.chosen} onChange={(chosen) => onChange({ chosen })} /></span>
            <span className="w-26 shrink-0 @[44rem]:col-start-5 @[44rem]:row-start-1"><FinishToggle name={l.name} finishes={(p?.finishes ?? ['nonfoil']) as Finish[]} value={l.finish} onChange={(finish) => onChange({ finish })} /></span>
            <span className="ml-auto w-14 shrink-0 text-right text-xs tabular text-ink-muted @[44rem]:col-start-6 @[44rem]:row-start-1 @[44rem]:ml-0">{fmtUsd(unit)}</span>
          </div>
        </>
      )}
    </li>
  );
}

function FinishToggle({ name, finishes, value, onChange }: { name: string; finishes: Finish[]; value: Finish; onChange: (f: Finish) => void }) {
  // The cell is one fixed width (w-26, the toggle's width; set by the row); a one-finish note sits in the
  // toggle's box (same border inset + item padding) so its text starts where the toggle's does.
  if (finishes.length < 2) {
    return (
      <span className="inline-flex min-h-control items-center border border-transparent p-0.5">
        <span className="px-2.5 text-xs voice-semi text-ink-muted">{FINISH_LABEL[finishes[0] ?? 'nonfoil']} only</span>
      </span>
    );
  }
  return (
    <ToggleGroup.Root
      type="single"
      value={value}
      onValueChange={(v) => v && onChange(v as Finish)}
      aria-label={`Finish of ${name}`}
      className="inline-grid grid-flow-col rounded-sm border border-rule p-0.5"
    >
      {finishes.map((f) => (
        <ToggleGroup.Item
          key={f}
          value={f}
          className="min-h-8 cursor-pointer rounded-xs px-2.5 text-xs voice-semi text-ink-muted transition-colors ease-guide hover:text-ink data-[state=on]:bg-paper-sunk data-[state=on]:text-ink"
        >
          {FINISH_LABEL[f]}
        </ToggleGroup.Item>
      ))}
    </ToggleGroup.Root>
  );
}
