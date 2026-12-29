import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { useInspect } from '../../app/inspect';
import { cardPrintingsQuery } from '../../app/queries';
import { fmtInt } from '../../core/format';
import { fromPrinting } from '../../core/guideCard';
import { pageOf, printingLines, printingTitle } from '../../core/printings';
import { Button } from '../Button';
import { Pressable } from '../controls/Pressable';
import { Pager } from './Pager';
import { useFit } from './useFit';

/** An item's box (`h-*` / `w-*` below) and its picture's, larger where two rows of it fit. */
const FITS = [{ rowPx: 188, colPx: 116, maxCols: 12 }, { rowPx: 148, colPx: 92, maxCols: 12 }, { rowPx: 124, colPx: 84, maxCols: 12 }] as const;
const SIZES = [{ item: 'h-47 w-29', art: 'h-35 w-25' }, { item: 'h-37 w-23', art: 'h-25 w-18' }, { item: 'h-31 w-21', art: 'h-19 w-14' }] as const;

/** The inspector's Printings tab: every printing of the card as its picture, newest first, a
 *  page of what fits at a time. Opening one shows that exact printing here. */
export function PrintingsTab({ scryfallId }: { scryfallId: string }) {
  const inspect = useInspect();
  const { measure, count, size } = useFit(...FITS);
  const q = useQuery(cardPrintingsQuery(scryfallId));
  const printings = q.data?.printings ?? [];
  // The page turned to, for this card's list; until then, the page this printing is on.
  const scope = printings[0]?.scryfall_id;
  const [paged, setPaged] = useState<{ scope?: string; start: number }>({ start: 0 });
  const here = printings.findIndex((p) => p.scryfall_id === scryfallId);
  const start = paged.scope === scope ? paged.start : pageOf(here, count);
  if (q.isPending) return <p role="status" className="text-sm text-ink-muted">Finding printings…</p>;
  if (q.isError) {
    return (
      <p role="alert" className="text-sm text-danger">
        Couldn’t load the printings: {(q.error as Error).message}{' '}
        <Button tone="paper" emphasis="link" onClick={() => void q.refetch()}>Try again</Button>
      </p>
    );
  }
  const cards = printings.map(fromPrinting);
  const { unread } = q.data;
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-1">
      <div className="flex min-h-7 items-center gap-3 text-sm text-ink-muted">
        <p className="min-w-0 truncate">
          {printings.length === 1 && !unread ? 'The only printing.' : `${fmtInt(printings.length)} ${printings.length === 1 ? 'printing' : 'printings'}, newest first`}
          {unread > 0 && ` · ${fmtInt(unread)} more couldn’t be read`}
        </p>
        {unread > 0 && <Button tone="paper" emphasis="link" onClick={() => void q.refetch()}>Try again</Button>}
        <span className="ml-auto"><Pager start={start} count={count} shown={printings.length} onStart={(s) => setPaged({ scope, start: s })} /></span>
      </div>
      <div ref={measure} className="min-h-31 flex-1 overflow-hidden">
        <ul className="flex flex-wrap">
          {printings.slice(start, start + count).map((p, i) => {
            const { which, worth } = printingLines(p);
            const current = p.scryfall_id === scryfallId;
            return (
              <li key={p.scryfall_id} className={SIZES[size]!.item}>
                <Pressable
                  title={printingTitle(p)}
                  aria-current={current || undefined}
                  onClick={() => {
                    setPaged({ scope, start });
                    if (!current) inspect(cards[start + i]!, { list: cards, back: true });
                  }}
                  className="group flex w-full min-w-0 flex-col items-start gap-0.5 p-1 text-left text-xs tabular"
                >
                  {p.image_uri
                    ? <img src={p.image_uri} alt="" loading="lazy" decoding="async" className={`${SIZES[size]!.art} rounded-sm object-cover ${current ? 'outline-2 outline-offset-2 outline-accent' : ''}`} />
                    : <span aria-hidden="true" className={`${SIZES[size]!.art} rounded-sm border border-rule bg-paper-sunk`} />}
                  <span className={`mt-1 max-w-full truncate group-hover:underline ${current ? 'voice-semi text-accent-ink' : 'text-ink'}`}>{which}</span>
                  <span className="max-w-full truncate text-ink-muted">{worth}</span>
                </Pressable>
              </li>
            );
          })}
        </ul>
      </div>
    </div>
  );
}
