import { Tabs } from 'radix-ui';
import type { ReactNode } from 'react';
import type { GuideCard } from '../../core/guideCard';
import { CopiesTab } from './CopiesTab';
import { FunctionsTab } from './FunctionsTab';
import { PairTab } from './PairTab';
import { shortName, type Part } from './parts';
import { PriceTab } from './PriceTab';
import { PrintingsTab } from './PrintingsTab';
import { SimilarTab } from './SimilarTab';

/** `short`: the part of the label a narrow window shows, so every tab fits. */
type Tab = { key: string; label: string; short?: string; body: ReactNode };

function tabsFor(card: GuideCard, parts: Part[] | null, onLeave: () => void): Tab[] {
  if (parts) return parts.map((p, i) => ({ key: `pair-${i}`, label: shortName(p.name), body: <PairTab part={p} onLeave={onLeave} /> }));
  const functions: Tab = { key: 'functions', label: 'Functions', body: <FunctionsTab card={card} /> };
  const id = card.scryfallId;
  // Without a printing only what the card already carries can be shown.
  if (!id) return card.functions?.length || card.oracleTags?.length ? [functions] : [];
  return [
    { key: 'price', label: 'Price history', short: 'Price', body: <PriceTab scryfallId={id} /> },
    { key: 'printings', label: 'Printings', body: <PrintingsTab scryfallId={id} /> },
    { key: 'similar', label: 'Similar cards', short: 'Similar', body: <SimilarTab scryfallId={id} /> },
    { key: 'copies', label: 'Your copies', body: <CopiesTab key={id} scryfallId={id} onLeave={onLeave} /> },
    functions,
  ];
}

/** The rest about the card, one tab at a time, filling the height left. `value` is the tab
 *  last chosen; a card that doesn't offer it shows its first without forgetting it. */
export function InspectorTabs({ card, parts, value, onValueChange, onLeave }: {
  card: GuideCard; parts: Part[] | null; value: string; onValueChange: (v: string) => void; onLeave: () => void;
}) {
  const tabs = tabsFor(card, parts, onLeave);
  if (!tabs.length) return null;
  return (
    <Tabs.Root value={tabs.some((t) => t.key === value) ? value : tabs[0].key} onValueChange={onValueChange} className="flex min-h-0 flex-1 flex-col">
      <Tabs.List aria-label="More about this card" className="flex shrink-0 gap-3 border-b border-rule sm:gap-5">
        {tabs.map((t) => (
          <Tabs.Trigger
            key={t.key}
            value={t.key}
            aria-label={t.label}
            className="-mb-px cursor-pointer whitespace-nowrap border-b-2 border-transparent pb-1.5 text-sm voice-semi text-ink-muted transition-colors ease-guide hover:text-ink data-[state=active]:border-accent data-[state=active]:text-ink sm:text-md"
          >
            {t.short ? <><span className="lg:hidden">{t.short}</span><span className="max-lg:hidden">{t.label}</span></> : t.label}
          </Tabs.Trigger>
        ))}
      </Tabs.List>
      {tabs.map((t) => (
        // A size container: a tab's parts can give way when it is short.
        <Tabs.Content key={t.key} value={t.key} className="flex min-h-0 flex-1 flex-col overflow-hidden pt-2 [container-type:size] data-[state=inactive]:hidden">
          {t.body}
        </Tabs.Content>
      ))}
    </Tabs.Root>
  );
}
