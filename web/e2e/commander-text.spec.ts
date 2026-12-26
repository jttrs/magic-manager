import type { Page } from '@playwright/test';
import { expect, fixtures, test } from './support';

const base = fixtures.deckDetail.cards.find((c) => c.board === 'main')!.printing;
const card = (name: string, does: string[], o: Record<string, unknown> = {}) => ({ printing: { ...base, scryfall_id: name, oracle_id: name, name }, owned: 0, free: 0, inclusion_pct: null, does, ...o });
const section = (id: string, label: string, relation: string, cards: string[], total = cards.length) => ({ id, label, about: '', relation, because: [], total, cards });

const ANSWER = {
  synced: true, name: 'Tifa Lockhart', rule: 'Legal in Commander · within green',
  functions: [{ id: 'land.landfall.yours', label: 'Landfall', on: true }, { id: 'evasion.self.trample', label: 'Has trample', on: true }],
  best: { total: 1, cards: ['Chocobo'] },
  sections: [section('land.landfall.yours', 'Landfall', 'same', ['Chocobo', 'Cobra'], 40), section('land.put', 'Puts lands', 'enabler', ['Chocobo'])],
  cards: { Chocobo: card('Chocobo', ['Landfall', 'Puts lands'], { owned: 4, free: 3, inclusion_pct: 60 }), Cobra: card('Cobra', ['Landfall']) },
};
const URL_ = '/explore?a=Tifa%20Lockhart&role=commander';

async function mock(page: Page, answer: (u: URLSearchParams) => unknown = () => ANSWER) {
  const asked: URLSearchParams[] = [];
  await page.route('**/api/card-functions/commander?*', (r) => {
    const u = new URL(r.request().url()).searchParams;
    asked.push(u);
    return r.fulfill({ json: answer(u) });
  });
  return asked;
}

test('a commander’s cards can come from its rules text', async ({ page }) => {
  const asked = await mock(page);
  await page.goto(URL_);
  await page.getByRole('radio', { name: 'Rules text' }).click();
  await expect(page).toHaveURL(/by=text/);
  const sheet = page.getByRole('region', { name: 'Cards that suit Tifa Lockhart' });
  await expect(sheet).toContainText('Best fits');
  await expect(sheet).toContainText('Does the same');
  await expect(sheet).toContainText('first 2 of 40');
  const first = sheet.getByRole('article').first();
  await expect(first).toContainText('Landfall, Puts lands');
  await expect(first).toContainText('4 owned · 3 unused');
  await expect(page.getByText('Legal in Commander · within green.')).toBeVisible();
  expect(asked.at(-1)!.get('name')).toBe('Tifa Lockhart');

  await page.getByRole('radio', { name: 'Unused' }).click();
  await expect.poll(() => asked.at(-1)!.get('own')).toBe('unused');
  const does = page.getByRole('toolbar', { name: 'What this commander does' }).or(page.getByRole('group', { name: 'What this commander does' }));
  await does.getByRole('button', { name: 'Has trample' }).click();
  await expect.poll(() => asked.at(-1)!.get('skip')).toBe('evasion.self.trample');
  await does.getByRole('button', { name: 'Landfall' }).click();             // the last one stays on
  await expect(does.getByRole('button', { name: 'Landfall' })).toHaveAttribute('aria-pressed', 'true');

  await page.reload();
  await expect(page.getByRole('radio', { name: 'Unused' })).toBeChecked();
  await first.getByRole('button', { name: /^Inspect / }).click();
  await expect(page.getByRole('dialog').getByRole('heading', { level: 2 })).toHaveText('Chocobo');
});

test('picking a function asks for more of its cards and keeps the others on offer', async ({ page }) => {
  const asked = await mock(page, (u) => (u.get('only') ? { ...ANSWER, best: { total: 0, cards: [] }, sections: ANSWER.sections.slice(0, 1) } : ANSWER));
  await page.goto(`${URL_}&by=text`);
  const picker = page.getByRole('button', { name: /^Functions / });
  await picker.click();
  await page.getByRole('option', { name: /Landfall/ }).or(page.getByRole('checkbox', { name: /Landfall/ })).first().click();
  await expect.poll(() => asked.find((u) => u.get('only') === 'land.landfall.yours')?.get('limit')).toBe('300');
  await expect(page.getByRole('region', { name: /^Cards that suit/ })).not.toContainText('Best fits');
  await expect(page.getByText('Puts lands').first()).toBeVisible();          // still in the picker
});

test('a commander picked from Rankings starts without the last one’s choices, under its catalog name', async ({ page }) => {
  const asked = await mock(page);
  // The server reads a typed name loosely and answers with the catalog's.
  await page.route('**/api/explore/card?*', (r) => {
    const u = new URL(r.request().url());
    if (u.searchParams.get('a') !== 'tifa lockhart') return r.fallback();
    u.searchParams.set('a', 'Tifa Lockhart');
    return r.fallback({ url: u.toString() });
  });
  await page.goto('/explore?a=tifa%20lockhart&role=commander&by=text&only=land.put&skip=evasion.self.trample');
  await expect.poll(() => asked.at(-1)?.get('name')).toBe('Tifa Lockhart');      // typed in lower case
  await page.getByRole('link', { name: 'Rankings' }).click();
  await page.getByRole('button', { name: 'List view' }).or(page.getByRole('button', { name: 'Switch to list view' })).first().click();
  await page.getByRole('link', { name: 'Cloud, Ex-SOLDIER' }).or(page.getByRole('main').locator('th a')).first().click();
  await expect(page).toHaveURL(/mode=card/);
  await expect(page).not.toHaveURL(/only=|skip=/);
});

test('a Rules text link works when the card can’t be read from EDHREC', async ({ page }) => {
  await mock(page);
  await page.route('**/api/explore/card?*', (r) => r.fulfill({ status: 502, json: { detail: 'EDHREC is down' } }));
  await page.goto('/explore?a=Tifa%20Lockhart&by=text');
  await expect(page.getByRole('region', { name: 'Cards that suit Tifa Lockhart' })).toBeVisible({ timeout: 20_000 });
});

test('says when the tags aren’t stored, or the card has no known function', async ({ page }) => {
  let answer: unknown = { ...ANSWER, synced: false, functions: [], sections: [], cards: {}, best: { total: 0, cards: [] } };
  await mock(page, () => answer);
  await page.goto(`${URL_}&by=text`);
  await expect(page.getByText('No card functions stored yet')).toBeVisible();
  answer = { ...(answer as object), synced: true };
  await page.reload();
  await expect(page.getByText('No known function for this card')).toBeVisible();
});

test('comparing two commanders stays on what decks run', async ({ page }) => {
  const asked = await mock(page);
  await page.goto('/explore?a=Tifa%20Lockhart&b=Cloud%2C%20Ex-SOLDIER&role=commander&by=text');
  await expect(page.locator('h2[id^="col-"]')).toHaveCount(3);
  await expect(page.getByRole('radio', { name: 'Rules text' })).toHaveCount(0);
  expect(asked).toHaveLength(0);
});
