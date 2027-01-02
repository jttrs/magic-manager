import type { Locator, Page } from '@playwright/test';
import { COLLECTION_URL, COMPARE_URL, expect, fixtures, mockApi, test } from './support';

test.use({ viewport: { width: 390, height: 844 } });

test('phones: no horizontal overflow; one column at a time via tabs', async ({ page }) => {
  await page.goto(COMPARE_URL);
  await expect(page.getByRole('tab')).toHaveCount(3);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
  await page.getByRole('tab', { name: /Both/ }).click();
  await expect(page.getByRole('tab', { name: /Both/ })).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByText('Tifa Lockhart (top)')).toBeVisible();
});

test('phones: controls collapse into a disclosure once inputs are set', async ({ page }) => {
  await page.goto(COLLECTION_URL);
  const toggle = page.getByRole('button', { name: 'Collection controls' });
  await expect(toggle).toHaveAttribute('aria-expanded', 'false');
  await expect(toggle).toContainText('Bloomburrow · Owned only');
  await toggle.click();
  await expect(page.getByRole('button', { name: 'Copy a list for a store' })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
});

test('phones: the card inspector names each View on link inside its cell', async ({ page }) => {
  await page.goto(COLLECTION_URL);
  await page.getByRole('button', { name: /^Inspect / }).first().click();
  const links = page.getByRole('dialog').getByRole('navigation', { name: 'View on' }).getByRole('link');
  await expect(links).toHaveText([/^Explorer/, /^Scryfall/, /^EDHREC/, /^TCGplayer/]);
  expect(await links.evaluateAll((els) => els.filter((e) => e.scrollWidth > e.clientWidth).length)).toBe(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);

  // The art is small on a phone: a tap enlarges it, another puts it back.
  await page.getByRole('button', { name: /^Enlarge / }).click();
  await page.getByRole('button', { name: 'Close enlarged card' }).click();
  await expect(page.getByRole('button', { name: 'Close enlarged card' })).toHaveCount(0);
});

/** 600 owned cards in two sets: far more than a phone shows. */
async function mockLongCollection(page: Page) {
  const base = fixtures.collectionBlb.cards.find((c) => Object.values(c.owned).some((n) => n > 0))!;
  const cards = Array.from({ length: 600 }, (_, i) => ({
    ...base, scryfall_id: `card-${i}`, name: `Card ${i}`, collector_number: String(i), ...(i < 300 ? {} : { set_code: 'zzz', set_name: 'Second Set' }),
  }));
  await mockApi(page, { '/api/collection': (url) => ({ json: url.pathname === '/api/collection' ? { ...fixtures.collectionBlb, cards } : url.pathname.endsWith('/families') ? fixtures.families : {} }) });
}

/** How many of these are on screen: a list drawn in the wrong place leaves the screen blank. */
const onScreen = (l: Locator) => l.evaluateAll((els) => els.filter((e) => { const r = e.getBoundingClientRect(); return r.height > 0 && r.bottom > 0 && r.top < innerHeight; }).length);

test('phones: a long collection draws only what is near the screen, its jump buttons scroll, and the save bar stays put', async ({ page }) => {
  await mockLongCollection(page);
  await page.goto(COLLECTION_URL);
  const inspect = page.getByRole('button', { name: /^Inspect / });
  await expect(inspect.first()).toBeVisible();
  expect(await inspect.count()).toBeLessThan(80);

  await page.getByRole('button', { name: 'Next set', exact: true }).first().click();
  await expect.poll(() => page.evaluate(() => scrollY)).toBeGreaterThan(2000);
  expect(await inspect.count()).toBeLessThan(80);
  await expect.poll(() => onScreen(inspect)).toBeGreaterThan(1);

  await page.getByRole('button', { name: /^Add .*nonfoil/i }).last().click();
  await expect(page.getByRole('button', { name: 'Review 1 copy to add…' })).toBeInViewport();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
});

test('phones: the count table draws only what is near the screen and keeps the cell you move to in view', async ({ page }) => {
  await mockLongCollection(page);
  await page.goto(`${COLLECTION_URL}&count=true&view=list`);
  const cells = page.getByRole('region', { name: 'Your counts' }).getByRole('textbox');
  await expect(cells.first()).toBeVisible();
  expect(await cells.count()).toBeLessThan(160);
  await cells.first().click();
  for (let i = 0; i < 40; i++) await page.keyboard.press('Enter');
  const focused = page.locator('input:focus');
  await expect(focused).toHaveAttribute('aria-label', /^Card 40 /);
  await expect(focused).toBeInViewport({ ratio: 1 });
  expect(await cells.count()).toBeLessThan(160);
});

test('phones: cards coming back after an empty result leave the page where it was', async ({ page }) => {
  await mockLongCollection(page);
  await page.goto(COLLECTION_URL);
  await page.getByRole('button', { name: 'Collection controls' }).click();
  const name = page.getByRole('searchbox').first();
  await name.fill('zzzz');
  await expect(page.getByText('No card here has “zzzz” in its name')).toBeAttached();
  await page.evaluate(() => scrollTo(0, 120));
  const y = await page.evaluate(() => scrollY);
  expect(y).toBeGreaterThan(50);
  await name.evaluate((el: HTMLInputElement) => { Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(el, ''); el.dispatchEvent(new Event('input', { bubbles: true })); });
  await expect(page.getByRole('button', { name: /^Inspect / }).first()).toBeAttached();
  expect(await page.evaluate(() => scrollY)).toBe(y);
});

test('tablets: columns side by side still draw cards all the way down the page', async ({ page }) => {
  await page.setViewportSize({ width: 900, height: 700 });
  await page.goto(COMPARE_URL);
  const inspect = page.getByRole('button', { name: /^Inspect / });
  await expect(inspect.first()).toBeVisible();
  await page.evaluate(() => scrollTo(0, (document.documentElement.scrollHeight - innerHeight) / 2));
  await expect.poll(() => onScreen(inspect)).toBeGreaterThan(1);
});
