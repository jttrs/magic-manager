import { Dialog } from 'radix-ui';
import type { GuideCard } from '../../core/guideCard';
import { Pressable } from '../controls/Pressable';
import { Chevron } from '../icons/Chevron';

/** The card's name and type line, the way back to the card it was opened from, and Close. */
export function InspectorHeader({ card, back }: { card: GuideCard; back?: { name: string; go: () => void } }) {
  const type = card.typeLine ?? card.typeGroup;
  return (
    <div className="flex items-start gap-3 border-b-2 border-rule-strong pb-2">
      <div className="min-w-0">
        {back && (
          <Pressable onClick={back.go} className="mb-0.5 flex max-w-full sm:mb-1.5 items-center gap-1 text-sm text-accent-ink underline-offset-4 hover:underline">
            <Chevron dir="left" className="size-icon-sm shrink-0" />
            <span className="truncate">Back to {back.name}</span>
          </Pressable>
        )}
        <Dialog.Title title={card.name} className={`${back ? 'line-clamp-1 sm:line-clamp-2' : 'line-clamp-2'} text-balance text-2xl voice-condensed font-bold leading-tight sm:text-3xl`}>{card.name}</Dialog.Title>
        <Dialog.Description title={type} className="mt-1 truncate text-sm text-ink-muted">{type}</Dialog.Description>
      </div>
      <Dialog.Close aria-label="Close" className="ml-auto grid size-8 shrink-0 cursor-pointer place-items-center rounded-sm text-xl text-ink-muted hover:bg-paper-sunk hover:text-ink">×</Dialog.Close>
    </div>
  );
}
