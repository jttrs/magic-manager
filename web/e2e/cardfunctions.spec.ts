import { COLLECTION_ALL_URL, expect, fixtures, test } from './support';

const cards = fixtures.collectionBlb.cards;
const fn = (id: string, label: string, owned: number, depth = 0) => ({ id, label, about: `${label} text`, depth, cards: 90, owned });
const CATALOG = { synced: true, families: [
  { id: 'removal', label: 'Removal', functions: [fn('removal.wipe', 'Board wipe', 12)] },
  { id: 'sacrifice', label: 'Sacrifice', functions: [fn('sacrifice.outlet', 'Sacrifice outlet', 7), fn('sacrifice.outlet.free', 'Free sacrifice outlet', 3, 1)] },
] };
const detail = { ...fixtures.deckDetail, version_id: 7, editable: true };
const base = detail.cards.find((c) => c.board === 'main')!.printing;
const pr = (id: string, name: string) => ({ ...base, scryfall_id: id, oracle_id: `o-${id}`, name });

test.beforeEach(async ({ page }) => {
  await page.route((u) => u.pathname === '/api/card-functions', (r) => r.fulfill({ json: CATALOG }));
});

test('Collection: pick card functions, match any or all, and reset', async ({ page }) => {
  const any = cards.slice(0, 4).map((c) => c.oracle_id!);
  await page.route((u) => u.pathname === '/api/card-functions/cards', (r) => {
    const q = new URL(r.request().url()).searchParams;
    return r.fulfill({ json: { functions: q.get('ids')!.split(','), oracle_ids: q.get('match') === 'all' ? any.slice(0, 1) : any } });
  });
  const showing = (ids: string[]) => cards.filter((c) => ids.includes(c.oracle_id!)).length;
  await page.goto(COLLECTION_ALL_URL);
  const picker = page.getByRole('button', { name: /^Card functions/ });
  await expect(picker).toContainText('Any function');
  await picker.click();
  await page.getByText('Removal', { exact: true }).click();                 // a family opens on request
  await page.getByRole('checkbox', { name: /Board wipe/ }).check();
  await expect(page).toHaveURL(/cf=removal\.wipe/);
  await page.getByRole('searchbox', { name: 'Search card functions' }).fill('free outlet');
  await page.getByRole('checkbox', { name: /Free sacrifice outlet/ }).check();
  await expect(page.getByRole('article')).toHaveCount(showing(any));
  await page.getByRole('radio', { name: 'Does all' }).click();
  await expect(page).toHaveURL(/cfm=all/);
  await page.keyboard.press('Escape');
  await expect(picker).toContainText('Board wipe +1');
  await expect(page.getByRole('article')).toHaveCount(showing(any.slice(0, 1)));
  await page.getByRole('button', { name: 'Reset filters' }).click();
  await expect(page).not.toHaveURL(/cfm?=/);
});

test('Collection: a function that no longer exists is named and left out', async ({ page }) => {
  await page.route((u) => u.pathname === '/api/card-functions/cards', (r) => r.fulfill({ json: { functions: [], oracle_ids: [] } }));
  await page.goto(`${COLLECTION_ALL_URL}&cf=old.name`);
  await expect(page.getByRole('status').filter({ hasText: 'No card function “old.name”' })).toBeVisible();
  await expect(page.getByRole('article')).toHaveCount(cards.length);
});

test('Collection: before the first sync the picker says what to run', async ({ page }) => {
  await page.route((u) => u.pathname === '/api/card-functions', (r) => r.fulfill({ json: { synced: false, families: [] } }));
  await page.goto(COLLECTION_ALL_URL);
  await page.getByRole('button', { name: /^Card functions/ }).click();
  await expect(page.getByText('run “Sync card functions” in Jobs')).toBeVisible();
});

