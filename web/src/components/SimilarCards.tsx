import { useQuery } from '@tanstack/react-query';
import { useId, useState } from 'react';
import { useInspect } from '../app/inspect';
import { similarCardsQuery } from '../app/queries';
import type { SimilarCardOut } from '../core/api';
import { fromPrinting } from '../core/guideCard';
import { SIMILAR_FIRST, SIMILAR_MAX, similarNote } from '../core/similarCards';
import { Button } from './Button';
import { CARD_REF_NAME } from './cardRefClass';
import { Check } from './controls/Check';
import { Pressable } from './controls/Pressable';
import { InfoTip } from './InfoTip';

const crop = (url: string) => url.replace('/normal/', '/art_crop/');

/** The inspector's Similar cards section: cards whose rules text does the same things.
 *  Opening one keeps a way back to this card. */
export function SimilarCards({ scryfallId }: { scryfallId: string }) {
  const id = useId();
  const inspect = useInspect();
  const [ownedOnly, setOwnedOnly] = useState(false);
  // "Show more" counts for one card and one filter; anything else starts at the first few.
  const scope = `${scryfallId}|${ownedOnly}`;
  const [paged, setPaged] = useState({ scope, limit: SIMILAR_FIRST });
  const limit = paged.scope === scope ? paged.limit : SIMILAR_FIRST;
  const q = useQuery(similarCardsQuery(scryfallId, ownedOnly, limit));
  const d = q.data;
  const cards = (d?.cards ?? []).map((c) => fromPrinting(c.printing));
  return (
    <section aria-labelledby={id} className="flex flex-col gap-2">
      <div className="flex items-center gap-1.5 border-b border-rule pb-1">
        <h3 id={id} className="text-sm voice-semi font-medium text-ink">Similar cards</h3>
        <InfoTip label="What makes a card similar?" tone="paper">
          Cards whose <b>rules text does the same things</b> as this one, closest first. Ties go to the same card type, then colors, mana value and how often Commander decks play them.
        </InfoTip>
        {((d?.functions.length ?? 0) > 0 || q.isError) && (
          <span className="ml-auto text-sm"><Check checked={ownedOnly} onChange={setOwnedOnly}>Only cards I own</Check></span>
        )}
      </div>
      {q.isPending ? (
        <p role="status" className="text-sm text-ink-muted">Finding similar cards…</p>
      ) : q.isError ? (
        <p role="alert" className="text-sm text-danger">
          Couldn’t find similar cards: {(q.error as Error).message}{' '}
          <Button tone="paper" emphasis="link" onClick={() => void q.refetch()}>Try again</Button>
        </p>
      ) : !q.data.synced ? (
        <p className="text-sm text-ink-muted">No card functions stored yet: run “Sync card functions” in Jobs.</p>
      ) : !q.data.functions.length ? (
        <p className="text-sm text-ink-muted">No known function for this card.</p>
      ) : (
        <>
          <p className="text-sm text-ink-muted">This card: <span className="text-ink">{q.data.functions.join(' · ')}</span></p>
          {!cards.length && <p className="text-sm text-ink-muted">{ownedOnly ? 'You don’t own a similar card.' : 'No similar cards.'}</p>}
          <ul className="flex flex-col">
            {q.data.cards.map((c: SimilarCardOut, i) => (
              <li key={c.printing.scryfall_id} className="ruled flex items-center gap-3 py-1.5">
                {c.printing.image_uri
                  ? <img src={crop(c.printing.image_uri)} alt="" loading="lazy" decoding="async" className="size-10 shrink-0 rounded-xs object-cover" />
                  : <span aria-hidden="true" className="size-10 shrink-0 rounded-xs border border-rule bg-paper-sunk" />}
                <span className="flex min-w-0 flex-1 flex-col">
                  <Pressable onClick={() => inspect(cards[i]!, { list: cards, back: true })} className={CARD_REF_NAME}>{c.printing.name}</Pressable>
                  <span className="text-xs tabular text-ink-muted">{similarNote(c, q.data.functions.length)}</span>
                </span>
              </li>
            ))}
          </ul>
          {/* aria-disabled, not disabled: it keeps keyboard focus while more load. */}
          {q.data.more && limit < SIMILAR_MAX && (
            <Button tone="paper" emphasis="link" aria-disabled={q.isFetching} className="self-start" onClick={() => !q.isFetching && setPaged({ scope, limit: Math.min(SIMILAR_MAX, limit * 2) })}>Show more</Button>
          )}
        </>
      )}
    </section>
  );
}
