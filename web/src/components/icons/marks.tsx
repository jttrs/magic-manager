// THE icon set: every mark the app draws, monochrome (currentColor, stroke, mostly a
// 24px grid). Store and site marks after their own logos — ManaPool's lettered cube,
// TCGplayer's fanned cards with a bolt, Card Kingdom's castle in a roundel, Scryfall's
// scrying orb — then the app's own actions and UI glyphs. Size a mark with the
// `size-icon-*` tokens; never draw an <svg> icon anywhere else (a test enforces it).
import { useId, type SVGProps } from 'react';

type MarkProps = SVGProps<SVGSVGElement>;
const base = { viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', strokeWidth: 1.6, strokeLinecap: 'round', strokeLinejoin: 'round', 'aria-hidden': true } as const;

export function ManaPoolMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <path d="M12 2.6 20.4 7.3v9.4L12 21.4l-8.4-4.7V7.3Z" />
      <path d="M3.6 7.3 12 12l8.4-4.7M12 12v9.4" />
      <path d="M14.6 19.4v-7.2L18 10.3v3.5l-3.4 1.9" />
    </svg>
  );
}

export function TcgplayerMark(p: MarkProps) {
  const id = useId();
  return (
    <svg {...base} {...p}>
      <mask id={id}>
        <rect width="24" height="24" fill="#fff" />
        <rect x="7.6" y="2.6" width="8.8" height="18.8" rx="1.6" fill="#000" />
      </mask>
      <g mask={`url(#${id})`}>
        <rect x="2.6" y="5.2" width="7" height="14" rx="1.2" transform="rotate(-14 6.1 12.2)" />
        <rect x="14.4" y="5.2" width="7" height="14" rx="1.2" transform="rotate(14 17.9 12.2)" />
      </g>
      <rect x="8.5" y="3.5" width="7" height="17" rx="1.2" />
      <path d="M12.9 7.4 10.4 12.6h2.1l-1.2 4.2 2.6-5.4h-2.1Z" fill="currentColor" strokeWidth="0.8" />
    </svg>
  );
}

export function CardKingdomMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <circle cx="12" cy="12" r="9.4" />
      <path d="M7.4 16.6V9.2h2.1v1.7h1.45V9.2h2.1v1.7h1.45V9.2h2.1v7.4Z" />
      <path d="M11 16.6v-2.2a1 1 0 0 1 2 0v2.2" />
    </svg>
  );
}

/** A card with a plus badge overlapping its corner (the add-cards action). */
export function AddCardMark(p: MarkProps) {
  const id = useId();
  return (
    <svg {...base} {...p}>
      <mask id={id}>
        <rect width="24" height="24" fill="#fff" />
        <circle cx="17.5" cy="17.5" r="6.4" fill="#000" />
      </mask>
      <g mask={`url(#${id})`}>
        <rect x="3.2" y="2.6" width="12.4" height="17.2" rx="1.6" />
        <path d="M6 6.4h6.8M6 9.2h4.6" />
      </g>
      <circle cx="17.5" cy="17.5" r="4.9" />
      <path d="M17.5 15.3v4.4M15.3 17.5h4.4" />
    </svg>
  );
}

/** Scryfall: a scrying orb on its stand. */
export function ScryfallMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <circle cx="12" cy="10" r="7" />
      <path d="M8.6 7.6a4.2 4.2 0 0 1 3.4-1.8" />
      <path d="M7 16.4 5.6 20.4h12.8L17 16.4" />
    </svg>
  );
}

/** Deck actions share one card silhouette so they read as a family. */
function CardBody({ maskId, x = 3.2 }: { maskId?: string; x?: number }) {
  return <rect x={x} y="2.6" width="12.4" height="17.2" rx="1.6" mask={maskId ? `url(#${maskId})` : undefined} />;
}

/** A card with a pencil across its corner (edit the deck). */
export function EditDeckMark(p: MarkProps) {
  const id = useId();
  return (
    <svg {...base} {...p}>
      <mask id={id}>
        <rect width="24" height="24" fill="#fff" />
        <path d="M21.6 9.4 11.4 19.6l-3.6 1.2 1.2-3.6L19.2 7Z" fill="#000" stroke="#000" strokeWidth="3.4" />
      </mask>
      <CardBody maskId={id} />
      <path d="M20.6 8.4 11 18l-2.6.9.9-2.6L18.9 6.7a1.2 1.2 0 0 1 1.7 1.7Z" />
      <path d="M17.6 8l1.7 1.7" />
    </svg>
  );
}

