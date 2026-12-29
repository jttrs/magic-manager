import { CheapestPrinting } from '../CheapestPrinting';
import { CopiesTab } from './CopiesTab';
import type { Part } from './parts';

/** One card of a partner pairing: its printing, cheapest printing and your copies. */
export function PairTab({ part, onLeave }: { part: Part; onLeave: () => void }) {
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2">
      <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-5 gap-y-1 text-sm">
        {part.setCode && (
          <>
            <dt className="text-ink-muted">Printing</dt>
            <dd className="tabular">{[part.setCode, part.cn && `#${part.cn}`].filter(Boolean).join(' · ')}</dd>
          </>
        )}
        {part.scryfallId && <CheapestPrinting key={part.scryfallId} scryfallId={part.scryfallId} setCode={part.setCode} cn={part.cn} />}
      </dl>
      {part.scryfallId && <CopiesTab key={part.scryfallId} scryfallId={part.scryfallId} onLeave={onLeave} others />}
    </div>
  );
}
