import type { Page } from '@playwright/test';
import { COLLECTION_ALL_URL, COLLECTION_URL, expect, fixtures, mockApi, planPreview, savedDraft, test } from './support';

// The spreadsheet is the list view; `edit` picks what a typed number means (add = copies acquired).
const COUNT_URL = `${COLLECTION_URL}&count=true&view=list`;
const STALE_ID = fixtures.collectionBlb.cards.find((c) => c.name === 'Azure Beastbinder')!.scryfall_id;

const STALE_ROW = { scryfall_id: STALE_ID, finish: 'nonfoil', name: 'Azure Beastbinder', set_code: 'blb', collector_number: '41', expected: 2, current: 3 };

type Change = { scryfall_id: string; finish: 'nonfoil' | 'foil'; qty?: number; add?: number; expected?: number };
type Body = { family: string; changes: Change[] };

const saved = (n: number, added: number, removed = 0) => ({
  ingest_id: 7, added: 0, updated: n, zeroed: 0, copies_added: added, copies_removed: removed,
  rows: Array.from({ length: n }, (_, i) => ({ scryfall_id: `x${i}`, finish: 'nonfoil', old_qty: 1, new_qty: 3 })),
});

/** Records every save body and answers it (the preview keeps its default offline plan). */
async function mockSave(page: Page, bodies: Body[], respond: (n: number) => { status?: number; json: unknown }) {
  await page.route('**/api/collection/checklist', (r) => {
    const body = r.request().postDataJSON() as Body;
    bodies.push(body);
    const { status = 200, json } = respond(bodies.length);
    if (status === 200) savedDraft(page, body);
    return r.fulfill({ status, json });
  });
}

const review = (page: Page) => page.getByRole('alertdialog');

test('checklist mode: type counts, keyboard walks the column, Review then Approve sends one batch', async ({ page }) => {
  const bodies: Body[] = [];
  await mockSave(page, bodies, () => ({ json: saved(1, 2) }));
  await page.goto(`${COLLECTION_ALL_URL}&view=list`); // Enter walks past missing printings too
  await page.getByRole('button', { name: 'Edit counts' }).click();
  await expect(page).toHaveURL(/count=true/);
  await expect(page.getByText(/^Adding · type the copies you acquired/)).toBeVisible();
  await page.getByRole('group', { name: 'Edit mode' }).getByRole('button', { name: 'Modify' }).click();
  await expect(page).toHaveURL(/edit=modify/);
  await expect(page.getByText(/^Modifying · type the count you own/)).toBeVisible();

  await page.getByLabel('Azure Beastbinder BLB 41 nonfoil').click();
  await page.keyboard.type('4');
  await page.keyboard.press('Enter');
  // Enter moved down the nonfoil column to the next printing.
  await expect(page.locator('input:focus')).toHaveAttribute('aria-label', 'Eluge, the Shoreless Sea BLB 49 nonfoil');
  await page.keyboard.press('Shift+Tab');
  await expect(page.locator('input:focus')).toHaveAttribute('aria-label', 'Azure Beastbinder BLB 41 nonfoil');
  await page.keyboard.press('ArrowRight');
  await expect(page.locator('input:focus')).toHaveAttribute('aria-label', 'Azure Beastbinder BLB 41 foil');
  await page.keyboard.type('x'); // not a number → flagged, not counted
  await expect(page.locator('input:focus')).toHaveAttribute('aria-invalid', 'true');
  await page.keyboard.press('Escape');

  await expect(page.getByText(/^To add · 1 printing · 2 copies · \+\$1\.08 at market/)).toBeVisible();
  await page.getByRole('button', { name: 'Review 2 copies to add…' }).click();
  await expect(review(page).getByRole('region', { name: 'Adding' })).toContainText('Azure Beastbinder');
  expect(bodies).toHaveLength(0); // nothing is written until Approve
  await review(page).getByRole('button', { name: 'Approve' }).click();
  await expect(page.getByText('Added 2 copies')).toBeVisible();
  expect(bodies[0].changes).toEqual([expect.objectContaining({ finish: 'nonfoil', qty: 4, expected: 2 })]);
  expect(bodies[0].family).toBe('Bloomburrow');
});

