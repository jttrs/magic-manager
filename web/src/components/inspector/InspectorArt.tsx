import { useState } from 'react';
import { Pressable } from '../controls/Pressable';
import type { Part } from './parts';

const large = (url: string) => url.replace('/normal/', '/large/');

/** The inspected art (one card, or a partner pairing side by side). Phones draw it small, so
 *  a tap enlarges it over the whole sheet. Keyed by the card, so stepping closes that. */
export function InspectorArt({ name, faces }: { /** The inspected card (or pairing). */ name: string; faces: readonly Pick<Part, 'name' | 'image'>[] }) {
  const [enlarged, setEnlarged] = useState(false);
  return (
    <>
      <div className="relative">
        <div className={faces.length > 1 ? 'grid grid-cols-2 gap-2' : ''}>
          {faces.map((f) => <Art key={f.name} image={f.image} name={f.name} />)}
        </div>
        {faces.some((f) => f.image) && <Pressable aria-label={`Enlarge ${name}`} onClick={() => setEnlarged(true)} className="absolute inset-0 sm:hidden" />}
      </div>
      {enlarged && (
        // Positioned against the dialog, so it covers the whole paper.
        <Pressable autoFocus aria-label="Close enlarged card" onClick={() => setEnlarged(false)} className="absolute inset-0 z-20 flex items-center justify-center gap-2 rounded-sm bg-paper p-3 sm:hidden">
          {faces.map((f) => f.image && <img key={f.name} src={large(f.image)} alt="" className="max-h-full min-h-0 min-w-0 rounded-card object-contain" />)}
        </Pressable>
      )}
    </>
  );
}

function Art({ image, name }: { image: string | null; name: string }) {
  if (!image) return <div className="grid aspect-card w-full place-items-center rounded-sm border border-rule bg-paper-sunk p-4 text-center text-sm text-ink-muted">{name}</div>;
  return <img src={large(image)} alt={name} width={672} height={936} className="aspect-card h-auto w-full rounded-card bg-paper-sunk shadow-[0_10px_28px_-14px_var(--theme-scrim)]" />;
}
