import { expect, fixtures, test } from './support';

const detail = fixtures.deckDetail;
const editable = { ...detail, version_id: 7, editable: true };
const card = detail.cards.find((c) => c.board === 'main')!;
const cur = card.printing;
const pick = { ...cur, scryfall_id: 'cat-free', set_code: 'sld', collector_number: '42', owned: { nonfoil: 2 }, free: 2 };
const alt = { ...cur, scryfall_id: 'cat-cheap', set_code: 'plst', collector_number: '7', owned: {}, free: 0, price_usd: 0.25 };
const TAGS = { synced: true, tags: [{ id: 'tag-cat', label: 'cat', slug: 'cat', illustrations: 156 }, { id: 'tag-house', label: 'housecat', slug: 'housecat', illustrations: 128 }] };
const swaps = (sids: string[]) => ({
  tag: { id: 'tag-cat', label: 'cat' },
  rows: sids.map((sid) => (sid === cur.scryfall_id
    ? { scryfall_id: sid, status: 'swap', pick: 'cat-free', candidates: ['cat-free', 'cat-cheap'] }
    : sid === 'cat-free' || sid === 'cat-cheap'
      ? { scryfall_id: sid, status: 'on_theme', pick: sid, candidates: ['cat-free', 'cat-cheap'] }
      : { scryfall_id: sid, status: 'none', pick: null, candidates: [] })),
  printings: { [cur.scryfall_id]: cur, 'cat-free': pick, 'cat-cheap': alt },
  matched: { 'cat-free': ['cat'], 'cat-cheap': ['housecat'] },
  free_by_finish: { 'cat-free': { nonfoil: 2, foil: 0 } },
});

test('editor: the Art tab swaps a card onto an on-theme printing you have unused, and undoes it', async ({ page }) => {
  const asked: string[][] = [];
  let looked = 0;
  await page.route((u) => u.pathname === `/api/decks/${detail.deck.slug}`, (r) => r.fulfill({ json: editable }));
  await page.route('**/api/decks/*/check', (r) => r.fulfill({ json: { format: 'commander', legality: { format: 'commander', legal: true, checked_count: 1, violations: [] }, bracket: null } }));
  await page.route('**/api/art/tags**', (r) => r.fulfill({ json: TAGS }));
  await page.route('**/api/art/swaps', (r) => {
    const sids = (r.request().postDataJSON() as { cards: { scryfall_id: string }[] }).cards.map((c) => c.scryfall_id);
    asked.push(sids);
    return r.fulfill({ json: swaps(sids) });
  });
  await page.route('**/api/jobs/art.lookup', (r) => {
    looked += 1;
    return r.fulfill({ status: 202, json: { id: 'al1', name: 'art.lookup', title: 'Look for more on-theme art', inputs: {}, status: 'queued', created_at: '2026-01-01T00:00:00+00:00', started_at: null, finished_at: null, progress: null, summary: null, artifacts: [], error: null } });
  });
  await page.route('**/api/jobs/al1/events', (r) => r.fulfill({
    status: 200, contentType: 'text/event-stream',
    body: [
      ['status', { status: 'running' }],
      ['result', { summary: 'Scryfall: nothing new for 3 cards', artifacts: [{ kind: 'json', label: 'lookup', data: { searched: 3, added: 0 }, path: null }] }],
      ['status', { status: 'succeeded' }],
    ].map(([e, d], i) => `event: ${e}\ndata: ${JSON.stringify(d)}\nid: ${i + 1}\n\n`).join(''),
  }));
  await page.goto(`/decks/${encodeURIComponent(detail.deck.slug)}/edit`);
  await page.getByRole('tab', { name: 'Art' }).click();

  await page.getByLabel('Art theme').fill('ca');
  await page.getByRole('button', { name: /^cat/ }).click();
  await expect(page.getByRole('heading', { name: /Can swap/ })).toContainText('1');
  await expect(page.getByText('SLD #42 · 2 unused')).toBeVisible();

  await page.getByRole('button', { name: '1 other printing' }).click();
  await expect(page.getByRole('button', { name: 'Use PLST #7, $0.25' })).toBeVisible();

  await page.getByRole('button', { name: /Swap all unused · 1/ }).click();
  await expect(page.getByText('1 swapped')).toBeVisible();
  await expect.poll(() => asked.some((s) => s.includes('cat-free'))).toBe(true);   // re-asked with the new printing
  await expect(page.getByText(/was /)).toBeVisible();
  await expect(page.getByRole('button', { name: 'Save deck' })).toBeEnabled();

  await page.getByRole('button', { name: `Undo swap of ${cur.name}` }).click();
  await expect(page.getByText('1 swapped')).toHaveCount(0);

  await page.getByRole('button', { name: 'Look for more printings' }).click();
  await expect(page.getByText('Scryfall has nothing new for these cards.')).toBeVisible();
  expect(looked).toBe(1);
});