test('Add mode stages copies to add; Modify mode sets a count; the review lists each and the save body says which', async ({ page }) => {
  const bodies: Body[] = [];
  await mockSave(page, bodies, () => ({ json: saved(2, 2, 2) }));
  await page.goto(COUNT_URL);
  const mode = page.getByRole('group', { name: 'Edit mode' });
  await expect(mode.getByRole('button', { name: 'Add' })).toHaveAttribute('aria-pressed', 'true');

  // Add: type the copies you acquired (owned 2 → +2).
  await page.getByLabel('Azure Beastbinder BLB 41 nonfoil').click();
  await page.keyboard.type('2');
  await mode.getByRole('button', { name: 'Modify' }).click();
  await expect(mode.getByRole('button', { name: 'Modify' })).toHaveAttribute('aria-pressed', 'true');
  // Modify: type the count you own (owned 6 → 4).
  await expect(page.getByLabel('Agate-Blade Assassin BLB 82 nonfoil')).toHaveValue('6');
  await page.getByLabel('Agate-Blade Assassin BLB 82 nonfoil').click();
  await page.keyboard.type('4');

  await page.getByRole('button', { name: 'Review 2 changes…' }).click();
  const adding = review(page).getByRole('region', { name: 'Adding' });
  const lowering = review(page).getByRole('region', { name: 'Lowering' });
  await expect(adding.getByRole('listitem')).toHaveCount(1);
  await expect(adding).toContainText('Azure Beastbinder');
  await expect(adding).toContainText('2 → 4');
  await expect(lowering.getByRole('listitem')).toHaveCount(1);
  await expect(lowering).toContainText('Agate-Blade Assassin');
  await expect(lowering).toContainText('6 → 4');
  await expect(review(page).getByText(/can’t be reverted from History/)).toBeVisible();

  await review(page).getByRole('button', { name: 'Approve' }).click();
  await expect(page.getByText('Saved 2 counts · +2 −2 copies')).toBeVisible();
  const sent = Object.fromEntries(bodies[0].changes.map((c) => [c.scryfall_id, c]));
  expect(sent[STALE_ID]).toEqual({ scryfall_id: STALE_ID, finish: 'nonfoil', add: 2 });
  const agate = fixtures.collectionBlb.cards.find((c) => c.name === 'Agate-Blade Assassin')!.scryfall_id;
  expect(sent[agate]).toEqual({ scryfall_id: agate, finish: 'nonfoil', qty: 4, expected: 6 });
});

test('the spreadsheet columns: set, number, name (opens the inspector), rarity, treatment and prices', async ({ page }) => {
  await page.goto(COUNT_URL);
  const row = page.getByLabel('Alania, Divergent Storm BLB 327 nonfoil').locator('xpath=ancestor::div[contains(@class,"ruled")][1]');
  await expect(row).toContainText('Borderless');
  await expect(row).toContainText('$2.09');
  await expect(row).toContainText('$2.94');
  await row.getByRole('button', { name: 'Alania, Divergent Storm' }).click();
  await expect(page.getByRole('dialog')).toContainText('Alania, Divergent Storm');
});

test('a card name inside the review opens the inspector on top; Escape closes only the inspector', async ({ page }) => {
  await page.goto(COUNT_URL);
  await page.getByLabel('Azure Beastbinder BLB 41 nonfoil').click();
  await page.keyboard.type('2');
  await page.getByRole('button', { name: /^Review 2 copies to add/ }).click();
  await review(page).getByRole('button', { name: 'Azure Beastbinder' }).click();
  await expect(page.getByRole('dialog')).toContainText('Azure Beastbinder');
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(review(page)).toBeVisible();
  await expect(review(page).getByRole('button', { name: 'Approve' })).toBeEnabled();
});