/** Two offset cards (copy the recipe). */
export function CopyDeckMark(p: MarkProps) {
  const id = useId();
  return (
    <svg {...base} {...p}>
      <mask id={id}>
        <rect width="24" height="24" fill="#fff" />
        <rect x="7.4" y="5.6" width="13.6" height="18.4" rx="2.4" fill="#000" />
      </mask>
      <rect x="3" y="2.4" width="11.6" height="15.8" rx="1.6" mask={`url(#${id})`} />
      <rect x="8.4" y="6.6" width="11.6" height="15.8" rx="1.6" />
    </svg>
  );
}

/** A deck box with cards dropping in (build the deck from your cards). */
export function BuildDeckMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <path d="M4 10.4h16v9.4a1.6 1.6 0 0 1-1.6 1.6H5.6A1.6 1.6 0 0 1 4 19.8Z" />
      <path d="M4 14.2h16" />
      <path d="M12 2.6v6.2M9.4 6.4 12 9l2.6-2.6" />
    </svg>
  );
}

/** A deck box with cards lifting out (break the deck down). */
export function BreakDownMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <path d="M4 10.4h16v9.4a1.6 1.6 0 0 1-1.6 1.6H5.6A1.6 1.6 0 0 1 4 19.8Z" />
      <path d="M4 14.2h16" />
      <path d="M12 8.8V2.6M9.4 5.2 12 2.6l2.6 2.6" />
    </svg>
  );
}

/** A deck box with a plus (start a new deck). */
export function NewDeckMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <path d="M3.4 8.6h12v11.2a1.6 1.6 0 0 1-1.6 1.6H5a1.6 1.6 0 0 1-1.6-1.6Z" />
      <path d="M3.4 12.4h12" />
      <path d="M18.6 2.6v7M15.1 6.1h7" />
    </svg>
  );
}

/** A card arriving from a link (import a deck from a deck-builder URL). */
export function ImportDeckMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <rect x="3.2" y="5.6" width="12.4" height="15.8" rx="1.6" />
      <path d="M6 10h6.8M6 12.8h4.6" />
      <path d="M21 2.8 15 8.8M15 4.8v4h4" />
    </svg>
  );
}

/** EDHREC: a commander's crown over a card (their deck-data pages). */
export function EdhrecMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <rect x="5.4" y="8.6" width="13.2" height="12.8" rx="1.6" />
      <path d="M5.4 6.6 8 3.6l2.6 2.4L12 2.8l1.4 3.2L16 3.6l2.6 3H5.4Z" />
      <path d="M8.6 13h6.8M8.6 16.4h4.4" />
    </svg>
  );
}

/** A magnifier over a card (explore this card). */
export function ExploreMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <rect x="3.2" y="2.6" width="11.4" height="16" rx="1.6" />
      <circle cx="15.4" cy="15.2" r="4" />
      <path d="m18.3 18.1 2.9 2.9" />
    </svg>
  );
}

/** A price tag (what this costs). */
export function PriceMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <path d="M3.4 12.6V4.8a1.4 1.4 0 0 1 1.4-1.4h7.8l8 8a1.6 1.6 0 0 1 0 2.3l-6.9 6.9a1.6 1.6 0 0 1-2.3 0Z" />
      <circle cx="8.2" cy="8.2" r="1.5" />
    </svg>
  );
}

/** A price line over its axes: price history. */
export function TrendMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <path d="M3.5 3.5v17h17" />
      <path d="m7 15.5 4-4.5 3.2 2.6 5.3-7.1" />
    </svg>
  );
}

/** A product box under a magnifier (find the products your cards came from). */
export function FindProductsMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <path d="M3 8.2 9.6 5l6.6 3.2v7.4L9.6 18.8 3 15.6Z" />
      <path d="M3 8.2l6.6 3.2 6.6-3.2M9.6 11.4v7.4" />
      <circle cx="17.2" cy="16.6" r="3.2" />
      <path d="m19.6 19 2.2 2.2" />
    </svg>
  );
}

