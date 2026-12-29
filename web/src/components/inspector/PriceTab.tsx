import { useQuery } from '@tanstack/react-query';
import { useId, useMemo, useState } from 'react';
import { cardPricesQuery } from '../../app/queries';
import { fmtInt } from '../../core/format';
import { inWindow, PRICE_WINDOWS, priceChart, type PriceWindow } from '../../core/priceChart';
import { Button } from '../Button';
import { Check } from '../controls/Check';
import { PriceLines } from '../PriceLines';
import { SettingsChoice } from '../settings/SettingsControls';

const FINISH = { nonfoil: 'Nonfoil', foil: '✦ Foil' };

/** The inspector's Price history tab, one line per finish: this exact printing, or whichever
 *  printing of the card was cheapest each day. */
export function PriceTab({ scryfallId }: { scryfallId: string }) {
  const period = useId();
  const [any, setAny] = useState(false);
  const [window, setWindow] = useState<PriceWindow>('1y');
  const q = useQuery(cardPricesQuery(scryfallId, any ? 'any' : 'this'));
  const series = useMemo(() => (q.data?.series ?? []).map((s) => ({ key: s.finish, label: FINISH[s.finish], points: s.points })), [q.data]);
  const chart = useMemo(() => (series.length ? priceChart(inWindow(series, window)) : null), [series, window]);
  const which = <Check checked={any} onChange={setAny}>Any printing</Check>;
  const control = (
    <div className="flex items-center gap-3 text-sm">
      {which}
      <span id={period} className="sr-only">Period</span>
      <SettingsChoice<PriceWindow> labelId={period} value={window} onChange={setWindow} options={PRICE_WINDOWS} />
    </div>
  );
  if (q.isPending || q.isError || !series.length) {
    return (
      <div className="flex flex-col items-start gap-2 text-sm">
        {which}
        {q.isPending ? (
          <p role="status" className="text-ink-muted">Loading prices…</p>
        ) : q.isError ? (
          <p role="alert" className="text-danger">
            Couldn’t load the price history: {(q.error as Error).message}{' '}
            <Button tone="paper" emphasis="link" onClick={() => void q.refetch()}>Try again</Button>
          </p>
        ) : (
          <p className="text-ink-muted">No past prices for this {any ? 'card' : 'printing'} yet.</p>
        )}
      </div>
    );
  }
  const { printings, presale_dropped } = q.data;
  const notes = [
    any && (printings === 1 ? 'Its only priced printing.' : `The cheapest of ${fmtInt(printings)} printings each day.`),
    chart && presale_dropped && `Prices from before ${any ? 'a' : 'this'} printing’s release are left out.`,
  ].filter(Boolean).join(' ');
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2">
      {chart ? (
        <PriceLines chart={chart} what="Finish" fill control={control} />
      ) : (
        <>
          <div className="self-start">{control}</div>
          <p className="text-sm text-ink-muted">Only one price in this period.</p>
        </>
      )}
      {notes && <p className="truncate text-xs text-ink-muted" title={notes}>{notes}</p>}
    </div>
  );
}
