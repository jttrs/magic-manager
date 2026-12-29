import type { GuideCard } from '../../core/guideCard';
import { Pressable } from '../controls/Pressable';
import { Chevron } from '../icons/Chevron';

/** A round previous / next button: outside the paper on wide screens, under the art on narrow ones. */
export function StepButton({ dir, to, go, inline = false, className = '' }: { dir: 'left' | 'right'; to: GuideCard | null; go: (c: GuideCard) => void; inline?: boolean; className?: string }) {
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
