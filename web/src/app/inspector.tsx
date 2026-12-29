// The ONE card inspector of the app. Every card the app draws opens it the same way:
// `useInspect()(card, { list })` from anywhere under <InspectorProvider> (mounted once,
// in AppShell). Views never mount <CardInspector> themselves - `components/cardRef.guard.test.ts`
// fails if one does - so a new card list can't forget to wire it.
import { useRouterState } from '@tanstack/react-router';
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { CardInspector, type InspectorNav } from '../components/inspector/CardInspector';
import type { GuideCard } from '../core/guideCard';
import { backName, neighbors, sameCards, uniqueByKey } from '../core/inspectNav';
import { InspectContext, type Inspect } from './inspect';

type Open = { card: GuideCard; list: readonly GuideCard[]; onGo?: (c: GuideCard) => void; from: Open | null };

/** Holds the open card and renders the single inspector dialog. */
export function InspectorProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<Open | null>(null);
  // One stop per card: a card listed in several sections (Group by Function) would otherwise loop.
  const inspect = useCallback<Inspect>((card, o) => setState((s) => {
    const list = uniqueByKey(o?.list ?? []);
    // Picking again from the same list is a step in it: the way back stays where it led.
    const from = !o?.back ? null : s?.from && sameCards(s.list, list) ? s.from : s;
    return { card, list, onGo: o?.onGo, from };
  }), []);
  const close = useCallback(() => setState(null), []);
  // A new page closes it (browser Back included): the list it steps through belongs to the
  // view that opened it. Search-param changes inside a view keep it open.
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  useEffect(() => setState(null), [pathname]);
  const go = useCallback((card: GuideCard) => {
    setState((s) => (s ? { ...s, card } : s));
    state?.onGo?.(card);
  }, [state]);
  const nav = useMemo<InspectorNav | undefined>(() => {
    if (!state) return undefined;
    const { prev, next, index } = neighbors(state.list, state.card.key);
    if (index < 0) return undefined;
    return { prev, next, go, position: `${index + 1} of ${state.list.length}` };
  }, [state, go]);
  const from = state?.from;
  const back = useMemo(() => (from ? { name: backName(from.card, state?.card), go: () => setState(from) } : undefined), [from, state?.card]);
  return (
    <InspectContext.Provider value={inspect}>
      {children}
      <CardInspector card={state?.card ?? null} onClose={close} nav={nav} back={back} />
    </InspectContext.Provider>
  );
}
