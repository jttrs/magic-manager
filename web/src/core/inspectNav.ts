// Card inspector stepping: the cards either side of the one being inspected.

/** Previous / next in `list` around `key`; no wrap. `index` is -1 (both null) when `key` isn't listed. */
export function neighbors<T extends { key: string }>(list: readonly T[], key: string | null): { prev: T | null; next: T | null; index: number } {
  const index = key == null ? -1 : list.findIndex((c) => c.key === key);
  if (index < 0) return { prev: null, next: null, index: -1 };
  return { prev: list[index - 1] ?? null, next: list[index + 1] ?? null, index };
}

/** First copy of each key, order kept (a card listed in several sections is one stop). Same list back when nothing repeats. */
export function uniqueByKey<T extends { key: string }>(list: readonly T[]): readonly T[] {
  const seen = new Set<string>();
  const out = list.filter((c) => !seen.has(c.key) && !!seen.add(c.key));
  return out.length === list.length ? list : out;
}

/** The same cards in the same order. */
export const sameCards = (a: readonly { key: string }[], b: readonly { key: string }[]): boolean =>
  a.length > 0 && a.length === b.length && a.every((c, i) => c.key === b[i]!.key);

type Named = { name: string; setCode: string | null; cn: string | null };

/** What the way back is called: the card's name, and which printing when the open card is another of it. */
export const backName = (to: Named, open: Named | undefined): string =>
  to.name === open?.name && to.setCode ? `${to.name} (${to.setCode} #${to.cn})` : to.name;
