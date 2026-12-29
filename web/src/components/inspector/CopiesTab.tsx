import { useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useId, useState } from 'react';
import { holdingsQuery } from '../../app/queries';
import type { HoldingsOut } from '../../core/api';
import { fmtInt } from '../../core/format';
import { Pager } from './Pager';
import { useFit } from './useFit';

const FINISHES = [
  { key: 'nonfoil', label: 'Nonfoil' },
  { key: 'foil', label: '✦ Foil' },
] as const;

/** One deck's height is `h-8` below; a second column once two of these widths fit. */
const FIT = { rowPx: 32, colPx: 240, maxCols: 2 };

/** This printing in your collection: per-finish owned / in built decks / unused, the built
 *  decks holding it, and other printings you own. */
export function CopiesTab({ scryfallId, onLeave, others = false }: { scryfallId: string; onLeave: () => void; /** Also count other printings beside your copies: set where no Copies line above says it (a pairing). */ others?: boolean }) {
  const q = useQuery(holdingsQuery(scryfallId));
  if (q.isPending) return <p role="status" className="text-sm text-ink-muted">Checking your collection…</p>;
  if (q.isError) return <p className="text-sm text-danger">Couldn’t load your copies: {(q.error as Error).message}</p>;
  return <Copies h={q.data} onLeave={onLeave} others={others} />;
}

function Copies({ h, onLeave, others }: { h: HoldingsOut; onLeave: () => void; others: boolean }) {
  const finishes = FINISHES.filter((f) => (h.owned[f.key] ?? 0) > 0);
  const other = h.other_printings_owned;
  const otherNote = other > 0 && (
    <p className="text-sm text-ink-muted">You also own {fmtInt(other)} {other === 1 ? 'copy' : 'copies'} in other printings.</p>
  );
  if (!finishes.length) {
    return (
      <div className="flex flex-col gap-2">
        <p className="text-sm text-ink">You don’t own this printing.</p>
        {otherNote}
      </div>
    );
  }
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2">
      <table className="w-full border-collapse text-sm tabular">
        <caption className="sr-only">Your copies of this printing</caption>
        <thead>
          <tr className="border-b border-rule-strong text-left text-xs voice-semi text-ink-muted">
            <th scope="col" className="py-1 pr-2 font-medium">Finish</th>
            {['Owned', 'In built decks', 'Unused'].map((c) => <th key={c} scope="col" className="py-1 pl-2 text-right font-medium">{c}</th>)}
          </tr>
        </thead>
        <tbody>
          {finishes.map((f) => (
            <tr key={f.key} className="border-b border-rule/60">
              <th scope="row" className="py-1 pr-2 text-left font-normal text-ink">{f.label}</th>
              <td className="py-1 pl-2 text-right font-bold">{fmtInt(h.owned[f.key] ?? 0)}</td>
              <td className="py-1 pl-2 text-right text-ink-muted">{fmtInt(h.pledged[f.key] ?? 0)}</td>
              <td title="Unused = copies you own that aren’t in a built deck" className={`py-1 pl-2 text-right ${h.free[f.key] ? 'text-accent-ink' : 'text-ink-muted'}`}>{fmtInt(h.free[f.key] ?? 0)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {others && otherNote}
      {h.decks.length > 0 && <Decks decks={h.decks} onLeave={onLeave} />}
    </div>
  );
}

/** The built decks holding it, a page of what fits at a time. */
function Decks({ decks, onLeave }: { decks: HoldingsOut['decks']; onLeave: () => void }) {
  const id = useId();
  const { measure, count, columns } = useFit(FIT);
  const [start, setStart] = useState(0);
  return (
    <section aria-labelledby={id} className="flex min-h-0 flex-1 flex-col gap-1">
      <div className="flex items-center justify-between gap-2">
        <h3 id={id} className="text-xs voice-semi font-medium text-ink-muted">In built decks</h3>
        <Pager start={start} count={count} shown={decks.length} onStart={setStart} />
      </div>
      <div ref={measure} className="min-h-8 flex-1 overflow-hidden">
        <ul className={`grid gap-x-4 text-sm ${columns > 1 ? 'grid-cols-2' : 'grid-cols-1'}`}>
          {decks.slice(start, start + count).map((d) => (
            <li key={`${d.slug}|${d.finish}`} className="flex h-8 min-w-0 items-center gap-2">
              <Link to="/decks" search={(s) => ({ ...s, deck: d.slug })} onClick={onLeave} className="min-w-0 truncate text-accent-ink underline-offset-4 hover:underline">
                {d.name}
              </Link>
              <span className="shrink-0 text-xs tabular text-ink-muted">×{d.count}{d.finish === 'foil' ? ' ✦' : ''}</span>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}