test('leaving the page closes the inspector (browser Back included)', async ({ page }) => {
  await page.goto(COUNT_URL);
  await page.getByRole('link', { name: 'Decks' }).click();
  await expect(page).toHaveURL(/\/decks/);
  await page.goBack();
  await expect(page).toHaveURL(/\/collection/);
  await page.getByRole('button', { name: 'Alania, Divergent Storm' }).first().click();
  await expect(page.getByRole('dialog')).toContainText('Alania, Divergent Storm');
  await page.goForward();
  await expect(page).toHaveURL(/\/decks/);
  await expect(page.getByRole('dialog')).toHaveCount(0);
});

test('checklist draft survives a reload; Discard asks first and clears it', async ({ page }) => {
  await page.goto(COUNT_URL);
  const cell = page.getByLabel('Alania, Divergent Storm BLB 327 nonfoil');
  await cell.click();
  await page.keyboard.type('5'); // Add mode: five copies to add
  await page.reload();
  await expect(page.getByLabel('Alania, Divergent Storm BLB 327 nonfoil')).toHaveValue('5');
  await page.getByRole('button', { name: 'Discard' }).click();
  await page.getByRole('button', { name: 'Discard copies' }).click();
  await expect(page.getByLabel('Alania, Divergent Storm BLB 327 nonfoil')).toHaveValue('');
  await expect(page.getByRole('button', { name: /^Review .+…$/ })).toHaveCount(0);
});

test('checklist warns before leaving Collection with unsaved counts', async ({ page }) => {
  await page.goto(COUNT_URL);
  await page.getByLabel('Alania, Divergent Storm BLB 327 nonfoil').click();
  await page.keyboard.type('4');
  await page.getByRole('navigation', { name: 'Primary' }).getByRole('link', { name: 'Decks' }).click();
  await expect(page.getByText('Leave with unsaved counts?')).toBeVisible();
  await page.getByRole('button', { name: 'Cancel' }).click();
  await expect(page).toHaveURL(/\/collection/);
});

test('checklist refuses counting below copies in built decks', async ({ page }) => {
  await page.goto(`${COUNT_URL}&edit=modify`);
  await page.getByLabel('Alania, Divergent Storm BLB 204 nonfoil').click();
  await page.keyboard.type('0');
  await expect(page.getByText(/in built decks — break it down before setting fewer/)).toBeVisible();
  await expect(page.getByRole('button', { name: /Review 1 change/ })).toBeDisabled();
});

test('checklist: a stale preview blocks Approve; Keep my counts re-previews and the save sends the new baseline', async ({ page }) => {
  const bodies: Body[] = [];
  const previews: Body[] = [];
  await page.route('**/api/collection/checklist/preview', (r) => {
    const body = r.request().postDataJSON() as Body;
    previews.push(body);
    const plan = planPreview(fixtures.collectionBlb.cards, body.changes);
    return r.fulfill({
      json: previews.length === 1
        ? { ...plan, ok: false, stale: [STALE_ROW] }
        : plan,
    });
  });
  await mockSave(page, bodies, () => ({ json: saved(1, 1) }));
  await page.goto(`${COUNT_URL}&edit=modify`);
  const cell = page.getByLabel('Azure Beastbinder BLB 41 nonfoil');
  await cell.click();
  await page.keyboard.type('4');
  await page.getByRole('button', { name: 'Review 2 copies to add…' }).click();

  const dialog = review(page);
  await expect(dialog.getByText(/1 count changed in your collection since you started editing counts/)).toBeVisible();
  await expect(dialog.getByText('Azure Beastbinder nonfoil: now 3 in your collection, your count 4.')).toBeVisible();
  await expect(dialog.getByRole('button', { name: 'Approve' })).toBeDisabled();
  await dialog.getByRole('button', { name: 'Keep my counts' }).click();
  await expect(dialog.getByRole('button', { name: 'Approve' })).toBeEnabled();
  expect(previews.length).toBeGreaterThanOrEqual(2);
  expect(previews[1].changes[0].expected).toBe(3);
  await dialog.getByRole('button', { name: 'Approve' }).click();
  await expect(page.getByText('Added 1 copy')).toBeVisible();
  expect(bodies.map((b) => b.changes[0].expected)).toEqual([3]);
});

