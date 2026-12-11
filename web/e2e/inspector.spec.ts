import type { Page } from '@playwright/test';
import { COLLECTION_ALL_URL, COLLECTION_URL, expect, test } from './support';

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
