import { COLLECTION_URL, expect, mockApi, test } from './support';

const points = (...usd: number[]) => usd.map((v, i) => ({ day: `2026-0${i + 1}-05`, usd: v }));
const prices = {
  scryfall_id: 'x',
  presale_dropped: true,
  printings: 1,
  series: [{ finish: 'nonfoil', points: points(1, 2, 4) }, { finish: 'foil', points: points(5, 5, 6) }],
};
const trend = (window: string | null) => ({
  start: '2026-01-05', end: '2026-03-05', start_moved: window === 'all', printings: 12, followed: 10,
  points: points(100, 90, window === '1y' ? 120 : 80), change_usd: window === '1y' ? 20 : -20, change_pct: window === '1y' ? 0.2 : -0.2,
  up: 6, down: 3, flat: 1,
});

test('the card inspector charts this printing, one line per finish, for the period you pick', async ({ page }) => {
  await mockApi(page, { '/api/cards/': (url) => (url.pathname.endsWith('/prices') ? { json: prices } : { status: 404, json: { detail: 'none' } }) });
  await page.goto(COLLECTION_URL);
  await page.getByRole('article').first().getByRole('button', { name: /^Inspect / }).click();
  const section = page.getByRole('dialog').getByRole('tabpanel', { name: 'Price history' });
  const chart = section.getByRole('img', { name: /Nonfoil: \$1\.00 to \$4\.00.*Foil: \$5\.00 to \$6\.00/ });
  await expect(chart).toBeVisible();
  await expect(section.getByText('Prices from before this printing’s release are left out.')).toBeVisible();

  // Pointing at the chart reads out the nearest day.
  const box = (await chart.boundingBox())!;
  await page.mouse.move(box.x + box.width - 2, box.y + box.height / 2);
  await expect(section.getByText(/Mar 5, 2026 · Nonfoil \$4\.00 · ✦ Foil \$6\.00/)).toBeVisible();

  // The keyboard reads any day, without stepping to another card; there is no table of dates here.
  await expect(section.getByText(/All \d+ dates/)).toHaveCount(0);
  const name = (await page.getByRole('dialog').getByRole('heading', { level: 2 }).textContent())!;
  const day = section.getByRole('slider', { name: 'Day' });
  await day.focus();
  await day.press('ArrowLeft');
  await expect(day).toHaveAttribute('aria-valuetext', 'Feb 5, 2026 · Nonfoil $2.00 · ✦ Foil $5.00');
  await day.press('Home');
  await expect(day).toHaveAttribute('aria-valuenow', '0');
  await expect(section.getByText(/Jan 5, 2026 · Nonfoil \$1\.00/)).toBeVisible();
  await expect(page.getByRole('dialog').getByRole('heading', { level: 2 })).toHaveText(name);

  await section.getByRole('radio', { name: '3 months' }).click();
  await expect(section.getByRole('radio', { name: '3 months' })).toBeChecked();
});

test('the chart can follow any printing of the card instead of this one', async ({ page }) => {
  await mockApi(page, {
    '/api/cards/': (url) => {
      if (!url.pathname.endsWith('/prices')) return { status: 404, json: { detail: 'none' } };
      const any = url.searchParams.get('printing') === 'any';
      return { json: any ? { ...prices, printings: 14, series: [{ finish: 'nonfoil', points: points(0.5, 0.4, 0.3) }] } : { ...prices, series: [] } };
    },
  });
  await page.goto(COLLECTION_URL);
  await page.getByRole('article').first().getByRole('button', { name: /^Inspect / }).click();
  const section = page.getByRole('dialog').getByRole('tabpanel', { name: 'Price history' });
  // The choice stays on hand when this printing has no prices.
  await expect(section.getByText('No past prices for this printing yet.')).toBeVisible();
  await section.getByRole('checkbox', { name: 'Any printing' }).click();
  await expect(section.getByRole('img', { name: /Nonfoil: \$0\.50 to \$0\.30/ })).toBeVisible();
  await expect(section.getByText(/^The cheapest of 14 printings each day\./)).toBeVisible();
});

test('a printing with no stored prices says so', async ({ page }) => {
  await page.goto(COLLECTION_URL);
  await page.getByRole('article').first().getByRole('button', { name: /^Inspect / }).click();
  await expect(page.getByRole('dialog').getByText('No past prices for this printing yet.')).toBeVisible();
});

test('Collection charts what the copies you own in the shown families were worth', async ({ page }) => {
  const asked: string[] = [];
  await mockApi(page, {
    '/api/collection/price-trend': (url) => {
      asked.push(url.search);
      return { json: trend(url.searchParams.get('window')) };
    },
  });
  await page.goto(COLLECTION_URL);
  await page.getByRole('button', { name: 'Price history' }).click();
  const dialog = page.getByRole('dialog', { name: 'Price history' });
  await expect(dialog.getByText('+$20.00 (+20%)')).toBeVisible();
  await expect(dialog.getByText(/Follows the 10 of your 12 printings/)).toBeVisible();
  expect(asked[0]).toBe('?families=blb&window=1y');
  await dialog.getByText('All 3 dates').click();
  await expect(dialog.getByRole('row', { name: /Feb 5, 2026 \$90\.00/ })).toBeVisible();

  await dialog.getByRole('radio', { name: 'All' }).click();
  await expect(dialog.getByText('−$20.00 (−20%)')).toBeVisible();
  await expect(dialog.getByText(/^Starts Jan 5, 2026/)).toBeVisible();
});

test('a failed read offers another try', async ({ page }) => {
  await mockApi(page, { '/api/collection/price-trend': () => ({ status: 404, json: { detail: 'unknown set' } }) });
  await page.goto(COLLECTION_URL);
  await page.getByRole('button', { name: 'Price history' }).click();
  await expect(page.getByRole('alert')).toContainText('Couldn’t load the price history: unknown set');
  await expect(page.getByRole('button', { name: 'Try again' })).toBeVisible();
});

test('on a touch screen a tapped day stays read out', async ({ browser, baseURL }) => {
  const context = await browser.newContext({ hasTouch: true, baseURL });
  const page = await context.newPage();
  await mockApi(page, { '/api/collection/price-trend': (url) => ({ json: trend(url.searchParams.get('window')) }) });
  await page.goto(COLLECTION_URL);
  await page.getByRole('button', { name: 'Price history' }).click();
  const box = (await page.getByRole('img', { name: /Total value/ }).boundingBox())!;
  await page.touchscreen.tap(box.x + 4, box.y + box.height / 2);
  await expect(page.getByText('Jan 5, 2026 · $100.00')).toBeVisible();
  await context.close();
});
