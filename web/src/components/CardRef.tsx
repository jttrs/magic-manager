// A card, wherever the app names or shows one: pressing it opens the app's card inspector.
// Use it for every card name or thumbnail in a list, table or dialog (map the row to a
// GuideCard with a core/guideCard mapper), so no card is ever a dead end.
import type { ReactNode } from 'react';
import { useInspect } from '../app/inspect';
import type { GuideCard } from '../core/guideCard';
import { Pressable } from './controls/Pressable';
import { CARD_REF_NAME } from './cardRefClass';

type Props = {
  card: GuideCard;
  /** The cards in the order shown, so the inspector can step through them. */
  list?: readonly GuideCard[];
  onGo?: (card: GuideCard) => void;
  /** Replaces the default name class. */
  className?: string;
  /** What to draw; defaults to the card name. */
  children?: ReactNode;
  /** Needed when `children` has no text (art alone). */
  'aria-label'?: string;
};

export function CardRef({ card, list, onGo, className = CARD_REF_NAME, children, 'aria-label': ariaLabel }: Props) {
  const inspect = useInspect();
  return (
    <Pressable data-inspect={card.key} onClick={() => inspect(card, { list, onGo })} aria-label={ariaLabel} className={className}>
      {children ?? card.name}
    </Pressable>
  );
}
