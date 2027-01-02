// The ONE card inspector of the app. Every card the app draws opens it the same way:
// `useInspect()(card, { list })` from anywhere under <InspectorProvider> (mounted once,
// in AppShell). Views never mount <CardInspector> themselves - `components/cardRef.guard.test.ts`
// fails if one does - so a new card list can't forget to wire it.
import { useRouterState } from '@tanstack/react-router';
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { CardInspector, type InspectorNav } from '../components/inspector/CardInspector';
import type { GuideCard } from '../core/guideCard';
import { backName, neighbors, sameCards, uniqueByKey } from '../core/inspectNav';
import { InspectContext, type Inspect } from './inspect';

type Open = { card: GuideCard; list: readonly GuideCard[]; onGo?: (c: GuideCard) => void; from: Open | null };

/** Where focus goes when the inspector closes: the control that opened it, or the card you stepped
 *  to. Safari focuses the list around a clicked button, never the button, and a virtualized list
 *  unmounts what scrolls away: then the card wherever the page shows it, else the page's main region. */
function returnFocus({ opener, card, stepped }: { opener: Element | null; card: string; stepped: boolean }) {
  // A count row names its card twice, one of them hidden at any width.
  const shown = [...document.querySelectorAll<HTMLElement>(`[data-inspect="${CSS.escape(card)}"]`)].find((el) => el.getClientRects().length > 0);
  const around = opener === document.body || (shown && opener !== shown && opener?.contains(shown));
  const opened = !stepped && !around && opener instanceof HTMLElement && opener.isConnected ? opener : null;
  (opened ?? shown ?? document.getElementById('main'))?.focus({ preventScroll: true });
}

/** Holds the open card and renders the single inspector dialog. */
export function InspectorProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<Open | null>(null);
  const origin = useRef<{ opener: Element | null; card: string; stepped: boolean } | null>(null);
  const inspect = useCallback<Inspect>((card, o) => {
    // Opened from inside itself (another printing, a similar card): focus still goes back to the first opener.
    if (!o?.back) origin.current = { opener: document.activeElement, card: card.key, stepped: false };
    setState((s) => {
      // One stop per card: a card listed in several sections (Group by Function) would otherwise loop.
      const list = uniqueByKey(o?.list ?? []);
      // Picking again from the same list is a step in it: the way back stays where it led.
      const from = !o?.back ? null : s?.from && sameCards(s.list, list) ? s.from : s;
      return { card, list, onGo: o?.onGo, from };
    });
  }, []);
  const close = useCallback(() => setState(null), []);
  // A new page closes it (browser Back included): the list it steps through belongs to the
  // view that opened it. Search-param changes inside a view keep it open.
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  useEffect(() => setState(null), [pathname]);
  const go = useCallback((card: GuideCard) => {
    setState((s) => (s ? { ...s, card } : s));
    if (origin.current && !state?.from) origin.current = { ...origin.current, card: card.key, stepped: true };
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
      <CardInspector card={state?.card ?? null} onClose={close} onClosed={() => origin.current && returnFocus(origin.current)} nav={nav} back={back} />
    </InspectContext.Provider>
  );
}
