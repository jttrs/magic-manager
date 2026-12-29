import type { ComponentType, SVGProps } from 'react';

/** One "View on" link: amber ink, no fill until hover/focus — the same for the
 *  other sites and for this app's Explorer. */
export const VIEW_ON = 'inline-flex min-h-control cursor-pointer items-center gap-1.5 rounded-sm px-2 text-md voice-semi font-medium text-accent-ink no-underline transition-colors duration-150 ease-guide hover:bg-paper-sunk focus-visible:bg-paper-sunk';

/** A link to another site: that site's monochrome mark + its name (the mark replaces a generic ↗).
 *  `who` names which card it opens (a partner pairing links each card). `compact`: on phones the
 *  site's name is left to screen readers so a row of them fits; `who` stays visible.
 *  `className` places it (default: pulled left so its ink lines up with the text above). */
export function OutLink({ href, label, who, Mark, compact = false, className = '-ml-2' }: { href: string; label: string; who?: string; Mark: ComponentType<SVGProps<SVGSVGElement>>; compact?: boolean; className?: string }) {
  const full = who ? `${label} · ${who}` : label;
  return (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      title={`Open on ${full}`}
      className={`${VIEW_ON} ${className}`}
    >
      <Mark className="size-icon-md shrink-0" />
      <span className={compact ? 'max-sm:sr-only' : undefined}>{who ? `${label} · ` : label}</span>
      {who && <span className="min-w-0 truncate">{who}</span>}
      <span className="sr-only">(opens in a new tab)</span>
    </a>
  );
}
