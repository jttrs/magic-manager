import { useQuery } from '@tanstack/react-query';
import { similarCardsQuery } from '../../app/queries';
import type { GuideCard } from '../../core/guideCard';
import { SIMILAR_FIRST } from '../../core/similarCards';
import { Button } from '../Button';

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
    <div className="flex flex-col gap-2 text-sm">
      {!none && (
        <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-5 gap-y-1.5">
          {given.length > 0 && (
            <>
              <dt className="text-ink-muted">Functions</dt>
              <dd>{given.join(' · ')}</dd>
            </>
          )}
          {read.length > 0 && (
            <>
              <dt className="text-ink-muted">Rules text</dt>
              <dd>{read.join(' · ')}</dd>
            </>
          )}
          {tags.length > 0 && (
            <>
              <dt className="text-ink-muted">Scryfall tags</dt>
              <dd>
                <ul aria-label="Scryfall tags" className="flex flex-wrap gap-1">
                  {tags.map((t) => (
                    <li key={t} className="rounded-xs border border-rule px-1.5 py-0.5 text-xs text-ink-muted">{t}</li>
                  ))}
                </ul>
              </dd>
            </>
          )}
        </dl>
      )}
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
