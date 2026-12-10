// Card inspector state for a host view: which card is open, and the ordered list to step through.
import { useCallback, useMemo, useState } from 'react';
import type { InspectorNav } from '../components/CardInspector';
import type { GuideCard } from '../core/guideCard';
import { neighbors, uniqueByKey } from '../core/inspectNav';

/** `list` = the cards in the order the host shows them. `open(c, list)` overrides it for one open
 *  (panes that each have their own order). `onGo` runs when stepping (e.g. scroll the card into view). */
export function useInspector(list: readonly GuideCard[], onGo?: (c: GuideCard) => void) {
  const [state, setState] = useState<{ card: GuideCard; list?: readonly GuideCard[] } | null>(null);
  const inspecting = state?.card ?? null;
  // One stop per card: a card listed in several sections (Group by Function) would otherwise loop.
  const active = useMemo(() => uniqueByKey(state?.list ?? list), [state?.list, list]);
  const open = useCallback((card: GuideCard, own?: readonly GuideCard[]) => setState({ card, list: own }), []);
  const close = useCallback(() => setState(null), []);
  const go = useCallback((card: GuideCard) => {
    setState((s) => (s ? { ...s, card } : s));
    onGo?.(card);
  }, [onGo]);
  const nav = useMemo<InspectorNav | undefined>(() => {
    const { prev, next, index } = neighbors(active, inspecting?.key ?? null);
    if (index < 0) return undefined;
    return { prev, next, go, position: `${index + 1} of ${active.length}` };
  }, [active, inspecting, go]);
  return { inspecting, open, close, nav };
}

