import { useQuery } from '@tanstack/react-query';
import { useId, useMemo, useState } from 'react';
import { cardPricesQuery } from '../app/queries';
import { inWindow, PRICE_WINDOWS, priceChart, type PriceWindow } from '../core/priceChart';
import { Button } from './Button';
import { PriceLines } from './PriceLines';
import { SettingsChoice } from './settings/SettingsControls';

const FINISH = { nonfoil: 'Nonfoil', foil: '✦ Foil' };

/** The inspector's Price history section: this exact printing, one line per finish. */
export function CardPriceHistory({ scryfallId }: { scryfallId: string }) {
  const id = useId();
  const period = useId();
  const [window, setWindow] = useState<PriceWindow>('1y');
  const q = useQuery(cardPricesQuery(scryfallId));
  const series = useMemo(() => (q.data?.series ?? []).map((s) => ({ key: s.finish, label: FINISH[s.finish], points: s.points })), [q.data]);
  const chart = useMemo(() => (series.length ? priceChart(inWindow(series, window)) : null), [series, window]);
  return (
    <section aria-labelledby={id} className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-rule pb-1">
        <h3 id={id} className="text-sm voice-semi font-medium text-ink">Price history</h3>
        {series.length > 0 && (
          <>
            <span id={period} className="sr-only">Period</span>
            <SettingsChoice<PriceWindow> labelId={period} value={window} onChange={setWindow} options={PRICE_WINDOWS} />
          </>
        )}
      </div>
      {q.isPending ? (
        <p role="status" className="text-sm text-ink-muted">Loading prices…</p>
      ) : q.isError ? (
        <p role="alert" className="text-sm text-danger">
          Couldn’t load the price history: {(q.error as Error).message}{' '}
          <Button tone="paper" emphasis="link" onClick={() => void q.refetch()}>Try again</Button>
        </p>
      ) : !series.length ? (
        <p className="text-sm text-ink-muted">No past prices for this printing. They’re kept for set families you own cards from.</p>
      ) : !chart ? (
        <p className="text-sm text-ink-muted">Only one price in this period.</p>
      ) : (
        <>
          <PriceLines chart={chart} what="Finish" />
          {q.data.presale_dropped && <p className="text-xs text-ink-muted">Prices from before this printing’s release are left out.</p>}
        </>
      )}
    </section>
  );
}