/** A browser window with tabs, an arrow coming in (read the product pages open in your tabs). */
export function ReadTabsMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <path d="M3 7.6V5.2A1.4 1.4 0 0 1 4.4 3.8h4.4l1.4 2.4h9.4a1.4 1.4 0 0 1 1.4 1.4v10.6a1.4 1.4 0 0 1-1.4 1.4H11" />
      <path d="M3 7.6h18" />
      <path d="M3 14.8h6.4M6.6 12l2.8 2.8-2.8 2.8" />
    </svg>
  );
}

/** A store receipt with an arrow coming in (read your store orders). */
export function ReadOrdersMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <path d="M5 2.8h11v18.4l-1.8-1.2-1.8 1.2-1.9-1.2-1.8 1.2-1.9-1.2L5 21.2Z" />
      <path d="M8 7.2h5M8 10.4h5M8 13.6h2.6" />
      <path d="M21.4 12.4h-6.6M17.4 9.8l-2.6 2.6 2.6 2.6" />
    </svg>
  );
}

/** A card with tally marks (count the cards you have). */
export function CountCardsMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <rect x="4.6" y="2.8" width="12.2" height="17.4" rx="1.4" />
      <path d="M7.8 7.6v6.8M10.2 7.6v6.8M12.6 7.6v6.8" />
      <path d="M6.6 13.2 14.4 8.8" />
      <path d="m15.8 17.6 2 2 3.6-4.4" />
    </svg>
  );
}

/** Commander Spellbook: an open spellbook with a spark over its spine. */
export function SpellbookMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <path d="M12 9.2c-2.2-1.5-5.2-1.9-8.6-1.3v12c3.4-.6 6.4-.2 8.6 1.3 2.2-1.5 5.2-1.9 8.6-1.3v-12c-3.4-.6-6.4-.2-8.6 1.3Z" />
      <path d="M12 9.2v12" />
      <path d="M12 2.4v3.4M10.3 4.1h3.4" />
    </svg>
  );
}

/** A ranked list under a circling arrow (read it again from the source). */
export function RereadMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <path d="M4 5.4h8M4 9.4h6M4 13.4h4" />
      <path d="M20.2 14.2a5.6 5.6 0 1 1-1.9-4.3" />
      <path d="M18.6 6.6v3.4H15.2" />
    </svg>
  );
}

/** Combos: an endless loop — cards that go infinite together. */
export function ComboMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <path d="M12 12c-1.7-2.3-3.2-3.6-5-3.6a3.6 3.6 0 0 0 0 7.2c1.8 0 3.3-1.3 5-3.6Zm0 0c1.7 2.3 3.2 3.6 5 3.6a3.6 3.6 0 0 0 0-7.2c-1.8 0-3.3 1.3-5 3.6Z" />
    </svg>
  );
}

/** A shopping basket with a list line (copy a buy list for what's missing). */
export function BuyListMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <path d="M3.4 9.2h17.2l-1.8 10a1.6 1.6 0 0 1-1.6 1.4H6.8a1.6 1.6 0 0 1-1.6-1.4Z" />
      <path d="m8 9.2 3-5.8M16 9.2l-3-5.8" />
      <path d="M8.6 13.4h6.8M9.4 16.6h5.2" />
    </svg>
  );
}

/** Two crossing arrows (shuffle: deal a fresh order). */
export function ShuffleMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <path d="M3 7h3.6c2 0 3.2.9 4.4 2.6l2 3c1.2 1.7 2.4 2.6 4.4 2.6H20.6" />
      <path d="M3 17h3.6c1.6 0 2.7-.6 3.6-1.6M13.8 8.6c.9-1 2-1.6 3.6-1.6h3.2" />
      <path d="m18.4 4.6 2.4 2.4-2.4 2.4M18.4 13.2l2.4 2.4-2.4 2.4" />
    </svg>
  );
}

/** A circling arrow (check again — e.g. recheck for the cheapest printing). */
export function RefreshMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <path d="M19.4 13.2a7.4 7.4 0 1 1-2.2-6.3" />
      <path d="M18.2 3.4v4.2H14" />
    </svg>
  );
}

/** Copy a list: two offset sheets, the front one ruled with three dotted list
 *  lines (copy the marked cards as a list). Drawn at the app's 24px grid. */