test('checklist: Use the current counts drops the flagged cells; an emptied draft closes the review and the next edit doesn\'t reopen it', async ({ page }) => {
  await page.route('**/api/collection/checklist/preview', (r) => {
    const body = r.request().postDataJSON() as Body;
    const plan = planPreview(fixtures.collectionBlb.cards, body.changes);
    // Like the server: stale only while the change still starts from the old count — the
    // rebased re-preview (expected = current) is fine, so the dialog settles on the flagged cells.
    const staleNow = body.changes.some((ch) => ch.scryfall_id === STALE_ID && ch.expected !== STALE_ROW.current);
    return r.fulfill({ json: staleNow ? { ...plan, ok: false, stale: [STALE_ROW] } : plan });
  });
  await page.goto(`${COUNT_URL}&edit=modify`);
  await page.getByLabel('Azure Beastbinder BLB 41 nonfoil').click();
  await page.keyboard.type('4');
  await page.getByRole('button', { name: /^Review .+…$/ }).click();

  const dialog = review(page);
  await expect(dialog.getByText('Azure Beastbinder nonfoil: now 3 in your collection, your count 4.')).toBeVisible();
  await dialog.getByRole('button', { name: 'Use the current counts' }).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByRole('button', { name: /^Review .+…$/ })).toHaveCount(0);

  await page.getByLabel('Agate-Blade Assassin BLB 82 nonfoil').fill('9');
  await expect(page.getByRole('button', { name: /^Review .+…$/ })).toBeVisible();
  await expect(review(page)).toBeHidden();
});

test('checklist: a below-pledged refusal from the server shows its message, not an object', async ({ page }) => {
  const bodies: Body[] = [];
  await mockSave(page, bodies, () => ({
    status: 409,
    json: { detail: { message: 'Alania, Divergent Storm has 1 copy in built decks', below: [{ scryfall_id: 'x', finish: 'nonfoil', name: 'Alania, Divergent Storm', qty: 0, pledged: 1, decks: ['Otters'] }] } },
  }));
  await page.goto(COUNT_URL);
  await page.getByLabel('Azure Beastbinder BLB 41 nonfoil').click();
  await page.keyboard.type('1');
  await page.getByRole('button', { name: 'Review 1 copy to add…' }).click();
  await review(page).getByRole('button', { name: 'Approve' }).click();
  await expect(review(page).getByRole('alert')).toContainText('Couldn’t save: Alania, Divergent Storm has 1 copy in built decks');
});

test('checklist: counts typed while a save is in flight are kept', async ({ page }) => {
  const bodies: Body[] = [];
  let release!: () => void;
  const held = new Promise<void>((r) => (release = r));
  await page.route('**/api/collection/checklist', async (r) => {
    const body = r.request().postDataJSON() as Body;
    bodies.push(body);
    await held;
    savedDraft(page, body);
    await r.fulfill({ json: saved(1, 2) });
  });
  await page.goto(`${COUNT_URL}&edit=modify`);
  await page.getByLabel('Azure Beastbinder BLB 41 nonfoil').click();
  await page.keyboard.type('4');
  await page.getByRole('button', { name: 'Review 2 copies to add…' }).click();
  await review(page).getByRole('button', { name: 'Approve' }).click();
  await expect.poll(() => bodies.length).toBe(1);
  await page.getByLabel('Agate-Blade Assassin BLB 82 nonfoil').fill('9'); // typed while the save waits
  release();
  await expect(page.getByText(/^To add · 1 printing · 3 copies/)).toBeVisible();
  await expect(page.getByLabel('Agate-Blade Assassin BLB 82 nonfoil')).toHaveValue('9');
});

