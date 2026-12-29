import { useState, type KeyboardEvent, type ReactNode } from 'react';
import { fmtUsd } from '../core/format';
import { fmtPriceDay, nearestDay, type PriceChart } from '../core/priceChart';
import { ChartFrame, LineSwatch, lineProps } from './ChartFrame';

/** A price chart with a crosshair readout (pointer, or the arrow keys), first / low / high /
 *  now per line, and every price as a table. `what` names the lines' column ("Finish").
 *  `fill`: take the height given — the chart stretches, `control` shares the readout's row, the
 *  summary table gives way when short, and the dates table is left out (the keys read any day). */
export function PriceLines({ chart, what, fill = false, control }: { chart: PriceChart; what: string; fill?: boolean; control?: ReactNode }) {
  const [at, setAt] = useState<number | null>(null);
  const [open, setOpen] = useState(false);
  // Kept as a position, so new data under a still pointer reads the day now there.
  const stop = at == null ? undefined : chart.days[nearestDay(chart, at)];
  const one = chart.lines.length === 1;
  const last = chart.days.length - 1;
  const index = at == null ? last : nearestDay(chart, at);
  const words = (d: PriceChart['days'][number]) => [fmtPriceDay(d.day), ...chart.lines.flatMap((l, i) => (d.prices[i] == null ? [] : [`${one ? '' : `${l.label} `}${fmtUsd(d.prices[i])}`]))].join(' · ');
  const onKeyDown = (e: KeyboardEvent) => {
    const to = { ArrowLeft: index - 1, ArrowRight: index + 1, PageUp: index - 30, PageDown: index + 30, Home: 0, End: last }[e.key];
    if (to === undefined) return;
    e.preventDefault(); // the inspector must not step cards, nor the page scroll
    setAt(chart.days[Math.max(0, Math.min(last, to))].x);
  };
  const readout = (
    <p aria-hidden="true" className={`min-h-5 text-sm tabular text-ink-muted ${fill ? 'flex-1 basis-[17rem]' : ''}`}>
      {stop ? (
        <>
          {fmtPriceDay(stop.day)}
          {chart.lines.map((l, i) => stop.prices[i] != null && <span key={l.key}> · {!one && `${l.label} `}<b className="font-bold text-ink">{fmtUsd(stop.prices[i])}</b></span>)}
        </>
      ) : 'Point at the chart for a day’s price.'}
    </p>
  );
  return (
    <div className={`flex flex-col gap-2 ${fill ? 'min-h-0 flex-1' : ''}`}>
      {/* The readout keeps its line, so the chart never moves under the pointer. */}
      {fill ? <div className="flex flex-wrap items-center gap-x-3 gap-y-1">{readout}{control}</div> : readout}
      <ChartFrame
        hi={chart.hi}
        lo={chart.lo}
        from={fmtPriceDay(chart.from)}
        to={fmtPriceDay(chart.to)}
        summary={chart.summary}
        onPoint={setAt}
        fill={fill}
        overlay={(
          <>
          {stop && (<>
            <span aria-hidden="true" className="pointer-events-none absolute inset-y-0 w-px bg-rule-strong" style={{ left: `${stop.x}%` }} />
            {stop.ys.map((y, i) => y != null && (
              <span key={chart.lines[i].key} aria-hidden="true" className="pointer-events-none absolute size-2.5 -translate-1/2 rounded-pill border-2 border-paper bg-ink" style={{ left: `${stop.x}%`, top: `${y}%` }} />
            ))}
          </>)}
            <div
              role="slider"
              tabIndex={0}
              aria-label="Day"
              aria-valuemin={0}
              aria-valuemax={last}
              aria-valuenow={index}
              aria-valuetext={words(chart.days[index])}
              className="absolute inset-0"
              onKeyDown={onKeyDown}
              onFocus={() => at == null && setAt(chart.days[last].x)}
              // A click reads by pointer (events bubble to the plot) without taking focus, so ←/→ keep stepping cards.
              onMouseDown={(e) => e.preventDefault()}
            />
          </>
        )}
      >
        {[...chart.lines].reverse().map((l) => <path key={l.key} d={l.path} {...lineProps(l.style)} strokeLinecap="round" />)}
      </ChartFrame>
      <table className={`w-full border-collapse text-sm tabular ${fill ? '[@container(height<15rem)]:hidden' : ''}`}>
        <caption className="sr-only">First, lowest, highest and latest price</caption>
        <thead>
          <tr className="border-b border-rule-strong text-left text-xs voice-semi text-ink-muted">
            <th scope="col" className="py-1 pr-2 font-medium">{what}</th>
            {['First', 'Low', 'High', 'Latest'].map((h) => <th key={h} scope="col" className="py-1 pl-2 text-right font-medium">{h}</th>)}
          </tr>
        </thead>
        <tbody>
          {chart.lines.map((l) => (
            <tr key={l.key} className="border-b border-rule/60">
              <th scope="row" className="py-1.5 pr-2 text-left font-normal text-ink">
                <span className="inline-flex items-center gap-2">{!one && <LineSwatch style={l.style} />}{l.label}</span>
              </th>
              <td className="py-1.5 pl-2 text-right text-ink-muted">{fmtUsd(l.first)}</td>
              <td className="py-1.5 pl-2 text-right text-ink">{fmtUsd(l.low)}</td>
              <td className="py-1.5 pl-2 text-right text-ink-muted">{fmtUsd(l.high)}</td>
              <td className="py-1.5 pl-2 text-right voice-semi font-medium text-ink">{fmtUsd(l.now)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {!fill && <details className="text-sm" onToggle={(e) => setOpen(e.currentTarget.open)}>
        <summary className="touch-hit inline-flex min-h-control cursor-pointer items-center text-accent-ink">All {chart.days.length} dates</summary>
        {open && (
          <table className="mt-1 w-full border-collapse tabular">
            <caption className="sr-only">Every stored price, newest first</caption>
            <thead>
              <tr className="border-b border-rule-strong text-left text-xs voice-semi text-ink-muted">
                <th scope="col" className="py-1 pr-2 font-medium">Date</th>
                {chart.lines.map((l) => <th key={l.key} scope="col" className="py-1 pl-2 text-right font-medium">{l.label}</th>)}
              </tr>
            </thead>
            <tbody>
              {[...chart.days].reverse().map((d) => (
                <tr key={d.day} className="border-b border-rule/60">
                  <td className="py-1 pr-2 text-ink-muted">{fmtPriceDay(d.day)}</td>
                  {d.prices.map((p, i) => <td key={chart.lines[i].key} className="py-1 pl-2 text-right text-ink">{fmtUsd(p)}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </details>}
    </div>
  );
}
