import { useQuery } from '@tanstack/react-query';
import { Dialog } from 'radix-ui';
import { useId, useMemo, useState, type ReactNode } from 'react';
import { collectionTrendQuery } from '../../app/queries';
import { Button } from '../../components/Button';
import { dialogContentClass, dialogOverlayClass, dialogTitleClass } from '../../components/controls/surfaces';
import { PriceLines } from '../../components/PriceLines';
import { SettingsChoice } from '../../components/settings/SettingsControls';
import type { CollectionTrendOut } from '../../core/api';
import { fmtInt } from '../../core/format';
import { changeText, fmtPriceDay, PRICE_WINDOWS, priceChart, type PriceWindow } from '../../core/priceChart';

/** What the copies you own in the shown set families were worth over time. */
export function CollectionPriceDialog({ trigger, families, name }: { trigger: ReactNode; families: string[]; name: string }) {
  return (
    <Dialog.Root>
      <Dialog.Trigger asChild>{trigger}</Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className={dialogOverlayClass} />
        <Dialog.Content className={dialogContentClass('md')}>
          <div className="flex items-start gap-3">
            <Dialog.Title className={`${dialogTitleClass} flex-1`}>Price history</Dialog.Title>
            <Dialog.Close aria-label="Close" className="grid size-8 shrink-0 cursor-pointer place-items-center rounded-sm text-xl text-ink-muted hover:bg-paper-sunk hover:text-ink">×</Dialog.Close>
          </div>
          <Dialog.Description className="text-sm text-ink-muted">
            <span className="text-ink">{name}</span>: every copy you own now, at each date’s prices. Only the set family filter applies here.
          </Dialog.Description>
          <Trend families={families} />
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

function Trend({ families }: { families: string[] }) {
  const label = useId();
  const [window, setWindow] = useState<PriceWindow>('1y');
  const q = useQuery(collectionTrendQuery(families, window));
  const chart = useMemo(() => (q.data ? priceChart([{ key: 'value', label: 'Total value', points: q.data.points }]) : null), [q.data]);
  return (
    <>
      <div className="flex items-center gap-3">
        <span id={label} className="text-sm voice-semi text-ink-muted">Period</span>
        <SettingsChoice<PriceWindow> labelId={label} value={window} onChange={setWindow} options={PRICE_WINDOWS} />
      </div>
      {q.isPending ? (
        <p role="status" className="text-sm text-ink-muted">Adding up your cards…</p>
      ) : q.isError ? (
        <p role="alert" className="text-sm text-danger">
          Couldn’t load the price history: {(q.error as Error).message}{' '}
          <Button tone="paper" emphasis="link" onClick={() => void q.refetch()}>Try again</Button>
        </p>
      ) : !chart ? (
        <p className="text-sm text-ink-muted">{q.data.printings ? 'No past prices for these cards yet.' : 'You don’t own any cards here.'}</p>
      ) : (
        <div className={`flex flex-col gap-3 ${q.isPlaceholderData ? 'opacity-60' : ''}`} aria-busy={q.isPlaceholderData}>
          <Change t={q.data} />
          <PriceLines chart={chart} what="Your copies" />
          <Basis t={q.data} />
        </div>
      )}
    </>
  );
}

function Change({ t }: { t: CollectionTrendOut }) {
  return (
    <p className="text-sm text-ink-muted">
      <b className="text-xl voice-condensed font-bold tabular text-ink">{changeText(t.change_usd, t.change_pct)}</b>
      {' '}from {fmtPriceDay(t.start)} to {fmtPriceDay(t.end)} · {fmtInt(t.up)} up · {fmtInt(t.down)} down · {fmtInt(t.flat)} about the same
    </p>
  );
}

function Basis({ t }: { t: CollectionTrendOut }) {
  return (
    <p className="text-xs text-ink-muted">
      {t.start_moved && `Starts ${fmtPriceDay(t.start)}: before that, most of these cards weren’t out yet or had no price. `}
      {t.followed < t.printings
        ? `Follows the ${fmtInt(t.followed)} of your ${fmtInt(t.printings)} printings with a price at both ends, so buying or selling doesn’t move the line.`
        : 'Uses the copies you own now for every date, so buying or selling doesn’t move the line.'}
    </p>
  );
}
