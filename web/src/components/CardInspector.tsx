import { useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { Dialog } from 'radix-ui';
import { facesQuery, holdingsQuery } from '../app/queries';
import type { HoldingsOut } from '../core/api';
import { fmtInt, fmtUsd } from '../core/format';
import { edhrecCardUrl, tcgplayerSearch } from '../core/surf';
import { rarityLetter, type GuideCard } from '../core/guideCard';
import { useEffect, useId, useRef, useState, type ComponentType, type KeyboardEvent, type SVGProps } from 'react';
import { Holdings, Tags } from './CardFace';
import { CardPriceHistory } from './CardPriceHistory';
import { CheapestPrinting } from './CheapestPrinting';
import { EarmarkSection } from './EarmarkSection';
import { SimilarCards } from './SimilarCards';
import { Pressable } from './controls/Pressable';
import { dialogOverlayClass, dialogPanelClass, dialogShellClass } from './controls/surfaces';
import { Chevron } from './icons/Chevron';
import { EdhrecMark, ExploreMark, ScryfallMark, TcgplayerMark, TurnOverMark } from './icons/marks';

const RARITY_NAME: Record<string, string> = { common: 'Common', uncommon: 'Uncommon', rare: 'Rare', mythic: 'Mythic', special: 'Special', bonus: 'Bonus' };

/** Stepping through the list the card was opened from (set by `InspectorProvider`, app/inspector.tsx). */
export type InspectorNav = { prev: GuideCard | null; next: GuideCard | null; go: (c: GuideCard) => void; /** "12 of 214" */ position?: string };

const large = (url: string) => url.replace('/normal/', '/large/');
/** Inspect one card: large art, then its facts and outbound links — never over the art. */
export function CardInspector({ card, onClose, nav, back }: { card: GuideCard | null; onClose: () => void; nav?: InspectorNav; /** The card this one was opened from. */ back?: { name: string; go: () => void } }) {
  const parts = card ? pairParts(card) : null;
  // Opening a similar card, or going back from it, starts at the top (the list sits at the bottom).
  const panel = useRef<HTMLDivElement>(null);
  useEffect(() => { panel.current?.scrollTo(0, 0); }, [back]);
  // ArrowLeft / ArrowRight step, unless the user is typing or holding a modifier.
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.defaultPrevented || !nav || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
    const t = e.target as HTMLElement;
    const typing = t instanceof HTMLInputElement ? t.type !== 'checkbox' : ['TEXTAREA', 'SELECT'].includes(t.tagName);
    if (t.isContentEditable || typing) return;
    const to = e.key === 'ArrowLeft' ? nav.prev : nav.next;
    if (!to) return;
    e.preventDefault();
    nav.go(to);
  };
  return (
    <Dialog.Root open={card != null} onOpenChange={(o) => !o && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className={dialogOverlayClass} />
        {card && (
          <Dialog.Content onKeyDown={onKeyDown} className={dialogShellClass('lg')}>
            {nav && <NavButton dir="left" to={nav.prev} go={nav.go} className="max-[60rem]:hidden -left-14" />}
            {nav && <NavButton dir="right" to={nav.next} go={nav.go} className="max-[60rem]:hidden -right-14" />}
            <div ref={panel} className={`${dialogPanelClass()} sm:flex-row`}>
            <div className="mx-auto flex w-full max-w-[22rem] shrink-0 flex-col gap-2 sm:mx-0 sm:w-[min(22rem,45%)]">
              {parts ? (
                <div className="grid grid-cols-2 gap-2">
                  {parts.map((p) => <BigArt key={p.name} image={p.image} name={p.name} />)}
                </div>
              ) : card.image ? (
                <FacedArt key={card.key} card={card} />
              ) : (
                <div className="grid aspect-card w-full place-items-center rounded-sm border border-rule bg-paper-sunk p-4 text-center text-sm text-ink-muted">{card.name}</div>
              )}
              {nav && (
                <div className="flex items-center justify-center gap-3">
                  <NavButton dir="left" to={nav.prev} go={nav.go} inline className="min-[60rem]:hidden" />
                  {nav.position && <span className="text-xs tabular text-ink-muted">{nav.position}</span>}
                  <NavButton dir="right" to={nav.next} go={nav.go} inline className="min-[60rem]:hidden" />
                </div>
              )}
            </div>
            <div className="flex min-w-0 flex-1 flex-col gap-4">
              <div className="flex items-start gap-3 border-b-2 border-rule-strong pb-2">
                <div className="min-w-0">
                  {back && (
                    <Pressable onClick={back.go} className="mb-1.5 flex max-w-full items-center gap-1 text-sm text-accent-ink underline-offset-4 hover:underline">
                      <Chevron dir="left" className="size-icon-sm shrink-0" />
                      <span className="truncate">Back to {back.name}</span>
                    </Pressable>
                  )}
                  <Dialog.Title className="text-3xl voice-condensed font-bold leading-none">{card.name}</Dialog.Title>
                  <Dialog.Description className="mt-1.5 text-sm text-ink-muted">{card.typeLine ?? card.typeGroup}</Dialog.Description>
                </div>
                <Dialog.Close aria-label="Close" className="ml-auto grid size-8 shrink-0 cursor-pointer place-items-center rounded-sm text-xl text-ink-muted hover:bg-paper-sunk hover:text-ink">×</Dialog.Close>
              </div>

              <dl className="grid grid-cols-[auto_1fr] gap-x-5 gap-y-1.5 text-sm">
                {card.setCode && !parts && (
                  <>
                    <dt className="text-ink-muted">Printing</dt>
                    <dd className="tabular">{[card.setCode, card.cn && `#${card.cn}`, card.rarity && (RARITY_NAME[card.rarity] ?? rarityLetter(card.rarity))].filter(Boolean).join(' · ')}</dd>
                  </>
                )}
                {card.cmc != null && !parts && (
                  <>
                    <dt className="text-ink-muted">Mana value</dt>
                    <dd className="tabular">{card.cmc}</dd>
                  </>
                )}
                <dt className="text-ink-muted">Value</dt>
                <dd className="flex gap-4 tabular">
                  {parts ? (
                    <span>{fmtUsd(card.price)} <span className="text-ink-muted">both cards · cheapest printing of each</span></span>
                  ) : card.prices ? (
                    <>
                      {card.prices.nonfoil != null && <span>{fmtUsd(card.prices.nonfoil)} <span className="text-ink-muted">nonfoil</span></span>}
                      {card.prices.foil != null && <span>{fmtUsd(card.prices.foil)} <span className="text-ink-muted">✦ foil</span></span>}
                      {card.prices.nonfoil == null && card.prices.foil == null && '—'}
                    </>
                  ) : (
                    fmtUsd(card.price)
                  )}
                </dd>
                {card.scryfallId && !parts && <CheapestPrinting key={card.scryfallId} scryfallId={card.scryfallId} setCode={card.setCode} cn={card.cn} />}
                {card.owned && !card.scryfallId && (
                  <>
                    <dt className="text-ink-muted">Owned</dt>
                    <dd><Holdings card={card} /></dd>
                  </>
                )}
                {card.functions && card.functions.length > 0 && (
                  <>
                    <dt className="text-ink-muted">Functions</dt>
                    <dd>{card.functions.join(' · ')}</dd>
                  </>
                )}
              </dl>

              {card.tags.length > 0 && <Tags tags={card.tags} />}
              {card.oracleTags && card.oracleTags.length > 0 && (
                <ul aria-label="Scryfall tags" className="flex flex-wrap gap-1">
                  {card.oracleTags.map((t) => (
                    <li key={t} className="rounded-xs border border-rule px-1.5 py-0.5 text-xs text-ink-muted">{t}</li>
                  ))}
                </ul>
              )}

              {!parts && <EarmarkSection key={card.name} card={card} />}

              {parts
                ? parts.map((p) => <PairPart key={p.name} part={p} onLeave={onClose} />)
                : card.scryfallId && <YourCopies scryfallId={card.scryfallId} onLeave={onClose} />}

              {!parts && card.scryfallId && <CardPriceHistory key={card.scryfallId} scryfallId={card.scryfallId} />}

              <nav aria-labelledby="inspect-view-on" className="mt-auto flex flex-col gap-1 pt-2">
                <span id="inspect-view-on" className="text-xs voice-semi text-ink-muted">View on</span>
                {/* Every link here is a "view on": the other sites left, this app's Explorer right. */}
                <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
                  {card.href && <OutLink href={card.href} label="Scryfall" Mark={ScryfallMark} compact />}
                  {parts
                    ? parts.map((p) => <OutLink key={p.name} href={edhrecCardUrl(p.name)} label="EDHREC" who={p.name.split(',')[0]} Mark={EdhrecMark} compact />)
                    : <OutLink href={edhrecCardUrl(card.name)} label="EDHREC" Mark={EdhrecMark} compact />}
                  {parts
                    ? parts.map((p) => <OutLink key={p.name} href={tcgplayerSearch(p.name)} label="TCGplayer" who={p.name.split(',')[0]} Mark={TcgplayerMark} compact />)
                    : <OutLink href={tcgplayerSearch(card.name)} label="TCGplayer" Mark={TcgplayerMark} compact />}
                  <Link
                    to="/explore"
                    search={{ a: card.name.split(' // ')[0] } as never}
                    onClick={onClose}
                    title="Open in Explorer"
                    className={`${VIEW_ON} ml-auto -mr-2`}
                  >
                    <ExploreMark className="size-icon-md" />
                    Explorer
                  </Link>
                </div>
              </nav>

              {!parts && card.scryfallId && <SimilarCards scryfallId={card.scryfallId} />}
            </div>
            </div>
          </Dialog.Content>
        )}
      </Dialog.Portal>
    </Dialog.Root>
  );
}

/** A round previous / next button: outside the paper on wide screens, under the art on narrow ones. */
function NavButton({ dir, to, go, inline = false, className = '' }: { dir: 'left' | 'right'; to: GuideCard | null; go: (c: GuideCard) => void; inline?: boolean; className?: string }) {
  const label = `${dir === 'left' ? 'Previous' : 'Next'} card${to ? ` · ${to.name}` : ''}`;
  const place = inline ? '' : 'absolute top-1/2 -translate-y-1/2 border border-rule bg-paper shadow-dialog';
  return (
    <Pressable
      aria-label={label}
      title={label}
      // aria-disabled, not disabled: a focused button that hits the end keeps focus in the dialog (so ←/→ still work).
      aria-disabled={!to}
      onClick={() => to && go(to)}
      className={`touch-hit grid size-9 place-items-center rounded-pill text-ink-muted hover:bg-paper-sunk hover:text-ink aria-disabled:cursor-default aria-disabled:opacity-30 aria-disabled:hover:bg-transparent ${place} ${className}`}
    >
      <Chevron dir={dir} className="size-icon-md" />
    </Pressable>
  );
}

type Part = { name: string; image: string | null; scryfallId: string | null; setCode: string | null; cn: string | null };

/** A partner pairing's two cards, each with its own printing (the pair's own
 *  printing fields are the first card's); null for a single card. */
function pairParts(card: GuideCard): Part[] | null {
  if (!card.partner) return null;
  const lead = card.name.split(' // ')[0];
  return [{ name: lead, image: card.image, scryfallId: card.scryfallId ?? null, setCode: card.setCode, cn: card.cn }, card.partner];
}

/** One card's art; a double-faced printing gets a Turn over control under it (faces from the
 *  catalog, so it shows only once the faces are known). Keyed by the card, so it opens front up. */
function FacedArt({ card }: { card: GuideCard }) {
  const q = useQuery(facesQuery(card.scryfallId));
  const faces = (q.data?.faces ?? []).filter((f) => f.image);
  const [face, setFace] = useState(0);
  const two = faces.length > 1;
  const other = two ? faces[(face + 1) % faces.length] : null;
  return (
    <>
      <BigArt image={two ? faces[face].image ?? null : card.image} name={two ? faces[face].name : card.name} />
      {other && (
        <Pressable
          onClick={() => setFace((f) => (f + 1) % faces.length)}
          title={`Turn over · ${other.name}`}
          className="inline-flex min-h-control items-center gap-1.5 self-center rounded-sm px-2 text-sm voice-semi font-medium text-accent-ink transition-colors duration-150 ease-guide hover:bg-paper-sunk focus-visible:bg-paper-sunk"
        >
          <TurnOverMark className="size-icon-md" />
          Turn over<span className="sr-only"> · {other.name}</span>
        </Pressable>
      )}
    </>
  );
}

function BigArt({ image, name }: { image: string | null; name: string }) {
  if (!image) return <div className="grid aspect-card w-full place-items-center rounded-sm border border-rule bg-paper-sunk p-4 text-center text-sm text-ink-muted">{name}</div>;
  return <img src={large(image)} alt={name} width={672} height={936} className="aspect-card h-auto w-full rounded-card bg-paper-sunk shadow-[0_10px_28px_-14px_var(--theme-scrim)]" />;
}

/** One card of a partner pairing: its printing, cheapest printing and your copies. */
function PairPart({ part, onLeave }: { part: Part; onLeave: () => void }) {
  return (
    <section aria-label={part.name} className="flex flex-col gap-2">
      <h3 className="text-md voice-semi font-medium text-ink">{part.name}</h3>
      <dl className="grid grid-cols-[auto_1fr] gap-x-5 gap-y-1.5 text-sm">
        {part.setCode && (
          <>
            <dt className="text-ink-muted">Printing</dt>
            <dd className="tabular">{[part.setCode, part.cn && `#${part.cn}`].filter(Boolean).join(' · ')}</dd>
          </>
        )}
        {part.scryfallId && <CheapestPrinting scryfallId={part.scryfallId} setCode={part.setCode} cn={part.cn} />}
      </dl>
      {part.scryfallId && <YourCopies scryfallId={part.scryfallId} onLeave={onLeave} />}
    </section>
  );
}

/** One "View on" link: amber ink, no fill until hover/focus — the same for the
 *  other sites and for this app's Explorer. */
const VIEW_ON = 'inline-flex min-h-control cursor-pointer items-center gap-1.5 rounded-sm px-2 text-md voice-semi font-medium text-accent-ink no-underline transition-colors duration-150 ease-guide hover:bg-paper-sunk focus-visible:bg-paper-sunk';

/** A link to another site: that site's monochrome mark + its name (the mark replaces a generic ↗).
 *  `who` names which card it opens (a partner pairing links each card). `compact`: on phones the
 *  site's name is left to screen readers so a row of them fits; `who` stays visible. */
export function OutLink({ href, label, who, Mark, compact = false }: { href: string; label: string; who?: string; Mark: ComponentType<SVGProps<SVGSVGElement>>; compact?: boolean }) {
  const full = who ? `${label} · ${who}` : label;
  return (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      title={`Open on ${full}`}
      className={`${VIEW_ON} -ml-2`}
    >
      <Mark className="size-icon-md" />
      <span className={compact ? 'max-sm:sr-only' : undefined}>{who ? `${label} · ` : label}</span>
      {who}
      <span className="sr-only">(opens in a new tab)</span>
    </a>
  );
}

const FINISHES = [
  { key: 'nonfoil', label: 'Nonfoil' },
  { key: 'foil', label: '✦ Foil' },
] as const;

/** This printing in your collection: per-finish owned / in built decks / unused, the built
 *  decks holding it, and other printings you own. */
function YourCopies({ scryfallId, onLeave }: { scryfallId: string; onLeave: () => void }) {
  const q = useQuery(holdingsQuery(scryfallId));
  const id = useId();
  return (
    <section aria-labelledby={id} className="flex flex-col gap-2">
      <h3 id={id} className="border-b border-rule pb-1 text-sm voice-semi font-medium text-ink">Your copies</h3>
      {q.isPending ? (
        <p role="status" className="text-sm text-ink-muted">Checking your collection…</p>
      ) : q.isError ? (
        <p className="text-sm text-danger">Couldn’t load your copies: {(q.error as Error).message}</p>
      ) : (
        <CopiesBody h={q.data} onLeave={onLeave} />
      )}
    </section>
  );
}

function CopiesBody({ h, onLeave }: { h: HoldingsOut; onLeave: () => void }) {
  const finishes = FINISHES.filter((f) => (h.owned[f.key] ?? 0) > 0);
  const other = h.other_printings_owned;
  const otherNote = other > 0 && (
    <p className="text-sm text-ink-muted">You also own {fmtInt(other)} {other === 1 ? 'copy' : 'copies'} in other printings.</p>
  );
  if (!finishes.length) {
    return (
      <>
        <p className="text-sm text-ink">You don’t own this printing.</p>
        {otherNote}
      </>
    );
  }
  return (
    <>
      <dl className="grid grid-cols-[auto_1fr] gap-x-5 gap-y-1 text-sm">
        {finishes.map((f) => {
          const owned = h.owned[f.key] ?? 0;
          const pledged = h.pledged[f.key] ?? 0;
          return (
            <div key={f.key} className="contents">
              <dt className="text-ink-muted">{f.label}</dt>
              <dd className="tabular">
                <b className="font-bold">{fmtInt(owned)}</b> owned
                {pledged > 0 && <> · {fmtInt(pledged)} in built decks</>}
                {' · '}<span title="Unused = copies you own that aren’t in a built deck" className={h.free[f.key] ? 'text-accent-ink' : 'text-ink-muted'}>{fmtInt(h.free[f.key] ?? 0)} unused</span>
              </dd>
            </div>
          );
        })}
        {h.decks.length > 0 && (
          <>
            <dt className="text-ink-muted">In built decks</dt>
            <dd>
              <ul className="flex flex-col gap-0.5">
                {h.decks.map((d) => (
                  <li key={`${d.slug}|${d.finish}`} className="flex items-baseline gap-2">
                    <Link to="/decks" search={(s) => ({ ...s, deck: d.slug })} onClick={onLeave} className="min-w-0 truncate text-accent-ink underline-offset-4 hover:underline">
                      {d.name}
                    </Link>
                    <span className="shrink-0 text-xs tabular text-ink-muted">×{d.count}{d.finish === 'foil' ? ' ✦' : ''}</span>
                  </li>
                ))}
              </ul>
            </dd>
          </>
        )}
      </dl>
      {otherNote}
    </>
  );
}