test('checklist: typing in the Card name filter never pulls focus into a count cell', async ({ page }) => {
  await page.goto(COUNT_URL);
  await page.getByLabel('Azure Beastbinder BLB 41 nonfoil').click();
  await page.keyboard.press('Enter');
  const filter = page.getByLabel('Card name');
  await filter.click();
  await page.keyboard.type('a');
  await page.keyboard.type('g');
  await expect(filter).toBeFocused();
  await expect(filter).toHaveValue('ag');
});

const DRAFT_API = '**/api/collection/checklist/draft';
const ALANIA = 'Alania, Divergent Storm BLB 327 nonfoil';
const ALANIA_ID = 'f9dc7b8e-d381-49a0-a7f8-c8cd9acadc54';
const ALANIA_KEY = `${ALANIA_ID}|nonfoil`;

test('checklist draft is kept on the server: an edit is PATCHed and comes back with the browser cache gone', async ({ page }) => {
  await page.goto(COUNT_URL);
  const sent = page.waitForRequest((r) => r.method() === 'PATCH' && r.url().endsWith('/api/collection/checklist/draft'));
  const settled = page.waitForResponse((r) => r.request().method() === 'PATCH' && r.url().endsWith('/api/collection/checklist/draft'));
  await page.getByLabel(ALANIA).click();
  await page.keyboard.type('5');
  const body = (await sent).postDataJSON() as { set: Record<string, { qty: number }>; drop: string[] };
  expect(Object.keys(body.set)).toEqual([ALANIA_KEY]);
  expect(body.set[ALANIA_KEY].qty).toBe(6); // owned 1 + 5 to add
  await expect(page.getByLabel(ALANIA)).toHaveValue('5');
  // Let the PATCH settle, then forget everything this browser cached.
  await settled;
  await page.evaluate(() => localStorage.clear());
  await page.reload();
  await expect(page.getByLabel(ALANIA)).toHaveValue('5');
});

test('checklist: a draft already on the server shows as edited on load', async ({ page }) => {
  await mockApi(page, {}, {
    draft: { [ALANIA_KEY]: { id: ALANIA_ID, finish: 'nonfoil', qty: 7, was: 1, min: 0, unit: null, name: 'Alania, Divergent Storm', family: 'Bloomburrow', adds: true } },
  });
  await page.goto(COUNT_URL);
  await expect(page.getByLabel(ALANIA)).toHaveValue('6');
  await expect(page.getByRole('button', { name: /^Review .+…$/ })).toBeVisible();
});

test('checklist: a failed sync says the draft is only in this browser, and clears once it syncs', async ({ page }) => {
  await page.goto(COUNT_URL);
  let fail = true;
  await page.route(DRAFT_API, (r) => {
    if (fail && r.request().method() === 'PATCH') return r.fulfill({ status: 500, json: { detail: 'boom' } });
    return r.fallback();
  });
  await page.getByLabel(ALANIA).click();
  await page.keyboard.type('3');
  const note = page.getByText(/isn’t saved to your account yet/);
  await expect(note).toBeVisible();
  fail = false;
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  await expect(note).toHaveCount(0);
});

test('checklist: Discard drops the server draft too, even when the first try fails', async ({ page }) => {
  await mockApi(page, {}, {
    draft: { [ALANIA_KEY]: { id: ALANIA_ID, finish: 'nonfoil', qty: 7, was: 1, min: 0, unit: null, name: 'Alania, Divergent Storm', family: 'Bloomburrow', adds: true } },
  });
  await page.goto(COUNT_URL);
  await expect(page.getByLabel(ALANIA)).toHaveValue('6');
  let fail = true;
  await page.route(DRAFT_API, (r) => {
    if (fail && r.request().method() === 'PATCH') return r.fulfill({ status: 500, json: { detail: 'boom' } });
    return r.fallback();
  });
  const failed = page.waitForResponse((r) => r.request().method() === 'PATCH' && r.status() === 500);
  await page.getByRole('button', { name: 'Discard' }).click();
  await page.getByRole('button', { name: 'Discard copies' }).click();
  await failed;
  fail = false;
  const dropped = page.waitForResponse((r) => r.request().method() === 'PATCH' && r.ok());
  await page.evaluate(() => window.dispatchEvent(new Event('online')));
  const body = (await dropped).request().postDataJSON() as { drop: string[] };
  expect(body.drop).toEqual([ALANIA_KEY]);
  await page.evaluate(() => localStorage.clear());
  await page.reload();
  await expect(page.getByLabel(ALANIA)).toHaveValue('');
});

