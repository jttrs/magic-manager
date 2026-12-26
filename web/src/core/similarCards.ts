import type { SimilarCardOut } from './api';

/** Similar cards shown at first, and the most the server lists. */
export const SIMILAR_FIRST = 6;
export const SIMILAR_MAX = 48;

/** The line under a similar card: its type, how it compares (nothing when it does exactly
 *  the same), and your copies. */
export function similarNote(c: SimilarCardOut, functions: number): string {
  const compares = c.same ? null
    : c.shared.length === functions ? 'does this and more'
      : c.shared.length ? `shares ${c.shared.join(', ')}` : 'does something close';
  const mine = c.free > 0 ? `${c.free} unused` : c.owned > 0 ? `${c.owned} owned, none unused` : null;
  return [c.printing.type_line?.split(' — ')[0], compares, mine].filter(Boolean).join(' · ');
}
