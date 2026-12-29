import type { Page } from '@playwright/test';
import { COLLECTION_URL, expect, fixtures, test } from './support';

const base = fixtures.deckDetail.cards.find((c) => c.board === 'main')!.printing;
const like = (id: string, name: string, o: Record<string, unknown> = {}) => ({ printing: { ...base, scryfall_id: id, oracle_id: `o-${id}`, name, type_line: 'Sorcery' }, owned: 0, free: 0, same: true, shared: ['Destroys all'], ...o });
/** Thirty similar cards, the server sending as many as asked for. */
const many = [like('day', 'Day of Judgment', { owned: 4, free: 3 }), like('wreck', 'Wreck It', { same: false }), ...Array.from({ length: 28 }, (_, i) => like(`w${i}`, `Wrath ${i}`))];
const reply = (cards: typeof many, limit: number) => ({ json: { synced: true, functions: ['Destroys all'], more: cards.length > limit, cards: cards.slice(0, limit) } });

async function openFirst(page: Page) {
  await page.goto(COLLECTION_URL);
  await page.getByRole('article').first().getByRole('button', { name: /^Inspect / }).click();
  const dialog = page.getByRole('dialog');
  const name = (await dialog.getByRole('heading', { level: 2 }).textContent())!;
  await dialog.getByRole('tab', { name: 'Similar cards' }).click();
  return { dialog, name, similar: dialog.getByRole('tabpanel', { name: 'Similar cards' }) };
}

test('the inspector lists similar cards, filters to owned, pages through them, and leads back', async ({ page }) => {
  const asked: [string, number][] = [];
  await page.route(/\/api\/cards\/[^/]+\/similar/, (r) => {
    const u = new URL(r.request().url());
    const owned = u.searchParams.get('owned') ?? '';
    const limit = Number(u.searchParams.get('limit'));
    asked.push([owned, limit]);
    return r.fulfill(reply(owned === 'true' ? many.slice(0, 1) : many, limit));
  });
  const { dialog, name, similar } = await openFirst(page);
  await expect(similar).toContainText('This card: Destroys all');
  const rows = similar.getByRole('listitem');
  await expect(rows.first()).toContainText('Sorcery · 3 unused');
  await expect(rows.nth(1)).toContainText('does this and more');

  // One page of what fits; the next one asks the server for more when it needs to.
  const page1 = await rows.count();
  expect(page1).toBeGreaterThan(1);
  expect(page1).toBeLessThan(30);
  await expect(similar.getByText(`1–${page1}`)).toBeVisible();
  const before = Math.max(...asked.map(([, n]) => n));
  await similar.getByRole('button', { name: 'Next page' }).click();
  await expect.poll(() => Math.max(...asked.map(([, n]) => n))).toBeGreaterThan(before);
  await expect(similar.getByText(new RegExp(`^${page1 + 1}–`))).toBeVisible();
  await expect(rows.first()).not.toContainText('Day of Judgment');

  await similar.getByText('Only cards I own').click();
  await expect(rows).toHaveCount(1);
  await expect(similar.getByRole('button', { name: 'Next page' })).toHaveCount(0); // it all fits
  expect(asked.at(-1)![0]).toBe('true');
  await similar.getByText('Only cards I own').click();
  await expect(similar.getByText(new RegExp(`^${page1 + 1}–`))).toBeVisible();  // back on the page it was left at
  await similar.getByRole('button', { name: 'Previous page' }).click();

  await similar.getByRole('button', { name: 'Day of Judgment' }).click();
  await expect(dialog.getByRole('heading', { level: 2 })).toHaveText('Day of Judgment');
  await expect(dialog.getByText(/^1 of \d+$/).filter({ hasNotText: name })).toBeVisible(); // steps through the similar cards
  const stepped = await dialog.getByText(/^1 of \d+$/).textContent();
  await page.keyboard.press('ArrowRight');
  await expect(dialog.getByRole('heading', { level: 2 })).toHaveText('Wreck It');
  await dialog.getByRole('button', { name: `Back to ${name}` }).click();
  await expect(dialog.getByRole('heading', { level: 2 })).toHaveText(name);
  await expect(dialog.getByText(/^1 of \d+$/)).not.toHaveText(stepped!);         // and the first list is back
  await expect(dialog.getByRole('button', { name: /^Back to/ })).toHaveCount(0);
});

test('the inspector says when a card has no known function, or none are stored', async ({ page }) => {
  const first = await openFirst(page);
  await expect(first.similar).toContainText('No known function for this card.');
  await page.route(/\/api\/cards\/[^/]+\/similar/, (r) => r.fulfill({ json: { synced: false, functions: [], more: false, cards: [] } }));
  const again = await openFirst(page);
  await expect(again.similar).toContainText('run “Sync card tags” in Jobs');
});

test('a failed filter can be retried or undone, and ←/→ still step after using it', async ({ page }) => {
  let broken = true;
  await page.route(/\/api\/cards\/[^/]+\/similar/, (r) => {
    const u = new URL(r.request().url());
    if (broken && u.searchParams.get('owned') === 'true') return r.fulfill({ status: 500, json: { detail: 'boom' } });
    return r.fulfill(reply(many, Number(u.searchParams.get('limit'))));
  });
  const { dialog, name, similar } = await openFirst(page);
  const owned = similar.getByRole('checkbox', { name: 'Only cards I own' });
  await owned.click();
  await expect(similar.getByRole('alert')).toContainText('boom', { timeout: 15_000 });
  await expect(owned).toBeVisible();
  broken = false;
  await similar.getByRole('button', { name: 'Try again' }).click();
  await expect(similar.getByRole('listitem').first()).toBeVisible();
  const next = similar.getByRole('button', { name: 'Next page' });
  await next.press('Enter');
  await expect(next).toBeFocused();                                              // still there after paging
  await owned.click();
  await page.keyboard.press('ArrowRight');
  await expect(dialog.getByRole('heading', { level: 2 })).not.toHaveText(name);
});
