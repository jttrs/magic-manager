import type { Locator, Page } from '@playwright/test';
import partners from './fixtures/ranking-top-partners.json' with { type: 'json' };
import { COLLECTION_ALL_URL, COLLECTION_URL, expect, fixtures, mockApi, test } from './support';

/** The names of the first `n` cards in the Collection grid, in their shown order. */
async function firstNames(page: Page, n: number): Promise<string[]> {
  const marks = page.getByRole('article').getByRole('button', { name: /^Mark / });
  await expect(marks.nth(n - 1)).toBeVisible();
  const labels = await marks.evaluateAll((els, k) => els.slice(0, k).map((e) => e.getAttribute('aria-label') ?? ''), n);
  return labels.map((l) => l.replace(/^Mark /, ''));
}

async function inspectFirst(page: Page) {
  const [first, second] = await firstNames(page, 2);
  await page.getByRole('article').first().getByRole('button', { name: `Inspect ${first}` }).click();
  return { first, second };
}

test('the inspector steps through the shown cards with its arrows and ←/→, stopping at the first card', async ({ page }) => {
  await page.goto(COLLECTION_URL);
  const { first, second } = await inspectFirst(page);
  const dialog = page.getByRole('dialog', { name: first });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByText(/^1 of \d+$/)).toBeVisible();

  // The first card: Previous is there but disabled, and ← does nothing (no wrap to the end).
  const prev = dialog.getByRole('button', { name: /^Previous card/ });
  await expect(prev).toHaveAttribute('aria-disabled', 'true');
  await page.keyboard.press('ArrowLeft');
  await expect(page.getByRole('dialog', { name: first })).toBeVisible();

  // → and the Next button both step forward; ← and Previous step back.
  await page.keyboard.press('ArrowRight');
  await expect(page.getByRole('dialog', { name: second })).toBeVisible();
  await expect(page.getByRole('dialog').getByText(/^2 of \d+$/)).toBeVisible();
  await page.keyboard.press('ArrowLeft');
  await expect(page.getByRole('dialog', { name: first })).toBeVisible();
  await page.getByRole('dialog').getByRole('button', { name: `Next card · ${second}` }).click();
  await expect(page.getByRole('dialog', { name: second })).toBeVisible();
  await page.getByRole('dialog').getByRole('button', { name: `Previous card · ${first}` }).click();
  await expect(page.getByRole('dialog', { name: first })).toBeVisible();

  // A modified arrow (Shift/Alt/⌘ — text selection, history) is left alone.
  await page.keyboard.press('Shift+ArrowRight');
  await page.keyboard.press('Alt+ArrowRight');
  await expect(page.getByRole('dialog', { name: first })).toBeVisible();
});

test('a focused Previous button at the first card keeps focus in the inspector, so → still steps', async ({ page }) => {
  await page.goto(COLLECTION_URL);
  const { first, second } = await inspectFirst(page);
  const prev = page.getByRole('dialog', { name: first }).getByRole('button', { name: /^Previous card/ });
  await prev.focus();
  await page.keyboard.press('Enter'); // disabled at the end: nothing happens, focus stays
  await expect(prev).toBeFocused();
  await page.keyboard.press('ArrowRight');
  await expect(page.getByRole('dialog', { name: second })).toBeVisible();
});

test('a two-faced printing turns over to its back face and opens front up on the next card', async ({ page }) => {
  await page.goto(COLLECTION_URL);
  const [first] = await firstNames(page, 1);
  const FRONT = 'https://cards.scryfall.io/normal/front/a/b/dfc-front.jpg';
  const BACK = 'https://cards.scryfall.io/normal/back/a/b/dfc-back.jpg';
  await page.route((u) => /^\/api\/cards\/[^/]+\/faces$/.test(u.pathname), (r) =>
    r.fulfill({ json: { layout: 'transform', faces: [{ name: first, image: FRONT }, { name: 'The Other Side', image: BACK }] } }));
  await page.getByRole('article').first().getByRole('button', { name: `Inspect ${first}` }).click();
  const dialog = page.getByRole('dialog');

  const turn = dialog.getByRole('button', { name: 'Turn over · The Other Side' });
  await expect(turn).toBeVisible();
  await expect(dialog.getByRole('img', { name: first })).toHaveAttribute('src', /dfc-front/);
  await turn.click();
  await expect(dialog.getByRole('img', { name: 'The Other Side' })).toHaveAttribute('src', /dfc-back/);
  await dialog.getByRole('button', { name: `Turn over · ${first}` }).click();
  await expect(dialog.getByRole('img', { name: first })).toHaveAttribute('src', /dfc-front/);

  // Turned over, then stepped on and back: the card opens front up again.
  await dialog.getByRole('button', { name: 'Turn over · The Other Side' }).click();
  await page.keyboard.press('ArrowRight');
  await page.keyboard.press('ArrowLeft');
  await expect(page.getByRole('dialog').getByRole('img', { name: first })).toHaveAttribute('src', /dfc-front/);
});

