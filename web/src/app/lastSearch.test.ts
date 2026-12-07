import { afterEach, describe, expect, it, vi } from 'vitest';
import { lastSearch, rememberSearch } from './lastSearch';

function stubSession(opts: { failWrites?: boolean } = {}) {
  const m = new Map<string, string>();
  vi.stubGlobal('sessionStorage', {
    getItem: (k: string) => { if (opts.failWrites) throw new Error('blocked'); return m.get(k) ?? null; },
    setItem: (k: string, v: string) => { if (opts.failWrites) throw new Error('blocked'); m.set(k, v); },
  });
}

afterEach(() => vi.unstubAllGlobals());

describe('lastSearch', () => {
  it('returns each page as it was left, and nothing for a page never seen', () => {
    stubSession();
    rememberSearch('/explore', { mode: 'surf', surf: 'x' });
    rememberSearch('/collection', { families: ['fin'] });
    rememberSearch('/explore', { mode: 'rankings', color: 'wu' });
    expect(lastSearch('/explore')).toEqual({ mode: 'rankings', color: 'wu' });
    expect(lastSearch('/collection')).toEqual({ families: ['fin'] });
    expect(lastSearch('/market')).toEqual({});
  });

  it('keeps working in memory when storage is blocked', () => {
    stubSession({ failWrites: true });
    rememberSearch('/decks', { status: 'built' });
    expect(lastSearch('/decks')).toEqual({ status: 'built' });
  });
});
