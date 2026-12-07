import { afterEach, describe, expect, it, vi } from 'vitest';
import { forgetSearches, lastSearch, rememberSearch } from './lastSearch';

function stubSession(opts: { failReads?: boolean; failWrites?: boolean } = {}) {
  const m = new Map<string, string>();
  vi.stubGlobal('sessionStorage', {
    getItem: (k: string) => { if (opts.failReads) throw new Error('blocked'); return m.get(k) ?? null; },
    setItem: (k: string, v: string) => { if (opts.failWrites) throw new Error('full'); m.set(k, v); },
    removeItem: (k: string) => { m.delete(k); },
  });
  return m;
}

afterEach(() => {
  forgetSearches();
  vi.unstubAllGlobals();
});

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
    stubSession({ failReads: true, failWrites: true });
    rememberSearch('/decks', { status: 'built' });
    expect(lastSearch('/decks')).toEqual({ status: 'built' });
  });

  it('keeps the newest search when storage is full (writes fail, reads work)', () => {
    const stored = stubSession();
    rememberSearch('/decks', { status: 'built' });
    vi.stubGlobal('sessionStorage', {
      getItem: (k: string) => stored.get(k) ?? null,
      setItem: () => { throw new Error('full'); },
      removeItem: (k: string) => { stored.delete(k); },
    });
    rememberSearch('/decks', { status: 'unbuilt' });
    rememberSearch('/market', { subject: 'sld' });
    expect(lastSearch('/decks')).toEqual({ status: 'unbuilt' });
    expect(lastSearch('/market')).toEqual({ subject: 'sld' });
  });

  it('never replays a one-shot key (Decks add opens the add review once)', () => {
    stubSession();
    rememberSearch('/decks', { deck: 'my-deck', add: true, status: ['built'] });
    rememberSearch('/market', { subject: 'deck', add: true });
    expect(lastSearch('/decks')).toEqual({ deck: 'my-deck', status: ['built'] });
    expect(lastSearch('/market')).toEqual({ subject: 'deck', add: true });
  });

  it('forgets everything when the session ends', () => {
    const stored = stubSession();
    rememberSearch('/decks', { q: 'secret' });
    forgetSearches();
    expect(lastSearch('/decks')).toEqual({});
    expect(stored.size).toBe(0);
  });
});