test('checklist: a sync the server refuses says why', async ({ page }) => {
  await page.goto(COUNT_URL);
  await page.route(DRAFT_API, (r) =>
    r.request().method() === 'PATCH' ? r.fulfill({ status: 422, json: { detail: 'the draft holds at most 10,000 cells; save or discard some counts' } }) : r.fallback(),
  );
  await page.getByLabel(ALANIA).click();
  await page.keyboard.type('3');
  await expect(page.getByText('Your draft couldn’t be saved to your account: the draft holds at most 10,000 cells; save or discard some counts. It’s kept in this browser.')).toBeVisible();
});

test('checklist: Save re-reads the draft, so a count another device already saved is not saved twice', async ({ page }) => {
  await mockApi(page, {}, {
    draft: { [ALANIA_KEY]: { id: ALANIA_ID, finish: 'nonfoil', qty: 7, was: 1, min: 0, unit: null, name: 'Alania, Divergent Storm', family: 'Bloomburrow', adds: true } },
  });
  const bodies: Body[] = [];
  await mockSave(page, bodies, () => ({ json: saved(1, 6) }));
  await page.goto(COUNT_URL);
  await expect(page.getByLabel(ALANIA)).toHaveValue('6');
  // Another device saves it: the server drops the cell.
  await page.route(DRAFT_API, (r) =>
    r.request().method() === 'GET' ? r.fulfill({ json: { rev: 5, updated_at: null, cells: {}, conflict: false } }) : r.fallback(),
  );
  await page.getByRole('button', { name: /^Review 6 copies to add/ }).click();
  await review(page).getByRole('button', { name: 'Approve' }).click();
  await expect(page.getByText(/your draft changed on another device or tab/)).toBeVisible();
  expect(bodies).toHaveLength(0);
  await expect(page.getByLabel(ALANIA)).toHaveValue('');
});

test('checklist: two tabs share their unsent edits, so neither overwrites the other\'s', async ({ page }) => {
  const AGATE = 'Agate-Blade Assassin BLB 82 nonfoil';
  const AZURE = 'Azure Beastbinder BLB 41 nonfoil';
  const offline = async (p: Page) => p.route(DRAFT_API, (r) => (r.request().method() === 'PATCH' ? r.abort() : r.fallback()));
  const other = await page.context().newPage();
  await mockApi(other);
  // This tab can't write its cache (storage full), so a tab opened after the edit only
  // learns it from the hello answer.
  await page.addInitScript(() => {
    Storage.prototype.setItem = () => {
      throw new DOMException('full', 'QuotaExceededError');
    };
  });
  await offline(page);
  await page.goto(COUNT_URL);
  await page.getByLabel(ALANIA).fill('3'); // before the other tab opens: it says hello and is told
  await offline(other);
  await other.goto(COUNT_URL);
  await expect(other.getByLabel(ALANIA)).toHaveValue('3');
  await other.getByLabel(AGATE).fill('2');
  await expect(page.getByLabel(AGATE)).toHaveValue('2');
  await page.getByLabel(AZURE).fill('1'); // the other tab caches it: it must still hold this tab's edits
  await expect(other.getByLabel(AZURE)).toHaveValue('1');
  await other.close();
  await page.close();

  const fresh = await page.context().newPage();
  await mockApi(fresh);
  await offline(fresh);
  await fresh.goto(COUNT_URL);
  await expect(fresh.getByLabel(ALANIA)).toHaveValue('3');
  await expect(fresh.getByLabel(AGATE)).toHaveValue('2');
  await expect(fresh.getByLabel(AZURE)).toHaveValue('1');
});

