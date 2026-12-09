// Card inspector stepping: the cards either side of the one being inspected.

/** Previous / next in `list` around `key`; no wrap. `index` is -1 (both null) when `key` isn't listed. */
export function neighbors<T extends { key: string }>(list: readonly T[], key: string | null): { prev: T | null; next: T | null; index: number } {
  const index = key == null ? -1 : list.findIndex((c) => c.key === key);
  if (index < 0) return { prev: null, next: null, index: -1 };
  return { prev: list[index - 1] ?? null, next: list[index + 1] ?? null, index };
}
