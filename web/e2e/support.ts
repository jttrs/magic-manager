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
import { clearDraft, dropSavedFromDraft, getDraft, newDraft, patchDraft, type DraftMock } from './draftMock';
import { planPreview } from './planPreview';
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

export { planPreview };

export const fixtures = { compare, commanders, families, collectionBlb, decks, recipes, deckDetail, ranking, rankingOptions };

/** The server's per-user Edit counts draft (GET/PATCH/DELETE /api/collection/checklist/draft), kept per page so it survives reloads. */
const DRAFT_PATH = '/api/collection/checklist/draft';
const drafts = new WeakMap<Page, DraftMock>();

/** Call from a mocked save (POST /api/collection/checklist) that succeeds, before answering:
 *  like the server, the saved cells leave the draft. */
export function savedDraft(page: Page, body: { changes: Parameters<typeof dropSavedFromDraft>[1] }): void {
  const d = drafts.get(page);
  if (d) dropSavedFromDraft(d, body.changes);
}

export async function mockApi(
  page: Page,
  overrides: Record<string, (url: URL) => { status?: number; json: unknown }> = {},
  opts: { draft?: Record<string, unknown> } = {},
) {
  const draft = newDraft(opts.draft);
  drafts.set(page, draft);
  await page.route('https://cards.scryfall.io/**', (r) => r.fulfill({ status: 200, contentType: 'image/png', body: PNG }));
  await page.route('https://svgs.scryfall.io/**', (r) => r.fulfill({ status: 200, contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"/>' }));
  await page.route((u) => u.pathname.startsWith('/api/'), (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === DRAFT_PATH && !(DRAFT_PATH in overrides)) {
      const method = route.request().method();
      const { status = 200, json } =
        method === 'PATCH' ? patchDraft(draft, route.request().postDataJSON() as Parameters<typeof patchDraft>[1])
        : method === 'DELETE' ? clearDraft(draft)
        : getDraft(draft);
      return route.fulfill({ status, json });
    }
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
    if (/^\/api\/cards\/[^/]+\/similar$/.test(url.pathname)) return route.fulfill({ json: { synced: true, functions: [], more: false, cards: [] } });
    if (/^\/api\/cards\/[^/]+\/prices$/.test(url.pathname)) return route.fulfill({ json: { scryfall_id: 'x', series: [], presale_dropped: false, printings: 0 } });
    if (/^\/api\/cards\/[^/]+\/printings$/.test(url.pathname)) return route.fulfill({ json: { scryfall_id: 'x', printings: [], unread: 0 } });
    if (url.pathname === '/api/card-functions') return route.fulfill({ json: { synced: false, families: [] } });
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