test('a single-faced printing has no Turn over', async ({ page }) => {
  await page.goto(COLLECTION_URL);
  await page.route((u) => /^\/api\/cards\/[^/]+\/faces$/.test(u.pathname), (r) =>
    r.fulfill({ json: { layout: 'normal', faces: [{ name: 'Front', image: 'https://cards.scryfall.io/normal/front/x.jpg' }] } }));
  const faces = page.waitForResponse((r) => /^\/api\/cards\/[^/]+\/faces$/.test(new URL(r.url()).pathname));
  const { first } = await inspectFirst(page);
  const dialog = page.getByRole('dialog', { name: first });
  await expect(dialog).toBeVisible();
  await faces; // the faces are in: an absent Turn over now means one face, not "not loaded yet"
  await expect(dialog.getByRole('button', { name: /^Turn over/ })).toHaveCount(0);
});

test('stepping scrolls the sheet along, so the card you stepped to is on screen when the inspector closes', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 600 });
  await page.goto(COLLECTION_ALL_URL); // every printing, missing too: more than one screen
  const sheet = page.locator('[role=region][tabindex="0"]').filter({ has: page.getByRole('article') });
  expect(await sheet.evaluate((el) => el.scrollTop)).toBe(0);
  const { first } = await inspectFirst(page);
  const dialog = page.getByRole('dialog');
  const total = Number((await dialog.getByText(/^1 of \d+$/).textContent())!.split(' of ')[1]);
  expect(total).toBeGreaterThan(20);
  // The last card starts below the fold.
  for (let i = 1; i < total; i++) await page.keyboard.press('ArrowRight');
  await expect(dialog.getByText(`${total} of ${total}`)).toBeVisible();
  const last = (await dialog.getByRole('heading').first().textContent())!;
  expect(last).not.toBe(first);
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  // The last card shown is the last tile of that name (a name can repeat across printings).
  await expect(page.getByRole('button', { name: `Inspect ${last}` }).last()).toBeInViewport();
  // …because the sheet itself scrolled to follow the steps.
  expect(await sheet.evaluate((el) => el.scrollTop)).toBeGreaterThan(0);
});

const FUNCTIONS = ['Extra land drops', 'Extra land drops', ...Array.from({ length: 19 }, (_, i) => `Creates a token of kind ${i}`)];   // a name can repeat

const PRINTINGS = Array.from({ length: 60 }, (_, i) => ({
  ...fixtures.deckDetail.cards.find((c) => c.board === 'main')!.printing, scryfall_id: `p${i}`, name: 'Reprinted Card', set_code: `s${i}`, collector_number: `${100 + i}`, owned: i === 1 ? { nonfoil: 2 } : {},
}));

