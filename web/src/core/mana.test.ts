import { describe, expect, it } from 'vitest';
import { colorLetters, identitySymbols, matchesColors, parseMana, spokenMana, symbolUrl, toggleColor } from './mana';

describe('mana symbols', () => {
  it('parses a cost, front face only', () => {
    expect(parseMana('{2}{U}{R}')).toEqual(['2', 'U', 'R']);
    expect(parseMana('{1}{G} // {3}')).toEqual(['1', 'G']);
    expect(parseMana(null)).toEqual([]);
  });
  it('names symbols for screen readers', () => {
    expect(spokenMana(['2', 'W/U', 'G/P', 'X'])).toBe('2, white or blue, Phyrexian green, X');
    expect(spokenMana([])).toBe('none');
  });
  it('points at Scryfall symbol files', () => {
    expect(symbolUrl('W/U')).toBe('https://svgs.scryfall.io/card-symbols/WU.svg');
    expect(symbolUrl('10')).toBe('https://svgs.scryfall.io/card-symbols/10.svg');
  });
  it('orders colour identity WUBRG, colourless as C', () => {
    expect(identitySymbols(['G', 'W', 'B'])).toEqual(['W', 'B', 'G']);
    expect(identitySymbols([])).toEqual(['C']);
  });
  it('toggles colours in WUBRG order; colourless excludes colours', () => {
    expect(toggleColor('', 'u')).toBe('u');
    expect(toggleColor('u', 'w')).toBe('wu');
    expect(toggleColor('wu', 'w')).toBe('u');
    expect(toggleColor('wu', 'c')).toBe('c');
    expect(toggleColor('c', 'r')).toBe('r');
    expect(toggleColor('c', 'c')).toBe('');
  });
  it('cleans colour letters from a URL', () => {
    expect(colorLetters('GWx')).toBe('wg');
    expect(colorLetters('wc')).toBe('w');
    expect(colorLetters('C')).toBe('c');
    expect(colorLetters('')).toBe('');
  });
  it('matches a colour identity against the chosen colours', () => {
    const hits = (chosen: string, m: 'includes' | 'exact' | 'within') => ['W', 'WU', 'WUB', 'C', null].filter((id) => matchesColors(id, chosen, m));
    expect(hits('wu', 'includes')).toEqual(['WU', 'WUB']);
    expect(hits('wu', 'exact')).toEqual(['WU']);
    expect(hits('wu', 'within')).toEqual(['W', 'WU', 'C']);
    expect(hits('c', 'includes')).toEqual(['C']);
    expect(hits('', 'exact')).toHaveLength(5);
  });
});
