import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { facesQuery } from '../../app/queries';
import type { GuideCard } from '../../core/guideCard';

/** The face of the inspected card being shown. A double-faced printing has `other` (the face
 *  Turn over shows; faces come from the catalog, so only once they're known). Opens front up
 *  on every card, a card stepped back to included. */
export function useFaces(card: GuideCard | null) {
  const q = useQuery(facesQuery(card && !card.partner ? card.scryfallId : null));
  const faces = (q.data?.faces ?? []).filter((f) => f.image);
  const [shown, setShown] = useState({ key: card?.key, face: 0 });
  // Reset while rendering (not in an effect), so a new card never paints the old one's face.
  if (shown.key !== card?.key) setShown({ key: card?.key, face: 0 });
  const two = faces.length > 1;
  const face = shown.key === card?.key ? shown.face : 0;
  return {
    image: two ? faces[face]?.image ?? null : card?.image ?? null,
    name: (two ? faces[face]?.name : card?.name) ?? '',
    other: two ? faces[(face + 1) % faces.length].name : null,
    turn: () => setShown({ key: card?.key, face: (face + 1) % faces.length }),
  };
}
