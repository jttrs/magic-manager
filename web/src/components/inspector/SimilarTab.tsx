import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { useInspect } from '../../app/inspect';
import { similarCardsQuery } from '../../app/queries';
import type { SimilarCardOut } from '../../core/api';
import { fromPrinting } from '../../core/guideCard';
import { SIMILAR_FIRST, SIMILAR_MAX, similarNote } from '../../core/similarCards';
import { Button } from '../Button';
import { CARD_REF_NAME } from '../cardRefClass';
import { Check } from '../controls/Check';
import { Pressable } from '../controls/Pressable';
import { InfoTip } from '../InfoTip';
import { Pager } from './Pager';
import { useFit } from './useFit';

const crop = (url: string) => url.replace('/normal/', '/art_crop/');

/** One item's height is `h-13` below; a second column once two of these widths fit. */
const FIT = { rowPx: 52, colPx: 240, maxCols: 2 };

/** The inspector's Similar cards tab: cards whose rules text does the same things, a page of
 *  what fits at a time. Opening one keeps a way back to this card. */
export function SimilarTab({ scryfallId }: { scryfallId: string }) {
  const inspect = useInspect();
  const [ownedOnly, setOwnedOnly] = useState(false);
  const { measure, count, columns } = useFit(FIT);
  // The page is for one card and one filter; anything else starts at the first.
  const scope = `${scryfallId}|${ownedOnly}`;
  const [paged, setPaged] = useState({ scope, start: 0 });
  const start = paged.scope === scope ? paged.start : 0;
  const limit = Math.min(SIMILAR_MAX, Math.max(SIMILAR_FIRST, Math.ceil((start + count) / SIMILAR_FIRST) * SIMILAR_FIRST));
  const q = useQuery(similarCardsQuery(scryfallId, ownedOnly, limit));
  const d = q.data;
  const cards = (d?.cards ?? []).map((c) => fromPrinting(c.printing));
  // While a further page loads, the one before it stays.
  const from = start > 0 && start >= cards.length ? Math.max(0, start - count) : start;
  const known = d?.synced && d.functions.length > 0 && !q.isError;
  const all = d?.functions.join(' · ');
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2">
      {((d?.functions.length ?? 0) > 0 || q.isError) && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
          {known && (
            <div className="flex min-w-0 flex-1 basis-[12rem] items-center gap-1.5">
              <p title={all} className="min-w-0 truncate text-ink-muted">This card: <span className="text-ink">{all}</span></p>
              <InfoTip label="What makes a card similar?" tone="paper">
                Cards whose <b>rules text does the same things</b> as this one, closest first. Ties go to the same card type, then colors, mana value and how often Commander decks play them.
              </InfoTip>
            </div>
          )}
          <div className="ml-auto flex items-center gap-3">
            {q.isPlaceholderData && <span role="status" className="text-xs text-ink-muted">Loading…</span>}
            <Check checked={ownedOnly} onChange={setOwnedOnly}>Only cards I own</Check>
            {known && (
              <Pager start={from} count={count} shown={cards.length} more={d.more && limit < SIMILAR_MAX} busy={q.isFetching} onStart={(s) => setPaged({ scope, start: s })} />
            )}
          </div>
        </div>
      )}
      {q.isPending ? (
        <p role="status" className="text-sm text-ink-muted">Finding similar cards…</p>
      ) : q.isError ? (
        <p role="alert" className="text-sm text-danger">
          Couldn’t find similar cards: {(q.error as Error).message}{' '}
          <Button tone="paper" emphasis="link" onClick={() => void q.refetch()}>Try again</Button>
        </p>
      ) : !q.data.synced ? (
        <p className="text-sm text-ink-muted">No card functions stored yet: run “Sync card tags” in Jobs.</p>
      ) : !q.data.functions.length ? (
        <p className="text-sm text-ink-muted">No known function for this card.</p>
      ) : !cards.length ? (
        <p className="text-sm text-ink-muted">{ownedOnly ? 'You don’t own a similar card.' : 'No similar cards.'}</p>
      ) : (
        <div ref={measure} className="min-h-13 flex-1 overflow-hidden">
          <ul className={`grid gap-x-4 ${columns > 1 ? 'grid-cols-2' : 'grid-cols-1'}`}>
            {q.data.cards.slice(from, from + count).map((c: SimilarCardOut, i) => {
              const note = similarNote(c, q.data.functions.length);
              return (
                <li key={c.printing.scryfall_id} className="ruled flex h-13 min-w-0 items-center gap-3">
                  {c.printing.image_uri
                    ? <img src={crop(c.printing.image_uri)} alt="" loading="lazy" decoding="async" className="size-10 shrink-0 rounded-xs object-cover" />
                    : <span aria-hidden="true" className="size-10 shrink-0 rounded-xs border border-rule bg-paper-sunk" />}
                  <span className="flex min-w-0 flex-1 flex-col">
                    <Pressable onClick={() => inspect(cards[from + i]!, { list: cards, back: true })} className={CARD_REF_NAME}>{c.printing.name}</Pressable>
                    <span title={note} className="truncate text-xs tabular text-ink-muted">{note}</span>
                  </span>
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </div>
  );
}
