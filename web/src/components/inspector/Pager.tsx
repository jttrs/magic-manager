import { pageLabel } from '../../core/fit';
import { Pressable } from '../controls/Pressable';
import { Chevron } from '../icons/Chevron';

/** Previous / next page of a list that shows only what fits; nothing when it all does.
 *  `shown` = items at hand; `more` = a further page can be fetched. */
export function Pager({ start, count, shown, more = false, busy = false, onStart }: {
  start: number; count: number; shown: number; more?: boolean; busy?: boolean; onStart: (start: number) => void;
}) {
  const prev = start > 0;
  const next = shown > start + count || more;
  if (!count || (!prev && !next)) return null;
  const step = (dir: 'left' | 'right', on: boolean, to: number) => (
    <Pressable
      aria-label={dir === 'left' ? 'Previous page' : 'Next page'}
      // aria-disabled, not disabled: it keeps keyboard focus at an end and while a page loads.
      aria-disabled={!on}
      onClick={() => on && onStart(to)}
      className="touch-hit grid size-7 place-items-center rounded-sm text-ink-muted hover:bg-paper-sunk hover:text-ink aria-disabled:cursor-default aria-disabled:opacity-30 aria-disabled:hover:bg-transparent"
    >
      <Chevron dir={dir} className="size-icon-sm" />
    </Pressable>
  );
  return (
    <span className="flex shrink-0 items-center gap-1">
      {step('left', prev, Math.max(0, start - count))}
      <span aria-live="polite" className="text-xs tabular text-ink-muted">{pageLabel(start, count, shown)}</span>
      {step('right', next && !busy, start + count)}
    </span>
  );
}