export function CopyListMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <path d="M8.5 6.5V4.4A1.4 1.4 0 0 1 9.9 3h8.7A1.4 1.4 0 0 1 20 4.4v11.2a1.4 1.4 0 0 1-1.4 1.4h-2.1" />
      <rect x="4" y="6.5" width="12.5" height="14.5" rx="1.4" />
      <path d="M7.2 10.8h0M7.2 13.8h0M7.2 16.8h0" strokeWidth={2} />
      <path d="M9.8 10.8h3.8M9.8 13.8h3.8M9.8 16.8h2.6" />
    </svg>
  );
}

// ── UI glyphs and app actions (moved here from the components that drew them) ──

const small = { viewBox: '0 0 16 16', fill: 'none', stroke: 'currentColor', strokeLinecap: 'round', strokeLinejoin: 'round', 'aria-hidden': true } as const;

/** Bars shortening downward with a down-arrow beside them (sort). */
export function SortMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <path d="M4 6h10M4 11h7M4 16h4" />
      <path d="M18 5v13M15 15l3 3 3-3" />
    </svg>
  );
}

/** Two ruled heads, each over its rows (group by). */
export function GroupMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <path d="M3.5 4.5h17M6.5 8h11M6.5 11h11" />
      <path d="M3.5 14.5h17M6.5 18h11" />
    </svg>
  );
}

export function GridMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <rect x="4" y="4" width="6.5" height="6.5" rx="1" />
      <rect x="13.5" y="4" width="6.5" height="6.5" rx="1" />
      <rect x="4" y="13.5" width="6.5" height="6.5" rx="1" />
      <rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1" />
    </svg>
  );
}

export function ListMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <path d="M8.5 6h11.5M8.5 12h11.5M8.5 18h11.5" />
      <path d="M4 6h.5M4 12h.5M4 18h.5" strokeWidth={2.4} />
    </svg>
  );
}

/** A card added to the marked list (list + check) or not yet (list + plus). */
export function MarkListMark({ on, ...p }: MarkProps & { on: boolean }) {
  return (
    <svg {...base} strokeWidth={1.8} {...p}>
      <path d="M4 6h11M4 11h11M4 16h6" />
      {on ? <path d="M13.5 17l2.5 2.5 5-5.5" /> : <path d="M17 13.5v7M13.5 17h7" />}
    </svg>
  );
}

/** A bookmark: earmark a card (filled once it is). */
export function EarmarkMark({ on, ...p }: MarkProps & { on: boolean }) {
  return (
    <svg {...base} {...p}>
      <path d="M6.4 3.4h11.2v17.2L12 16.4l-5.6 4.2Z" fill={on ? 'currentColor' : 'none'} />
    </svg>
  );
}

export function UndoMark(p: MarkProps) {
  return (
    <svg {...small} strokeWidth={1.6} {...p}>
      <path d="M3.5 6.5h6a3.5 3.5 0 0 1 0 7H6" />
      <path d="M6 3.5 3 6.5l3 3" />
    </svg>
  );
}

export function GearMark(p: MarkProps) {
  return (
    <svg {...small} {...p}>
      <path d="M8 1.6v1.9M8 12.5v1.9M14.4 8h-1.9M3.5 8H1.6M12.5 3.5l-1.35 1.35M4.85 11.15 3.5 12.5M12.5 12.5l-1.35-1.35M4.85 4.85 3.5 3.5" strokeWidth={2} />
      <circle cx="8" cy="8" r="4.1" strokeWidth={1.5} />
      <circle cx="8" cy="8" r="1.6" strokeWidth={1.4} />
    </svg>
  );
}

export function FlagMark(p: MarkProps) {
  return (
    <svg {...small} strokeWidth={1.5} {...p}>
      <path d="M3.5 14.5V2" />
      <path d="M3.5 2.8h8.2l-1.9 2.9 1.9 2.9H3.5" />
    </svg>
  );
}

export function PersonMark(p: MarkProps) {
  return (
    <svg {...small} strokeWidth={1.5} {...p}>
      <circle cx="8" cy="5.4" r="2.9" />
      <path d="M2.6 14.2c.6-2.9 2.8-4.5 5.4-4.5s4.8 1.6 5.4 4.5" />
    </svg>
  );
}

/** A person with a plus (invite someone). */
export function InviteMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <circle cx="9.5" cy="8" r="3.6" />
      <path d="M2.8 20.2c.8-3.8 3.6-6 6.7-6s5.9 2.2 6.7 6" />
      <path d="M18.6 6.6v6M15.6 9.6h6" />
    </svg>
  );
}

