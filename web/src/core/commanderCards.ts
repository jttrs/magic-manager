// A commander's cards by what its rules text does → the shared guide sections.
import type { CommanderCardOut, CommanderCardsOut } from './api';
import { fmtInt } from './format';
import { fromPrinting, type GuideCard, type GuideGroup } from './guideCard';

type Section = GuideGroup & { level: 1 | 2; noun: string; meta: string };

/** Cards per section at first, and for the sections you pick. */
export const FIRST_CARDS = 24;
export const PICKED_CARDS = 300;

export const RELATIONS = [
  { id: 'same', label: 'Does the same' },
  { id: 'payoff', label: 'Pays off what it does' },
  { id: 'enabler', label: 'Feeds what it does' },
] as const;

/** Two functions and a count: a long list would squeeze the card's name out of its row. */
const brief = (xs: string[]) => [xs.slice(0, 2).join(', '), xs.length > 2 ? `+${xs.length - 2}` : ''].filter(Boolean).join(' ');

function guide(oracleId: string, c: CommanderCardOut, section?: string): GuideCard {
  const others = c.does.filter((d) => d !== section);
  return {
    ...fromPrinting(c.printing),
    key: oracleId,
    pct: c.inclusion_pct ?? null,
    owned: null,
    tags: c.owned ? [`${c.owned} owned · ${c.free} unused`] : [],
    note: others.length ? `${section ? 'also: ' : ''}${brief(others)}` : null,
  };
}

const count = (shown: number, total: number) => (shown < total ? `first ${fmtInt(shown)} of ${fmtInt(total)}` : fmtInt(total));

/** Best fits first, then one group per relation with a section per function. */
export function commanderSections(d: CommanderCardsOut): Section[] {
  const items = (ids: string[], section?: string) => ids.flatMap((o) => (d.cards[o] ? [guide(o, d.cards[o], section)] : []));
  const out: Section[] = [];
  if (d.best.cards.length) {
    out.push({ key: 'best', label: 'Best fits', level: 1, noun: 'group', items: items(d.best.cards), meta: count(d.best.cards.length, d.best.total) });
  }
  for (const r of RELATIONS) {
    const sections = d.sections.filter((s) => s.relation === r.id && s.cards.length > 0);
    if (!sections.length) continue;
    out.push({ key: r.id, label: r.label, level: 1, noun: 'group', items: [], meta: `${sections.length} ${sections.length === 1 ? 'function' : 'functions'}` });
    for (const s of sections) out.push({ key: s.id, label: s.label, level: 2, noun: 'function', items: items(s.cards, s.label), meta: count(s.cards.length, s.total) });
  }
  return out;
}
