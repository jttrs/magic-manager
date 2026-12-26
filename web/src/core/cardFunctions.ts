import type { CardFunctionOut, FunctionFamilyOut } from './api';

/** The *Card functions* picker (what a card's text does): pure list + label rules. */

export type FunctionMatch = 'any' | 'all';
export type FunctionChoice = { ids: string[]; match: FunctionMatch };
export const NO_CHOICE: FunctionChoice = { ids: [], match: 'any' };

/** The families holding a function that matches every typed word (in its label, its
 *  description or its family's name); everything when nothing is typed. */
export function searchFunctions(families: readonly FunctionFamilyOut[], query: string): FunctionFamilyOut[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return [...families];
  return families.flatMap((fam) => {
    const functions = fam.functions.filter((f) => {
      const text = `${fam.label} ${f.label} ${f.about}`.toLowerCase();
      return words.every((w) => text.includes(w));
    });
    return functions.length ? [{ ...fam, functions }] : [];
  });
}

export function functionLabels(families: readonly FunctionFamilyOut[]): Map<string, string> {
  return new Map(families.flatMap((fam) => fam.functions.map((f: CardFunctionOut) => [f.id, f.label] as const)));
}

/** The closed picker's text: "Board wipe", "Board wipe +2", or the prompt. */
export function choiceSummary(ids: readonly string[], labels: ReadonlyMap<string, string>): string {
  if (!ids.length) return 'Any function';
  const first = labels.get(ids[0]!) ?? ids[0]!;
  return ids.length === 1 ? first : `${first} +${ids.length - 1}`;
}

/** Keep a card? Undefined ids = nothing chosen, so nothing is filtered. */
export const doesFunctions = (oracleId: string | null | undefined, ids: ReadonlySet<string> | undefined): boolean =>
  !ids || (oracleId != null && ids.has(oracleId));