test('Deck editor: Search by function lists cards that fit the deck, narrows, pages and adds', async ({ page }) => {
  const bodies: Record<string, unknown>[] = [];
  await page.route('**/api/decks/*', (r) => r.fulfill({ json: detail }));
  await page.route('**/api/decks/*/by-function', (r) => {
    bodies.push(r.request().postDataJSON() as Record<string, unknown>);
    return r.fulfill({ json: { functions: ['removal.wipe'], rule: 'Legal in Commander · within black', total: 150, cards: [
      { printing: pr('damn', 'Damnation'), owned: 1, free: 1, inclusion_pct: 42.4 },
      { printing: pr('toxic', 'Toxic Deluge'), owned: 0, free: 0, inclusion_pct: null },
    ] } });
  });
  await page.goto(`/decks/${detail.deck.slug}/edit`);
  await page.getByRole('tab', { name: 'Search' }).click();
  const panel = page.getByRole('tabpanel', { name: 'Search' });
  await panel.getByRole('button', { name: /^Card functions/ }).click();
  await page.getByRole('searchbox', { name: 'Search card functions' }).fill('wipe');
  await page.getByRole('checkbox', { name: /Board wipe/ }).check();
  await page.keyboard.press('Escape');
  await expect(panel).toContainText('150 cards · Legal in Commander · within black');
  await expect(panel).toContainText('in 42% of decks · 1 unused');
  await panel.getByRole('searchbox').fill('damn');
  await expect.poll(() => bodies.at(-1)?.q).toBe('damn');
  await panel.getByText('Only unused cards').click();
  await expect.poll(() => bodies.at(-1)?.unused_only).toBe(true);
  await panel.getByRole('button', { name: 'Show more' }).click();
  await expect.poll(() => bodies.at(-1)?.limit).toBe(200);
  await panel.getByRole('searchbox').fill('damna');                        // a new search starts over
  await expect.poll(() => [bodies.at(-1)?.q, bodies.at(-1)?.limit]).toEqual(['damna', 100]);
  await panel.getByRole('button', { name: 'Add Damnation' }).click();
  await expect(panel.getByRole('listitem').filter({ hasText: 'Damnation' })).toContainText('in deck');
});

test('Collection: a function link before the first sync says why nothing shows', async ({ page }) => {
  await page.route((u) => u.pathname === '/api/card-functions', (r) => r.fulfill({ json: { synced: false, families: [] } }));
  await page.route((u) => u.pathname === '/api/card-functions/cards', (r) => r.fulfill({ json: { functions: ['removal.wipe'], oracle_ids: [] } }));
  await page.goto(`${COLLECTION_ALL_URL}&cf=removal.wipe`);
  await expect(page.getByRole('status').filter({ hasText: 'No card functions stored yet' })).toBeVisible();
});

test('Deck editor: a very long function list stops at the most the server lists', async ({ page }) => {
  let limit = 0;
  await page.route('**/api/decks/*', (r) => r.fulfill({ json: detail }));
  await page.route('**/api/decks/*/by-function', (r) => {
    limit = (r.request().postDataJSON() as { limit: number }).limit;
    return r.fulfill({ json: { functions: ['removal.wipe'], rule: 'Any format', total: 5000, cards: [{ printing: pr('damn', 'Damnation'), owned: 0, free: 0, inclusion_pct: null }] } });
  });
  await page.goto(`/decks/${detail.deck.slug}/edit`);
  await page.getByRole('tab', { name: 'Search' }).click();
  const panel = page.getByRole('tabpanel', { name: 'Search' });
  await panel.getByRole('button', { name: /^Card functions/ }).click();
  await page.getByRole('searchbox', { name: 'Search card functions' }).fill('wipe');
  await page.getByRole('checkbox', { name: /Board wipe/ }).check();
  await page.keyboard.press('Escape');
  for (let n = 200; n <= 1000; n += 100) {
    await panel.getByRole('button', { name: 'Show more' }).click();
    await expect.poll(() => limit).toBe(n);
  }
  await expect(panel.getByText('Showing the first 1,000')).toBeVisible();
  await expect(panel.getByRole('button', { name: 'Show more' })).toHaveCount(0);
});

test('Deck editor: Suggestions narrow to the chosen functions', async ({ page }) => {
  const pick = (id: string, name: string) => ({ printing: pr(id, name), inclusion_pct: 50, synergy: 0, tags: [], owned: 0, free: 0 });
  await page.route('**/api/decks/*', (r) => r.fulfill({ json: detail }));
  await page.route('**/api/decks-suggestions*', (r) => r.fulfill({ json: { commander: 'Boss', cards: [pick('damn', 'Damnation'), pick('ring', 'Sol Ring')] } }));
  await page.route((u) => u.pathname === '/api/card-functions/cards', (r) => r.fulfill({ json: { functions: ['removal.wipe'], oracle_ids: ['o-damn'] } }));
  await page.goto(`/decks/${detail.deck.slug}/edit`);
  await page.getByRole('tab', { name: 'Suggestions' }).click();
  const panel = page.getByRole('tabpanel', { name: 'Suggestions' });
  await expect(panel.getByRole('listitem')).toHaveCount(2);
  await panel.getByRole('button', { name: /^Card functions/ }).click();
  await page.getByText('Removal', { exact: true }).click();
  await page.getByRole('checkbox', { name: /Board wipe/ }).check();
  await page.keyboard.press('Escape');
  await expect(panel.getByRole('listitem')).toHaveCount(1);
  await expect(panel).toContainText('Damnation');
});