test('checklist: leaving the page sends the edits the debounce still holds', async ({ page }) => {
  await page.clock.install();
  await page.goto(COUNT_URL);
  await page.getByLabel(ALANIA).click();
  await page.clock.pauseAt(Date.now() + 60_000); // the debounce never fires on its own
  const patches: unknown[] = [];
  await page.route(DRAFT_API, (r) => {
    if (r.request().method() === 'PATCH') patches.push(r.request().postDataJSON());
    return r.fallback();
  });
  await page.keyboard.type('3');
  await expect(page.getByLabel(ALANIA)).toHaveValue('3');
  expect(patches).toHaveLength(0);
  await page.evaluate(() => window.dispatchEvent(new Event('pagehide')));
  await expect.poll(() => patches.length).toBe(1);
  expect(patches[0]).toMatchObject({ set: { [ALANIA_KEY]: { qty: expect.any(Number) } } });
});

test('checklist: a draft sync that hangs gives up after 15 s and is sent again', async ({ page }) => {
  await page.clock.install();
  await page.goto(COUNT_URL);
  await page.getByLabel(ALANIA).click();
  await page.clock.pauseAt(Date.now() + 60_000);
  let patches = 0;
  let retried: { set: Record<string, unknown> } | undefined;
  await page.route(DRAFT_API, (r) => {
    if (r.request().method() !== 'PATCH') return r.fallback();
    patches += 1;
    if (patches === 1) return new Promise<void>(() => {}); // the first one never answers
    retried = r.request().postDataJSON() as { set: Record<string, unknown> };
    return r.fallback();
  });
  await page.keyboard.type('3');
  await page.clock.runFor(800);
  await expect.poll(() => patches).toBe(1);
  await page.clock.runFor(14_000);
  expect(patches).toBe(1); // still waiting on the hung request
  await page.getByLabel('Azure Beastbinder BLB 41 nonfoil').fill('1'); // made while it hangs: goes in the retry
  await page.clock.runFor(1_000 + 10_000); // gave up at 15 s; tried again 10 s later
  await expect.poll(() => patches).toBe(2);
  expect(Object.keys(retried?.set ?? {})).toHaveLength(2); // both edits, the hung one's and the new one
  await expect(page.getByText(/isn’t saved to your account yet/)).toHaveCount(0); // the retry landed
});

test('checklist: edits are timed on the server\'s clock, not a wrong one here', async ({ page }) => {
  const DAY = 86_400_000;
  await page.clock.install({ time: Date.now() - DAY }); // this device's clock is a day behind
  const at: number[] = [];
  await page.route(DRAFT_API, (r) => {
    if (r.request().method() === 'PATCH') at.push(...Object.values((r.request().postDataJSON() as { at: Record<string, number> }).at));
    return r.fallback();
  });
  await page.goto(COUNT_URL);
  await page.getByLabel(ALANIA).fill('3');
  await page.clock.runFor(1_000);
  await expect.poll(() => at.length).toBe(1);
  expect(Math.abs(at[0] - Date.now())).toBeLessThan(60_000); // the server's time, not a day ago
});

test('checklist: with two tabs open, one sends each edit and the other drops it', async ({ page }) => {
  const other = await page.context().newPage();
  await mockApi(other);
  let patches = 0;
  for (const p of [page, other]) {
    await p.clock.install();
    await p.route(DRAFT_API, (r) => {
      if (r.request().method() === 'PATCH') patches += 1;
      return r.fallback();
    });
    await p.goto(COUNT_URL);
    await expect(p.getByLabel(ALANIA)).toBeVisible();
  }
  await page.getByLabel(ALANIA).fill('3');
  await expect(other.getByLabel(ALANIA)).toHaveValue('3');
  for (const p of [page, other]) await p.clock.runFor(1_000);
  await expect.poll(() => patches).toBe(1);
  // Past the 10 s retry a tab that found the lock taken would make: the ack left it nothing to send.
  for (const p of [page, other]) await p.clock.runFor(12_000);
  await page.waitForTimeout(300);
  expect(patches).toBe(1);
});
