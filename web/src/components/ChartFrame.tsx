import type { PointerEvent, ReactNode } from 'react';
import { fmtUsd } from '../core/format';

const DASHES = ['', '5 3', '1.5 3', '8 3 1.5 3'];

/** A price line's stroke: style 0 is solid ink, the rest are muted dash patterns. */
export const lineProps = (style: number) => ({
  className: style === 0 ? 'stroke-ink' : 'stroke-ink-muted',
  fill: 'none',
  strokeWidth: style === 0 ? 2 : 1.5,
  strokeDasharray: DASHES[style] || undefined,
  strokeLinejoin: 'round',
  vectorEffect: 'non-scaling-stroke',
} as const);

/** The one price-chart frame: price labels left, dates below, lines in a 0–100 box. `overlay`
 *  sits over the plot (labels, crosshair); `onPoint` gets the pointer's x (0–100), null when
 *  a mouse leaves (a tap's reading stays). `fill`: the plot takes the height of its flex column
 *  instead of its own. */
export function ChartFrame({ hi, lo, from, to, summary, children, overlay, onPoint, fill = false }: {
  hi: number; lo: number; from: string; to: string; summary: string; children: ReactNode; overlay?: ReactNode; onPoint?: (x: number | null) => void; fill?: boolean;
}) {
  const point = onPoint && ((e: PointerEvent<HTMLDivElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    onPoint(((e.clientX - box.left) / box.width) * 100);
  });
  return (
    <figure className={`m-0 grid grid-cols-[auto_minmax(0,1fr)] gap-x-2 gap-y-1 ${fill ? 'min-h-0 flex-1 grid-rows-[minmax(0,1fr)_auto]' : ''}`}>
      <div aria-hidden="true" className="flex flex-col justify-between text-2xs tabular text-ink-muted">
        <span>{fmtUsd(hi)}</span>
        <span>{fmtUsd(lo)}</span>
      </div>
      <div className={`relative ${fill ? 'h-full min-h-0' : 'h-36'} border-b border-l border-rule-strong ${onPoint ? 'touch-pan-y' : ''}`} onPointerDown={point} onPointerMove={point} onPointerLeave={onPoint && ((e) => { if (e.pointerType === 'mouse') onPoint(null); })}>
        <svg viewBox="0 0 100 100" preserveAspectRatio="none" role="img" aria-label={summary} className="absolute inset-0 size-full overflow-visible">
          {children}
        </svg>
        {overlay}
      </div>
      <span />
      <div aria-hidden="true" className="flex justify-between text-2xs tabular text-ink-muted">
        <span>{from}</span>
        <span>{to}</span>
      </div>
    </figure>
  );
}

/** A line's key, beside its name. */
export function LineSwatch({ style }: { style: number }) {
  return (
    <svg aria-hidden="true" viewBox="0 0 24 8" className="h-2 w-6 shrink-0">
      <path d="M0 4H24" {...lineProps(style)} />
    </svg>
  );
}