/** Everything a tab can be asked to hold: a year of prices, a long similar list, 25 built decks, 19 functions. */
async function mockFull(page: Page) {
  const base = fixtures.deckDetail.cards.find((c) => c.board === 'main')!.printing;
  const points = (k: number) => Array.from({ length: 300 }, (_, i) => ({ day: new Date(Date.UTC(2026, 0, 1) + i * 864e5).toISOString().slice(0, 10), usd: +(k + Math.sin(i / 20) * 0.1).toFixed(2) }));
  const similar = Array.from({ length: 48 }, (_, i) => ({ printing: { ...base, scryfall_id: `s${i}`, oracle_id: `o-s${i}`, name: `Similar Card With A Rather Long Name ${i}` }, owned: 2, free: 1, same: false, shared: ['Gain life'] }));
  const decks = Array.from({ length: 25 }, (_, i) => ({ slug: `d${i}`, name: `Built Deck Number ${i}`, finish: 'nonfoil', count: 1 }));
  await mockApi(page, {
    '/api/cards/': (u) => {
      if (u.pathname.endsWith('/prices')) return { json: { scryfall_id: 'x', presale_dropped: true, printings: 1, series: [{ finish: 'nonfoil', points: points(1) }, { finish: 'foil', points: points(4) }] } };
      if (u.pathname.endsWith('/printings')) return { json: { scryfall_id: 'x', printings: PRINTINGS, unread: 0 } };
      if (u.pathname.endsWith('/similar')) return { json: { synced: true, functions: FUNCTIONS, more: false, cards: similar.slice(0, Number(u.searchParams.get('limit'))) } };
      if (u.pathname.endsWith('/holdings')) return { json: { scryfall_id: 'x', owned: { nonfoil: 30, foil: 2 }, pledged: { nonfoil: 25 }, free: { nonfoil: 5, foil: 2 }, decks, other_printings_owned: 3 } };
      if (u.pathname.endsWith('/floors')) return { json: { live: false, floors: [{ scryfall_id: 'x', oracle_id: 'o', name: 'X', nonfoil: { usd: 0.5, set_code: 'm21', collector_number: '3', scryfall_id: 'loc' }, foil: { usd: 1.5, set_code: 'sld', collector_number: '1234', scryfall_id: 'loc2' } }] } };
      return { status: 404, json: { detail: 'none' } };
    },
  });
}

/** How far the inspector's paper, body, tab row, open tab and its rows run past their boxes. */
const overflow = (view: Locator) => view.evaluate((el) => {
  const paper = el.parentElement!;
  const panel = el.querySelector<HTMLElement>('[role=tabpanel][data-state=active]')!;
  const box = panel.getBoundingClientRect();
  const list = el.querySelector<HTMLElement>('[role=tablist]')!;
  return {
    paper: paper.scrollHeight - paper.clientHeight,
    view: el.scrollHeight - el.clientHeight,
    sideways: Math.max(paper.scrollWidth - paper.clientWidth, list.scrollWidth - list.clientWidth),
    panels: [...el.querySelectorAll('[role=tabpanel]')].filter((p) => p.scrollHeight > p.clientHeight).length,
    cutRows: [...panel.querySelectorAll('li, tr')].filter((r) => {
      const b = r.getBoundingClientRect();
      return b.height > 0 && (b.bottom > box.bottom + 0.5 || b.right > box.right + 0.5);
    }).length,
  };
});
// Always polled: page controls appearing can shorten a list, which re-fits a frame later.
const FITS = { paper: 0, view: 0, sideways: 0, panels: 0, cutRows: 0 };

for (const [width, height] of [[1600, 900], [1440, 780], [1280, 640], [800, 700], [390, 700]]) {
  test(`at ${width}×${height} the inspector never scrolls, on any tab`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await mockFull(page);
    await page.goto(COLLECTION_URL);
    await page.getByRole('article').first().getByRole('button', { name: /^Inspect / }).click();
    const dialog = page.getByRole('dialog');
    const view = dialog.locator('.card-viewer');
    const ready = {
      'Price history': dialog.getByRole('slider', { name: 'Day' }),
      Printings: dialog.getByRole('tabpanel').getByRole('listitem').first(),
      'Similar cards': dialog.getByRole('tabpanel').getByRole('listitem').first(),
      'Your copies': dialog.getByRole('tabpanel').getByRole('listitem').first(),
      Functions: dialog.getByRole('tabpanel').getByText('Extra land drops'),
    };
    await expect(dialog.getByText('30 nonfoil · 2 ✦ foil · 7 unused')).toBeVisible();
    for (const [name, content] of Object.entries(ready)) {
      await dialog.getByRole('tab', { name }).click();
      await expect(content).toBeVisible();
      await expect.poll(() => overflow(view), name).toEqual(FITS);
      if (name === 'Price history') expect((await content.boundingBox())!.height).toBeGreaterThan(40);
    }
    // What doesn't fit is a page away: the last function is reachable.
    const next = dialog.getByRole('tabpanel').getByRole('button', { name: 'Next page' });
    while (await next.count() && await next.getAttribute('aria-disabled') !== 'true') await next.click();
    await expect(dialog.getByText('Creates a token of kind 18')).toBeVisible();
  });
}

