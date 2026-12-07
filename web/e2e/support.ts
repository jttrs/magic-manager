import { test as base, expect, type Page } from '@playwright/test';
import compare from './fixtures/compare.json' with { type: 'json' };
import commanders from './fixtures/commanders-tifa.json' with { type: 'json' };
import families from './fixtures/families.json' with { type: 'json' };
import collectionBlb from './fixtures/collection-blb.json' with { type: 'json' };
import decks from './fixtures/decks.json' with { type: 'json' };
import recipes from './fixtures/recipes.json' with { type: 'json' };
import deckDetail from './fixtures/deck-detail.json' with { type: 'json' };
import ranking from './fixtures/ranking-mono-red.json' with { type: 'json' };
import rankingOptions from './fixtures/ranking-options.json' with { type: 'json' };
import companionErrors from '../../extension/errors.json' with { type: 'json' };

// 1×1 transparent PNG stands in for every Scryfall image.
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=', 'base64');

/** The ranking read as the server pages it: name + ownership filters, then offset / limit. */
export function rankingPage<T extends { rows: { name: string; facts: { owned?: number; free?: number } }[] }>(r: T, url: URL): T {
  const own = url.searchParams.get('own') ?? 'all';
  const q = (url.searchParams.get('q') ?? '').toLowerCase();
  const offset = Number(url.searchParams.get('offset') ?? 0);
  const limit = Number(url.searchParams.get('limit') ?? 100);
  const hits = r.rows.filter((x) => (own === 'owned' ? (x.facts.owned ?? 0) > 0 : own === 'unused' ? (x.facts.free ?? 0) > 0 : true) && (!q || x.name.toLowerCase().includes(q)));
  return { ...r, rows: hits.slice(offset, offset + limit), total: hits.length, offset };
}

type PlanCard = { scryfall_id: string; name: string; set_code: string; collector_number: string; owned: Record<string, number>; pledged: Record<string, number>; price_usd: number | null; price_usd_foil: number | null };
type PlanChange = { scryfall_id: string; finish: 'nonfoil' | 'foil'; qty?: number | null; add?: number | null };

/** The server's dry run (POST /api/collection/checklist/preview), offline: rows for the cells that change. */
export function planPreview(cards: readonly PlanCard[], changes: readonly PlanChange[]) {
  const byId = new Map(cards.map((c) => [c.scryfall_id, c]));
  const rows = changes.flatMap((ch) => {
    const c = byId.get(ch.scryfall_id);
    if (!c) return [];
    const old = c.owned[ch.finish] ?? 0;
    const target = ch.add != null ? old + ch.add : (ch.qty ?? old);
    if (target === old) return [];
    return [{
      scryfall_id: c.scryfall_id, finish: ch.finish, name: c.name, set_code: c.set_code, collector_number: c.collector_number,
      kind: ch.add != null ? 'add' : 'set', old, new: target, delta: target - old, pledged: c.pledged[ch.finish] ?? 0,
      unit_usd: ch.finish === 'foil' ? c.price_usd_foil : c.price_usd,
    }];
  });
  const copies_added = rows.reduce((n, r) => n + Math.max(0, r.delta), 0);
  const copies_removed = rows.reduce((n, r) => n + Math.max(0, -r.delta), 0);
  return {
    rows, unknown: [], stale: [], below_pledged: [], copies_added, copies_removed,
    value_change: Math.round(rows.reduce((v, r) => v + r.delta * (r.unit_usd ?? 0), 0) * 100) / 100,
    unpriced: rows.filter((r) => r.unit_usd == null).length,
    mode: copies_removed ? 'replace' : 'additive', ok: true,
  };
}

export const fixtures = { compare, commanders, families, collectionBlb, decks, recipes, deckDetail, ranking, rankingOptions };