test('editor: the Art tab offers to load art themes when the tag cache is empty', async ({ page }) => {
  await page.route((u) => u.pathname === `/api/decks/${detail.deck.slug}`, (r) => r.fulfill({ json: editable }));
  await page.route('**/api/decks/*/check', (r) => r.fulfill({ json: { format: 'commander', legality: { format: 'commander', legal: true, checked_count: 1, violations: [] }, bracket: null } }));
  await page.route('**/api/art/tags**', (r) => r.fulfill({ json: { synced: false, tags: [] } }));
  await page.goto(`/decks/${encodeURIComponent(detail.deck.slug)}/edit`);
  await page.getByRole('tab', { name: 'Art' }).click();
  await expect(page.getByText('Art themes aren’t loaded yet')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Load art themes' })).toBeEnabled();
});

test('editor: art themes that loaded show even when another part of the sync failed', async ({ page }) => {
  let ran = false;
  let deckReads = 0;
  await page.route((u) => u.pathname === `/api/decks/${detail.deck.slug}`, (r) => { deckReads += 1; return r.fulfill({ json: editable }); });
  await page.route('**/api/decks/*/check', (r) => r.fulfill({ json: { format: 'commander', legality: { format: 'commander', legal: true, checked_count: 1, violations: [] }, bracket: null } }));
  await page.route('**/api/art/tags**', (r) => r.fulfill({ json: ran ? TAGS : { synced: false, tags: [] } }));
  await page.route('**/api/jobs/cards.sync_tags', (r) => r.fulfill({ status: 202, json: { id: 'sync1', name: 'cards.sync_tags', title: 'Sync card tags', inputs: {}, status: 'queued', created_at: '2026-01-01T00:00:00+00:00', started_at: null, finished_at: null, progress: null, summary: null, artifacts: [], error: null } }));
  await page.route('**/api/jobs/sync1/events', (r) => {
    ran = true;
    const sse = [['status', { status: 'running' }], ['error', { message: 'Card functions couldn’t be synced' }], ['status', { status: 'failed' }]]
      .map(([e, d], i) => `event: ${e}\ndata: ${JSON.stringify(d)}\nid: ${i + 1}\n\n`).join('');
    return r.fulfill({ status: 200, contentType: 'text/event-stream', body: sse });
  });
  await page.goto(`/decks/${encodeURIComponent(detail.deck.slug)}/edit`);
  await page.getByRole('tab', { name: 'Art' }).click();
  const before = deckReads;
  await page.getByRole('button', { name: 'Load art themes' }).click();
  await expect(page.getByText('Art themes aren’t loaded yet')).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'moon', exact: true })).toBeVisible();
  expect(deckReads).toBe(before);      // a re-read would remount the editor and drop an unsaved draft
});

test('editor: a quick-pick art theme whose label differs from its slug still answers', async ({ page }) => {
  await page.route((u) => u.pathname === `/api/decks/${detail.deck.slug}`, (r) => r.fulfill({ json: editable }));
  await page.route('**/api/decks/*/check', (r) => r.fulfill({ json: { format: 'commander', legality: { format: 'commander', legal: true, checked_count: 1, violations: [] }, bracket: null } }));
  await page.route('**/api/art/tags**', (r) => r.fulfill({ json: TAGS }));
  await page.route('**/api/art/swaps', (r) => {
    const sids = (r.request().postDataJSON() as { cards: { scryfall_id: string }[] }).cards.map((c) => c.scryfall_id);
    return r.fulfill({ json: { ...swaps(sids), tag: { id: 'tag-moon', label: 'moon (celestial body)' } } });
  });
  await page.goto(`/decks/${encodeURIComponent(detail.deck.slug)}/edit`);
  await page.getByRole('tab', { name: 'Art' }).click();
  await page.getByRole('button', { name: 'moon', exact: true }).click();
  await expect(page.getByRole('heading', { name: /Can swap/ })).toContainText('1');
  await expect(page.getByLabel('Art theme')).toHaveValue('moon (celestial body)');
});
