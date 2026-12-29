import { useQuery } from '@tanstack/react-query';
import { useId, useMemo, useState } from 'react';
import { cardPricesQuery } from '../../app/queries';
import { inWindow, PRICE_WINDOWS, priceChart, type PriceWindow } from '../../core/priceChart';
import { Button } from '../Button';
import { PriceLines } from '../PriceLines';
import { SettingsChoice } from '../settings/SettingsControls';

const FINISH = { nonfoil: 'Nonfoil', foil: '✦ Foil' };

/** The inspector's Price history tab: this exact printing, one line per finish. */
export function PriceTab({ scryfallId }: { scryfallId: string }) {
  const period = useId();
  const [window, setWindow] = useState<PriceWindow>('1y');
  const q = useQuery(cardPricesQuery(scryfallId));
  const series = useMemo(() => (q.data?.series ?? []).map((s) => ({ key: s.finish, label: FINISH[s.finish], points: s.points })), [q.data]);
  const chart = useMemo(() => (series.length ? priceChart(inWindow(series, window)) : null), [series, window]);
  const control = (
    <>
      <span id={period} className="sr-only">Period</span>
      <SettingsChoice<PriceWindow> labelId={period} value={window} onChange={setWindow} options={PRICE_WINDOWS} />
    </>
  );
  if (q.isPending) return <p role="status" className="text-sm text-ink-muted">Loading prices…</p>;
  if (q.isError) {
    return (
      <p role="alert" className="text-sm text-danger">
        Couldn’t load the price history: {(q.error as Error).message}{' '}
        <Button tone="paper" emphasis="link" onClick={() => void q.refetch()}>Try again</Button>
      </p>
    );
  }
  if (!series.length) return <p className="text-sm text-ink-muted">No past prices for this printing. They’re kept for set families you own cards from.</p>;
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
      {chart && q.data.presale_dropped && <p className="text-xs text-ink-muted">Prices from before this printing’s release are left out.</p>}
    </div>
  );
}