/** Three short rules (background jobs). */
export function JobsMark(p: MarkProps) {
  return (
    <svg {...small} strokeWidth={1.6} {...p}>
      <path d="M3 4.5h10M3 8h10M3 11.5h6" />
    </svg>
  );
}

/** A plug (the browser companion). */
export function PlugMark(p: MarkProps) {
  return (
    <svg {...small} strokeWidth={1.5} {...p}>
      <path d="M6 2.5v3M10 2.5v3M4.5 5.5h7v2.5a3.5 3.5 0 0 1-7 0z" />
      <path d="M8 11.5v2" />
    </svg>
  );
}

/** Two chain links (a deck link / URL). */
export function LinkMark(p: MarkProps) {
  return (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth={1.5} strokeLinecap="round" aria-hidden="true" {...p}>
      <path d="M8.5 11.5a3 3 0 0 0 4.2 0l2.6-2.6a3 3 0 0 0-4.2-4.2L10 5.8" />
      <path d="M11.5 8.5a3 3 0 0 0-4.2 0l-2.6 2.6a3 3 0 0 0 4.2 4.2l1.1-1.1" />
    </svg>
  );
}

/** A broken link (a scraper that's down). */
export function BrokenLinkMark(p: MarkProps) {
  return (
    <svg {...small} strokeWidth={1.5} {...p}>
      <path d="M6.6 9.4 5 11a2 2 0 0 1-2.9-2.9l1.6-1.6M9.4 6.6 11 5a2 2 0 0 1 2.9 2.9l-1.6 1.6M5.2 2.4l.5 1.7M2.4 5.2l1.7.5M10.8 13.6l-.5-1.7M13.6 10.8l-1.7-.5" />
    </svg>
  );
}

/** Done / copied / chosen. */
export function CheckMark(p: MarkProps) {
  return (
    <svg {...small} strokeWidth={1.9} {...p}>
      <path d="M3.5 8.5l3 3 6-7" />
    </svg>
  );
}

/** Add one (the tally chip, the amount picker). */
export function PlusMark(p: MarkProps) {
  return (
    <svg {...small} strokeWidth={1.6} {...p}>
      <path d="M8 3v10M3 8h10" />
    </svg>
  );
}

/** Take one away. */
export function MinusMark(p: MarkProps) {
  return (
    <svg {...small} strokeWidth={1.6} {...p}>
      <path d="M3 8h10" />
    </svg>
  );
}

/** Close / clear / remove. */
export function CloseMark(p: MarkProps) {
  return (
    <svg {...small} strokeWidth={1.6} {...p}>
      <path d="M4 4l8 8M12 4l-8 8" />
    </svg>
  );
}

/** The small filled caret on a select or menu trigger. */
export function CaretMark(p: MarkProps) {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true" {...p}>
      <path d="M4.5 6.5h7L8 10.5z" fill="currentColor" />
    </svg>
  );
}

/** The ⓘ of an explanation. */
export function InfoMark(p: MarkProps) {
  return (
    <svg {...small} {...p}>
      <circle cx="8" cy="8" r="6.4" strokeWidth={1.4} />
      <path d="M8 7.2v4M8 4.9v.1" strokeWidth={1.6} />
    </svg>
  );
}

/** ‹ › — a draggable split handle. */
export function ResizeMark(p: MarkProps) {
  return (
    <svg viewBox="0 0 16 8" fill="none" stroke="currentColor" strokeWidth={1.5} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" {...p}>
      <path d="M5 1 2 4l3 3M11 1l3 3-3 3" />
    </svg>
  );
}

/** A shopping cart with a check (audit a store cart against your collection). */
export function CartCheckMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <path d="M3 4.5h2.2l2.2 10.2h9.8l2-7.2H6.4" />
      <circle cx="9.5" cy="18.8" r="1.3" />
      <circle cx="16" cy="18.8" r="1.3" />
      <path d="M10.4 10.6l1.8 1.8 3.4-3.6" />
    </svg>
  );
}

/** Turn a double-faced card over: a card with an arrow curling round it. */
export function TurnOverMark(p: MarkProps) {
  return (
    <svg {...base} {...p}>
      <rect x="8" y="5" width="8" height="12" rx="1.2" />
      <path d="M4.6 14.4a7.6 7.6 0 0 0 14.8 1.8" />
      <path d="m19.6 12.4-.2 3.8-3.6-1.2" />
    </svg>
  );
}