// The tallest a phone's top gets: a way back, a two-faced card (Turn over) and a long name.
for (const [width, height] of [[390, 700], [375, 560]]) {
  test(`at ${width}×${height} no tab is cut off on a two-faced card opened from another`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await mockFull(page);
    await page.route((u) => /^\/api\/cards\/[^/]+\/faces$/.test(u.pathname), (r) =>
      r.fulfill({ json: { layout: 'transform', faces: ['front', 'back'].map((f) => ({ name: f, image: `https://cards.scryfall.io/normal/${f}/a/b/x.jpg` })) } }));
    await page.goto(COLLECTION_URL);
    await page.getByRole('article').first().getByRole('button', { name: /^Inspect / }).click();
    const dialog = page.getByRole('dialog');
    await dialog.getByRole('tab', { name: 'Similar cards' }).click();
    await dialog.getByRole('button', { name: 'Similar Card With A Rather Long Name 0' }).click();
    await expect(dialog.getByRole('button', { name: /^Back to / })).toBeVisible();
    await expect(dialog.getByRole('button', { name: /^Turn over/ })).toBeVisible();
    await expect(dialog.getByText('30 nonfoil · 2 ✦ foil · 7 unused')).toBeVisible();
    await dialog.getByRole('tab', { name: 'Price history' }).click();
    expect((await dialog.getByRole('slider', { name: 'Day' }).boundingBox())!.height).toBeGreaterThan(24);
    for (const name of ['Your copies', 'Functions', 'Printings', 'Similar cards']) {
      await dialog.getByRole('tab', { name }).click();
      await expect(dialog.getByRole('tabpanel').getByRole('listitem').first()).toBeVisible();
      // A window under the minimum height scrolls as a whole; the tab itself never hides anything.
      await expect.poll(() => overflow(dialog.locator('.card-viewer')), name).toEqual({ ...FITS, paper: height < 600 ? expect.any(Number) : 0 });
    }
  });
}

