import { useQuery } from '@tanstack/react-query';
import { useId, useState } from 'react';
import { similarCardsQuery } from '../../app/queries';
import type { GuideCard } from '../../core/guideCard';
import { SIMILAR_FIRST } from '../../core/similarCards';
import { Button } from '../Button';
import { Pager } from './Pager';
import { useFit } from './useFit';

/** One function's height is `h-6` below; a second column once two of these widths fit. */
const FIT = { rowPx: 24, colPx: 200, maxCols: 2 };

/** What the card does: the functions it was opened with, those read from its rules text, and
 *  its Scryfall tags. */
export function FunctionsTab({ card }: { card: GuideCard }) {
  const id = card.scryfallId;
  // The similar-cards read also names this card's functions (shared with that tab).
  const q = useQuery({ ...similarCardsQuery(id ?? '', false, SIMILAR_FIRST), enabled: Boolean(id) });
  const given = card.functions ?? [];
  const read = q.data?.functions ?? [];
  const tags = card.oracleTags ?? [];
  const loading = Boolean(id) && q.isPending;
  const none = !given.length && !read.length && !tags.length;
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2 text-sm">
      {(given.length > 0 || tags.length > 0) && (
        <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-5 gap-y-1.5">
          {given.length > 0 && (
            <>
              <dt className="text-ink-muted">Functions</dt>
              <dd title={given.join(' · ')} className="line-clamp-2">{given.join(' · ')}</dd>
            </>
          )}
          {tags.length > 0 && (
            // In a very short tab the tags make way for what the rules text does.
            <div className={`contents ${read.length ? '[@container(height<10.5rem)]:hidden' : ''}`}>
              <dt className="text-ink-muted">Scryfall tags</dt>
              <dd>
                <ul aria-label="Scryfall tags" className="flex flex-wrap gap-1">
                  {tags.map((t) => (
                    <li key={t} className="rounded-xs border border-rule px-1.5 py-0.5 text-xs text-ink-muted">{t}</li>
                  ))}
                </ul>
              </dd>
            </div>
          )}
        </dl>
      )}
      {read.length > 0 && <RulesText key={id} functions={read} />}
      {loading ? (
        <p role="status" className="text-ink-muted">Reading the rules text…</p>
      ) : q.isError ? (
        <p role="alert" className="text-danger">
          Couldn’t read this card’s functions: {(q.error as Error).message}{' '}
          <Button tone="paper" emphasis="link" onClick={() => void q.refetch()}>Try again</Button>
        </p>
      ) : none && (
        <p className="text-ink-muted">{q.data && !q.data.synced ? 'No card functions stored yet: run “Sync card tags” in Jobs.' : 'No known function for this card.'}</p>
      )}
    </div>
  );
}

/** What its rules text does, a page of what fits at a time. */
function RulesText({ functions }: { functions: string[] }) {
  const id = useId();
  const { measure, count, columns } = useFit(FIT);
  const [start, setStart] = useState(0);
  return (
    <section aria-labelledby={id} className="flex min-h-0 flex-1 flex-col gap-1">
      <div className="flex min-h-7 items-center justify-between gap-2">
        <h3 id={id} className="text-ink-muted">Rules text</h3>
        <Pager start={start} count={count} shown={functions.length} onStart={setStart} />
      </div>
      <div ref={measure} className="min-h-6 flex-1 overflow-hidden">
        <ul aria-labelledby={id} className={`grid gap-x-4 ${columns > 1 ? 'grid-cols-2' : 'grid-cols-1'}`}>
          {functions.slice(start, start + count).map((f) => <li key={f} title={f} className="h-6 truncate leading-6">{f}</li>)}
        </ul>
      </div>
    </section>
  );
}
