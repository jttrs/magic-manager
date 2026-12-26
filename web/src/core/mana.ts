// Mana symbols: Scryfall's `{2}{U}{R}` cost strings → symbol tokens, their
// spoken names (for screen readers) and Scryfall's official symbol SVGs.
// Framework-free; components/ManaSymbols.tsx renders them.

const COLOR: Record<string, string> = { W: 'white', U: 'blue', B: 'black', R: 'red', G: 'green', C: 'colorless' };
const WORD: Record<string, string> = { ...COLOR, X: 'X', Y: 'Y', Z: 'Z', S: 'snow', T: 'tap', Q: 'untap', E: 'energy' };
const WUBRG = 'WUBRG';

/** `{2}{W/U}{G/P}` → `['2', 'W/U', 'G/P']`; only the front face of a `A // B` cost. */
export function parseMana(cost: string | null | undefined): string[] {
  const front = (cost ?? '').split(' // ')[0];
  return [...front.matchAll(/\{([^}]+)\}/g)].map((m) => m[1].toUpperCase());
}

/** Scryfall's SVG for one symbol (the same files its `/symbology` lists). */
export const symbolUrl = (sym: string): string => `https://svgs.scryfall.io/card-symbols/${encodeURIComponent(sym.replace(/\//g, ''))}.svg`;

/** One symbol in words: `2` → "2", `U` → "blue", `W/U` → "white or blue", `G/P` → "Phyrexian green". */
function spokenSymbol(sym: string): string {
  const parts = sym.split('/');
  if (parts.length === 2 && parts[1] === 'P') return `Phyrexian ${WORD[parts[0]] ?? parts[0]}`;
  if (parts.length > 1) return parts.map((p) => WORD[p] ?? p).join(' or ');
  return WORD[sym] ?? sym;
}

export const spokenMana = (syms: readonly string[]): string => (syms.length ? syms.map(spokenSymbol).join(', ') : 'none');

/** Colour identity letters in WUBRG order as symbols; colourless = `C`. */
export function identitySymbols(colors: readonly string[]): string[] {
  const known = colors.filter((c) => WUBRG.includes(c)).sort((a, b) => WUBRG.indexOf(a) - WUBRG.indexOf(b));
  return known.length ? known : ['C'];
}

/** The colour toggles, in WUBRG order then colourless (letters as filters store them). */
export const COLORS = ['w', 'u', 'b', 'r', 'g', 'c'] as const;
export const COLOR_NAME: Record<(typeof COLORS)[number], string> = { w: 'White', u: 'Blue', b: 'Black', r: 'Red', g: 'Green', c: 'Colorless' };

/** One colour letter in words (`W` or `w` → "White"); undefined for anything else (`WU`). */
export const colorName = (letter: string): string | undefined => COLOR_NAME[letter.toLowerCase() as keyof typeof COLOR_NAME];

/** Colour letters from a URL: known ones only, in WUBRG order; colourless only on its own. */
export function colorLetters(raw: string): string {
  const v = raw.toLowerCase();
  const colors = COLORS.filter((c) => c !== 'c' && v.includes(c)).join('');
  return colors || (v.includes('c') ? 'c' : '');
}

/** Toggle one color letter; colorless and colors exclude each other. */
export function toggleColor(colors: string, letter: string): string {
  const has = colors.includes(letter);
  if (letter === 'c') return has ? '' : 'c';
  const next = has ? colors.replace(letter, '') : colors.replace('c', '') + letter;
  return COLORS.filter((c) => next.includes(c)).join('');
}

export const COLOR_MATCHES = ['includes', 'exact', 'within'] as const;
export type ColorMatch = (typeof COLOR_MATCHES)[number];

/** Does a colour identity (`WUG`, `C` = colourless, null = unknown) fit the chosen letters?
 *  includes = has all of them, maybe more; exact = those and no others; within = no colour
 *  outside them (colourless fits). Chosen colourless means colourless only. */
export function matchesColors(identity: string | null | undefined, chosen: string, match: ColorMatch): boolean {
  if (!chosen) return true;
  if (!identity) return false;
  const have = identity.toLowerCase().replace('c', '');
  if (chosen === 'c') return !have;
  const hasAll = [...chosen].every((c) => have.includes(c));
  const noOther = [...have].every((c) => chosen.includes(c));
  return match === 'includes' ? hasAll : match === 'exact' ? hasAll && noOther : noOther;
}