test('Printings shows every printing, opens the one clicked, and keeps one way back', async ({ page }) => {
  await mockFull(page);
  await page.goto(COLLECTION_URL);
  const { first } = await inspectFirst(page);
  const dialog = page.getByRole('dialog');
  await dialog.getByRole('tab', { name: 'Printings' }).click();
  const panel = dialog.getByRole('tabpanel', { name: 'Printings' });
  await expect(panel.getByText('60 printings, newest first')).toBeVisible();
  await expect(panel.getByRole('button', { name: /^S1 #101 .*own 2/ })).toBeVisible();

  await panel.getByRole('button', { name: /^S1 #101/ }).click();
  await expect(dialog.getByRole('heading', { level: 2 })).toHaveText('Reprinted Card');
  await expect(dialog.getByText('S1 · #101')).toBeVisible();
  await expect(panel.getByRole('button', { name: /^S1 #101/ })).toHaveAttribute('aria-current', 'true');
  // Another one from the same list: the way back still leads to the card it all started from.
  await panel.getByRole('button', { name: /^S2 #102/ }).click();
  await expect(dialog.getByText('S2 · #102')).toBeVisible();
  await expect(dialog.getByText('3 of 60')).toBeVisible();
  await dialog.getByRole('button', { name: `Back to ${first}` }).click();
  await expect(dialog.getByRole('heading', { level: 2 })).toHaveText(first);
});

test('Your copies counts each finish and pages the built decks', async ({ page }) => {
  await mockFull(page);
  await page.goto(COLLECTION_URL);
  await inspectFirst(page);
  const panel = page.getByRole('dialog').getByRole('tabpanel');
  await page.getByRole('dialog').getByRole('tab', { name: 'Your copies' }).click();
  await expect(panel.getByRole('row', { name: 'Nonfoil 30 25 5' })).toBeVisible();
  await expect(panel.getByRole('row', { name: '✦ Foil 2 0 2' })).toBeVisible();
  await expect(panel.getByText('Built Deck Number 24')).toHaveCount(0);
  await panel.getByRole('button', { name: 'Next page' }).click();
  await expect(panel.getByText('Built Deck Number 24')).toBeVisible();
});

test('similar cards stay on screen while the next page loads', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 690 });   // a page of 12: the next one starts past everything loaded
  await mockFull(page);
  let release = () => {};
  const held = new Promise<void>((r) => { release = r; });
  const base = fixtures.deckDetail.cards.find((c) => c.board === 'main')!.printing;
  const all = Array.from({ length: 48 }, (_, i) => ({ printing: { ...base, scryfall_id: `s${i}`, name: `Similar ${i}` }, owned: 0, free: 0, same: false, shared: [] }));
  let hold = false;
  await page.route((u) => u.pathname.endsWith('/similar'), async (r) => {
    if (hold) await held;
    const limit = Number(new URL(r.request().url()).searchParams.get('limit'));
    await r.fulfill({ json: { synced: true, functions: ['x'], more: limit < 48, cards: all.slice(0, limit) } });
  });
  await page.goto(COLLECTION_URL);
  await inspectFirst(page);
  const dialog = page.getByRole('dialog');
  await dialog.getByRole('tab', { name: 'Similar cards' }).click();
  const rows = dialog.getByRole('tabpanel').getByRole('listitem');
  await expect(rows.first()).toBeVisible();
  await expect(dialog.getByText('Loading…')).toHaveCount(0);
  const next = dialog.getByRole('button', { name: 'Next page' });
  await expect(next).toHaveAttribute('aria-disabled', 'false');
  await expect(rows).toHaveCount(12);
  const first = (await rows.first().textContent())!;
  hold = true;
  // On until a page has to be fetched.
  for (let i = 0; i < 4 && !(await dialog.getByText('Loading…').count()); i++) { await next.click(); await page.waitForTimeout(50); }
  await expect(dialog.getByText('Loading…')).toBeVisible();
  expect(await rows.count()).toBeGreaterThan(0);
  release();
  await expect(dialog.getByText('Loading…')).toHaveCount(0);
  await expect(rows.first()).not.toHaveText(first);
});

for (const [width, height] of [[1280, 640], [390, 700]]) {
  test(`at ${width}×${height} a partner pairing never scrolls either`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await mockFull(page);
    await page.route('**/api/explore/ranking?*', (r) => r.fulfill({ json: partners }));
    await page.goto('/explore?mode=rankings');
    await page.getByRole('button', { name: /Inspect Frodo/ }).first().click();
    const dialog = page.getByRole('dialog');
    await expect(dialog.getByText('1 owned · 1 unused')).toBeVisible();   // pairs you own
    for (const name of ['Frodo', 'Sam']) {
      await dialog.getByRole('tab', { name }).click();
      await expect(dialog.getByText('You also own 3 copies in other printings.')).toBeVisible();
      await expect(dialog.getByRole('tabpanel').getByRole('listitem').first()).toBeVisible();
      await expect.poll(() => overflow(dialog.locator('.card-viewer')), name).toEqual(FITS);
    }
  });
}

test('the chosen tab stays while stepping, and →/← still step after clicking a tab', async ({ page }) => {
  await page.goto(COLLECTION_URL);
  const { first, second } = await inspectFirst(page);
  const dialog = page.getByRole('dialog');
  await dialog.getByRole('tab', { name: 'Your copies' }).click();
  await page.keyboard.press('ArrowRight');
  await expect(page.getByRole('dialog', { name: second })).toBeVisible();
  await expect(dialog.getByRole('tab', { name: 'Your copies' })).toHaveAttribute('aria-selected', 'true');
  await page.keyboard.press('ArrowLeft');
  await expect(page.getByRole('dialog', { name: first })).toBeVisible();
  // Closed and reopened: still on it.
  await page.keyboard.press('Escape');
  await page.getByRole('article').first().getByRole('button', { name: `Inspect ${first}` }).click();
  await expect(dialog.getByRole('tab', { name: 'Your copies' })).toHaveAttribute('aria-selected', 'true');
});

test('the arrows on a focused tab switch tabs, not cards', async ({ page }) => {
  await page.goto(COLLECTION_URL);
  const { first } = await inspectFirst(page);
  const dialog = page.getByRole('dialog');
  await dialog.getByRole('tab', { name: 'Price history' }).focus();
  await page.keyboard.press('ArrowRight');
  await expect(dialog.getByRole('tab', { name: 'Printings' })).toBeFocused();
  await expect(dialog.getByRole('tab', { name: 'Printings' })).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByRole('dialog', { name: first })).toBeVisible();
});

test('opening focuses the sheet, so a stray Enter never earmarks the card', async ({ page }) => {
  let saves = 0;
  await page.route('**/api/earmarks/cards**', (r) => {
    if (r.request().method() === 'PUT') saves++;
    return r.fulfill({ json: [] });
  });
  await page.goto(COLLECTION_URL);
  const { first } = await inspectFirst(page);
  const dialog = page.getByRole('dialog', { name: first });
  await expect(dialog).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(dialog.getByRole('button', { name: 'Earmark', exact: true })).toBeVisible();
  expect(saves).toBe(0);
});
