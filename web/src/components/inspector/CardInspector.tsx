import { Dialog } from 'radix-ui';
import { useRef, useState, type KeyboardEvent, type MouseEvent } from 'react';
import type { GuideCard } from '../../core/guideCard';
import { dialogOverlayClass, dialogPanelClass, dialogShellClass } from '../controls/surfaces';
import { InspectorActions } from './InspectorActions';
import { InspectorArt } from './InspectorArt';
import { InspectorFacts } from './InspectorFacts';
import { InspectorHeader } from './InspectorHeader';
import { InspectorTabs } from './InspectorTabs';
import { pairParts } from './parts';
import { StepButton } from './StepButton';
import { useFaces } from './useFaces';

/** Stepping through the list the card was opened from (set by `InspectorProvider`, app/inspector.tsx). */
export type InspectorNav = { prev: GuideCard | null; next: GuideCard | null; go: (c: GuideCard) => void; /** "12 of 214" */ position?: string };

/** Inspect one card, in one static view: large art with everything you can do below it, its
 *  facts and tabs beside it — never over the art. */
export function CardInspector({ card, onClose, onClosed, nav, back }: { card: GuideCard | null; onClose: () => void; /** The dialog is gone: put focus back (it has no trigger of its own to return to). */ onClosed: () => void; nav?: InspectorNav; /** The card this one was opened from. */ back?: { name: string; go: () => void } }) {
  const parts = card ? pairParts(card) : null;
  const face = useFaces(card);
  // Kept here so the chosen tab stays while stepping, and after closing.
  const [tab, setTab] = useState('price');
  const content = useRef<HTMLDivElement>(null);
  // Portalled popovers bubble their React events here too: only the dialog's own count.
  const inside = (target: EventTarget) => content.current?.contains(target as Node) ?? false;
  // ArrowLeft / ArrowRight step, unless the user is typing or holding a modifier.
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.defaultPrevented || !nav || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || !inside(e.target)) return;
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
    const t = e.target as HTMLElement;
    const typing = t instanceof HTMLInputElement ? t.type !== 'checkbox' : ['TEXTAREA', 'SELECT'].includes(t.tagName);
    if (t.isContentEditable || typing) return;
    const to = e.key === 'ArrowLeft' ? nav.prev : nav.next;
    if (!to) return;
    e.preventDefault();
    nav.go(to);
  };
  // A clicked tab or segmented choice hands focus back, so ←/→ keep stepping cards;
  // one reached by keyboard keeps it (the arrows then move within its group).
  const onClick = (e: MouseEvent) => {
    if (e.detail > 0 && inside(e.target) && (e.target as Element).closest('[role=tab], [role=radio]')) content.current?.focus();
  };
  return (
    <Dialog.Root open={card != null} onOpenChange={(o) => !o && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className={dialogOverlayClass} />
        {card && (
          <Dialog.Content
            ref={content}
            // Focus the sheet, not its first control: that can be Earmark, which saves in one press.
            onOpenAutoFocus={(e) => { e.preventDefault(); content.current?.focus(); }}
            onCloseAutoFocus={(e) => { e.preventDefault(); onClosed(); }}
            onKeyDown={onKeyDown}
            onClick={onClick}
            className={dialogShellClass('xl')}
          >
            {nav && <StepButton dir="left" to={nav.prev} go={nav.go} className="max-[70rem]:hidden -left-14" />}
            {nav && <StepButton dir="right" to={nav.next} go={nav.go} className="max-[70rem]:hidden -right-14" />}
            <div className={dialogPanelClass('viewer')}>
              <div className="card-viewer">
                <div className="card-viewer-side gap-2">
                  <div className="card-viewer-art">
                    <InspectorArt key={card.key} name={card.name} faces={parts ?? [{ name: face.name, image: face.image }]} />
                  </div>
                  <div className="flex min-w-0 flex-col gap-2 [grid-area:actions]">
                    {nav && (
                      <div className="flex items-center justify-center gap-3">
                        <StepButton dir="left" to={nav.prev} go={nav.go} inline className="min-[70rem]:hidden" />
                        {nav.position && <span className="text-xs tabular text-ink-muted">{nav.position}</span>}
                        <StepButton dir="right" to={nav.next} go={nav.go} inline className="min-[70rem]:hidden" />
                      </div>
                    )}
                    <InspectorActions card={card} parts={parts} turnTo={face.other} onTurn={face.turn} onLeave={onClose} />
                  </div>
                </div>
                <div className="card-viewer-side gap-3">
                  <div className="[grid-area:head]">
                    <InspectorHeader card={card} back={back} />
                  </div>
                  <div className="[grid-area:facts]">
                    <InspectorFacts card={card} pair={Boolean(parts)} />
                  </div>
                  <div className={`flex flex-1 flex-col [grid-area:tabs] ${parts ? 'min-h-[19.5rem]' : 'min-h-[12.25rem]'}`}>
                    <InspectorTabs card={card} parts={parts} value={tab} onValueChange={setTab} onLeave={onClose} />
                  </div>
                </div>
              </div>
            </div>
          </Dialog.Content>
        )}
      </Dialog.Portal>
    </Dialog.Root>
  );
}
