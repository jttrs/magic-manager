import type { GuideCard } from '../../core/guideCard';

export type Part = { name: string; image: string | null; scryfallId: string | null; setCode: string | null; cn: string | null };

/** A partner pairing's two cards, each with its own printing (the pair's own
 *  printing fields are the first card's); null for a single card. */
export function pairParts(card: GuideCard): Part[] | null {
  if (!card.partner) return null;
  const lead = card.name.split(' // ')[0];
  return [{ name: lead, image: card.image, scryfallId: card.scryfallId ?? null, setCode: card.setCode, cn: card.cn }, card.partner];
}

/** A partner's name as a tab or link says it: up to the comma. */
export const shortName = (name: string): string => name.split(',')[0];
