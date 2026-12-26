// Opening a card in the app's ONE card inspector (provider: app/inspector.tsx).
import { createContext, useContext } from 'react';
import type { GuideCard } from '../core/guideCard';

type InspectOptions = {
  /** The cards in the order the opener shows them; the inspector steps through it. */
  list?: readonly GuideCard[];
  /** Runs when stepping to another card (e.g. scroll it into view). */
  onGo?: (card: GuideCard) => void;
  /** Opened from inside the inspector: keep a way back to the card (and list) it showed. */
  back?: boolean;
};
export type Inspect = (card: GuideCard, options?: InspectOptions) => void;

export const InspectContext = createContext<Inspect | null>(null);

/** Open a card in the app's inspector. */
export function useInspect(): Inspect {
  const inspect = useContext(InspectContext);
  if (!inspect) throw new Error('useInspect needs <InspectorProvider> (mounted in AppShell)');
  return inspect;
}
