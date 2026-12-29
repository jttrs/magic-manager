import { useQuery } from '@tanstack/react-query';
import { holdingsQuery } from '../../app/queries';
import { RARITY_NAME } from '../../core/cardFacts';
import { fmtInt, fmtUsd } from '../../core/format';
import { rarityLetter, type GuideCard } from '../../core/guideCard';
import { Holdings, Tags } from '../CardFace';
import { CheapestPrinting } from '../CheapestPrinting';

/** The main facts, always in view. A partner pairing shows only the pair's value and
 *  how many pairs you own: each card's own facts are in its tab. */
export function InspectorFacts({ card, pair }: { card: GuideCard; pair: boolean }) {
  const printing = [card.setCode, card.cn && `#${card.cn}`, card.rarity && (RARITY_NAME[card.rarity] ?? rarityLetter(card.rarity))].filter(Boolean).join(' · ');
  return (
    <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-5 gap-y-1 text-sm">
      {!pair && (card.setCode || card.tags.length > 0) && (
        <>
          <dt className="text-ink-muted">Printing</dt>
          <dd className="flex min-w-0 items-baseline gap-2">
            {card.setCode && <span className="shrink-0 tabular">{printing}</span>}
            <Tags tags={card.tags} />
          </dd>
        </>
      )}
      {!pair && card.cmc != null && (
        <>
          <dt className="text-ink-muted max-sm:hidden">Mana value</dt>
          <dd className="tabular max-sm:hidden">{card.cmc}</dd>
        </>
      )}
      <dt className="text-ink-muted">Value</dt>
      <dd className="flex flex-wrap gap-x-4 tabular">
        {pair ? (
          <span>{fmtUsd(card.price)} <span className="text-ink-muted">both cards · cheapest printing of each</span></span>
        ) : card.prices ? (
          <>
            {card.prices.nonfoil != null && <span>{fmtUsd(card.prices.nonfoil)} <span className="text-ink-muted">nonfoil</span></span>}
            {card.prices.foil != null && <span>{fmtUsd(card.prices.foil)} <span className="text-ink-muted">✦ foil</span></span>}
            {card.prices.nonfoil == null && card.prices.foil == null && '—'}
          </>
        ) : (
          fmtUsd(card.price)
        )}
      </dd>
      {pair && card.tags.length > 0 && (
        <>
          <dt className="text-ink-muted">Pairs</dt>
          <dd className="tabular">{card.tags.join(' · ')}</dd>
        </>
      )}
      {!pair && card.scryfallId && <CheapestPrinting key={card.scryfallId} scryfallId={card.scryfallId} setCode={card.setCode} cn={card.cn} />}
      {!pair && card.scryfallId && <Copies scryfallId={card.scryfallId} />}
      {!pair && !card.scryfallId && card.owned && (
        <>
          <dt className="text-ink-muted">Copies</dt>
          <dd><Holdings card={card} /></dd>
        </>
      )}
    </dl>
  );
}

/** Copies of this printing in one line; the breakdown is the Your copies tab. */
function Copies({ scryfallId }: { scryfallId: string }) {
  const q = useQuery(holdingsQuery(scryfallId));
  const h = q.data;
  const owned = [{ key: 'nonfoil', label: 'nonfoil' }, { key: 'foil', label: '✦ foil' }].filter((f) => (h?.owned[f.key] ?? 0) > 0);
  const free = owned.reduce((n, f) => n + (h?.free[f.key] ?? 0), 0);
  return (
    <>
      <dt className="text-ink-muted">Copies</dt>
      <dd className="tabular">
        {q.isPending ? (
          <span role="status" className="text-ink-muted">Checking…</span>
        ) : q.isError ? (
          <span className="text-danger">Couldn’t check: {(q.error as Error).message}</span>
        ) : (
          <>
            {owned.length ? (
              <>
                {owned.map((f) => `${fmtInt(h!.owned[f.key])} ${f.label}`).join(' · ')}
                {' · '}<span title="Unused = copies you own that aren’t in a built deck" className={free ? 'text-accent-ink' : 'text-ink-muted'}>{fmtInt(free)} unused</span>
              </>
            ) : 'None of this printing'}
            {h!.other_printings_owned > 0 && <span className="text-ink-muted"> · {fmtInt(h!.other_printings_owned)} in other printings</span>}
          </>
        )}
      </dd>
    </>
  );
}
