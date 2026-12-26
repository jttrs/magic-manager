import { ToggleGroup } from 'radix-ui';
import { useId, type ReactNode } from 'react';
import { COLOR_NAME, COLORS, symbolUrl, toggleColor } from '../core/mana';
import { RailField } from './controls/RailField';

/** Colour filter: the six mana symbols as toggles (white · blue · black · red · green ·
 *  colourless). An "on" symbol sits on an amber disc at full strength; off ones are dimmed.
 *  `value` is the chosen letters (`wu`); colourless and the colours switch each other off. */
export function ColorToggles({ label, value, onChange, labelExtra }: { label: string; value: string; onChange: (v: string) => void; labelExtra?: ReactNode }) {
  const id = useId();
  return (
    <RailField label={label} labelId={id} extra={labelExtra}>
      <ToggleGroup.Root
        type="multiple"
        aria-labelledby={id}
        value={[...value]}
        onValueChange={(next) => {
          const changed = COLORS.find((c) => next.includes(c) !== value.includes(c));
          if (changed) onChange(toggleColor(value, changed));
        }}
        className="grid grid-cols-[repeat(6,minmax(0,2rem))] gap-1.5 pointer-coarse:grid-cols-[repeat(6,minmax(0,var(--spacing-control-coarse)))]"
      >
        {COLORS.map((c) => (
          <ToggleGroup.Item
            key={c}
            value={c}
            aria-label={COLOR_NAME[c]}
            title={COLOR_NAME[c]}
            className="group grid aspect-square w-full cursor-pointer place-items-center rounded-pill border border-chrome-line text-sm voice-semi text-on-chrome-muted transition-[color,background-color,border-color] ease-guide hover:border-on-chrome-muted hover:text-on-chrome data-[state=on]:border-accent data-[state=on]:bg-accent data-[state=on]:text-on-accent"
          >
            {/* The alt letter shows only if the symbol art can't load; the button's name is its aria-label. */}
            <img src={symbolUrl(c.toUpperCase())} alt={c.toUpperCase()} width={20} height={20} decoding="async" draggable={false} className="size-[64%] rounded-pill opacity-70 transition-opacity ease-guide group-hover:opacity-100 group-data-[state=on]:opacity-100" />
          </ToggleGroup.Item>
        ))}
      </ToggleGroup.Root>
    </RailField>
  );
}
