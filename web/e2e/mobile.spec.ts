import { COLLECTION_URL, COMPARE_URL, expect, test } from './support';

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