export async function mockApi(page: Page, overrides: Record<string, (url: URL) => { status?: number; json: unknown }> = {}) {
  await page.route('https://cards.scryfall.io/**', (r) => r.fulfill({ status: 200, contentType: 'image/png', body: PNG }));
  await page.route((u) => u.pathname.startsWith('/api/'), (route) => {
    const url = new URL(route.request().url());
    for (const [prefix, fn] of Object.entries(overrides)) {
      if (url.pathname.startsWith(prefix)) {
        const { status = 200, json } = fn(url);
        return route.fulfill({ status, json });
      }
    }
    if (url.pathname === '/api/edhrec/compare') return route.fulfill({ json: compare });
    if (url.pathname === '/api/explore/card') {
      const a = url.searchParams.get('a')!;
      const b = url.searchParams.get('b');
      return route.fulfill({ json: { a: profile(a), b: b ? profile(b) : null, commanders: [], coplayed: [], tags: {} } });
    }
    if (url.pathname === '/api/explore/ranking') return route.fulfill({ json: rankingPage(ranking, url) });
    if (url.pathname === '/api/explore/ranking/options') return route.fulfill({ json: rankingOptions });
    if (url.pathname === '/api/explore/search') return route.fulfill({ json: commanders.map((c) => ({ ...c, commander_eligible: true })) });
    if (url.pathname === '/api/edhrec/commanders') return route.fulfill({ json: commanders });
    if (url.pathname === '/api/collection/families') return route.fulfill({ json: families });
    if (url.pathname === '/api/collection') return route.fulfill({ json: collectionBlb });
    if (url.pathname === '/api/collection/checklist/preview') {
      const body = route.request().postDataJSON() as { changes: PlanChange[] };
      return route.fulfill({ json: planPreview(collectionBlb.cards, body.changes) });
    }
    if (url.pathname === '/api/collection/buy-list') {
      const body = route.request().postDataJSON() as { target: string; items: { scryfall_id: string }[] };
      const text = body.items.map((i) => `1 ${i.scryfall_id} [${body.target}]`).join('\n');
      return route.fulfill({ json: { text, lines: body.items.length } });
    }
    if (url.pathname === '/api/decks') return route.fulfill({ json: decks });
    if (url.pathname === '/api/recipes') return route.fulfill({ json: recipes });
    if (url.pathname.startsWith('/api/decks/')) {
      const slug = decodeURIComponent(url.pathname.slice('/api/decks/'.length));
      return slug === deckDetail.deck.slug ? route.fulfill({ json: deckDetail }) : route.fulfill({ status: 404, json: { detail: `deck with slug '${slug}' not found` } });
    }
    if (url.pathname === '/api/earmarks/cards') return route.fulfill({ json: [] });
    if (url.pathname === '/api/cards/floors') return route.fulfill({ json: { live: false, floors: [] } });
    if (url.pathname === '/api/jobs') return route.fulfill({ json: [] });
    if (url.pathname === '/api/undo') return route.fulfill({ contentType: 'application/json', body: 'null' });
    if (url.pathname === '/api/analytics/consent') return route.fulfill({ json: { errors: true, usage: true, asked: true, mode: 'local', disabled: false } });
    if (url.pathname === '/api/analytics/events') return route.fulfill({ json: { accepted: 0, rejected: [], dropped_props: 0, skipped_by_consent: 0 } });
    if (url.pathname === '/api/features') return route.fulfill({ json: { flags: { cart_check: false } } });
    if (url.pathname === '/api/scrapers/health') return route.fulfill({ json: { scrapers: [], down: 0 } });
    if (url.pathname === '/api/companion') return route.fulfill({ json: COMPANION_INFO });
    if (url.pathname === '/api/companion/bookmarklet') return route.fulfill({ json: { href: 'javascript:void(0)', version: '0.1.0' } });
    return route.fulfill({ status: 404, json: { detail: `unmocked ${url.pathname}` } });
  });
}

export const COMPANION_INFO = {
  version: '0.1.0', zip_url: '/api/companion/extension.zip', bookmarklet_url: '/api/companion/bookmarklet', store_url: null, edge_store_url: null,
  privacy_url: 'https://github.com/jttrs/magic-manager/blob/main/docs/privacy-companion.md',
  errors: Object.fromEntries(Object.entries(companionErrors.codes).map(([k, v]) => [k, { message: v.message, fix: v.fix }])),
};

/** A minimal Explore card profile: a commander-eligible card with no EDHREC lists. */
export function profile(name: string, o: Record<string, unknown> = {}) {
  return {
    name, slug: name.toLowerCase().replace(/[^a-z0-9]+/g, '-'), commander_eligible: true, num_decks: 1000, potential_decks: 5000, salt: 0.5,
    facts: { oracle_id: `o-${name}`, type_line: 'Legendary Creature — Human', cmc: 3, color_identity: ['G'], lowest_usd: 1, scryfall_id: null, image_uri: null, set_code: 'fin', collector_number: '1', scryfall_url: null, owned: 0, free: 0 },
    functions: [], tags: [], commanders: [], coplayed: [], similar: [], deck_mix: [], ...o,
  };
}

export const test = base.extend<{ mocked: void }>({
  mocked: [async ({ page }, use) => {
    await mockApi(page);
    await use();
  }, { auto: true }],
});
export { expect };

export const COMPARE_URL = '/explore?a=Tifa%20Lockhart&b=Cloud%2C%20Ex-SOLDIER&role=commander';
export const COLLECTION_URL = '/collection?families=%5B%22blb%22%5D';
/** Every printing: owned and missing (Collection shows owned only by default). */
export const COLLECTION_ALL_URL = `${COLLECTION_URL}&show=owned%2Cmissing`;

/** Opens the strip's "Copy a list for a store" picker and chooses a destination. */
export async function copyListFor(page: Page, store: 'ManaPool' | 'TCGplayer' | 'Card Kingdom' | 'Moxfield' | 'Plain list') {
  await page.getByRole('button', { name: 'Copy a list for a store' }).click();
  await page.getByRole('menuitem', { name: new RegExp(`^${store}`) }).click();
}
