import type { Page } from '@playwright/test';
import { COLLECTION_URL, expect, fixtures, test } from './support';

const base = fixtures.deckDetail.cards.find((c) => c.board === 'main')!.printing;
const like = (id: string, name: string, o: Record<string, unknown> = {}) => ({ printing: { ...base, scryfall_id: id, oracle_id: `o-${id}`, name, type_line: 'Sorcery' }, owned: 0, free: 0, same: true, shared: ['Destroys all'], ...o });

async function openFirst(page: Page) {
  await page.goto(COLLECTION_URL);
  await page.getByRole('article').first().getByRole('button', { name: /^Inspect / }).click();
  const dialog = page.getByRole('dialog');
  return { dialog, name: (await dialog.getByRole('heading', { level: 2 }).textContent())!, similar: dialog.getByRole('region', { name: 'Similar cards' }) };
}

test('the inspector lists similar cards, filters to owned, shows more, and leads back', async ({ page }) => {
  const asked: string[] = [];
  await page.route(/\/api\/cards\/[^/]+\/similar/, (r) => {
    const u = new URL(r.request().url());
    asked.push(`${u.searchParams.get('owned')}|${u.searchParams.get('limit')}`);
    const cards = [like('day', 'Day of Judgment', { owned: 4, free: 3 }), like('wreck', 'Wreck It', { same: false })];
    return r.fulfill({ json: { synced: true, functions: ['Destroys all'], more: true, cards: u.searchParams.get('owned') === 'true' ? cards.slice(0, 1) : cards } });
  });
  const { dialog, name, similar } = await openFirst(page);
  await expect(similar).toContainText('This card: Destroys all');
  await expect(similar.getByRole('listitem').first()).toContainText('Sorcery · 3 unused');
  await expect(similar.getByRole('listitem').nth(1)).toContainText('does this and more');
  await similar.getByRole('button', { name: 'Show more' }).click();
  await expect.poll(() => asked.at(-1)).toBe('false|12');
  await similar.getByText('Only cards I own').click();
  await expect(similar.getByRole('listitem')).toHaveCount(1);
  expect(asked.at(-1)).toBe('true|6');                                       // a new filter starts over
  await similar.getByText('Only cards I own').click();

  await page.setViewportSize({ width: 1200, height: 500 });
  const scrolled = () => dialog.locator('.overflow-y-auto').first().evaluate((el) => el.scrollTop);
  await similar.getByRole('button', { name: 'Day of Judgment' }).scrollIntoViewIfNeeded();
  expect(await scrolled()).toBeGreaterThan(0);
  await similar.getByRole('button', { name: 'Day of Judgment' }).click();
  await expect(dialog.getByRole('heading', { level: 2 })).toHaveText('Day of Judgment');
  await expect.poll(scrolled).toBe(0);                                       // opened at the top
  await expect(dialog.getByText('1 of 2')).toBeVisible();                    // steps through the similar cards
  await page.keyboard.press('ArrowRight');
  await expect(dialog.getByRole('heading', { level: 2 })).toHaveText('Wreck It');
  await dialog.getByRole('button', { name: `Back to ${name}` }).click();
  await expect(dialog.getByRole('heading', { level: 2 })).toHaveText(name);
  await expect(dialog.getByText(/^1 of \d+$/)).not.toHaveText('1 of 2');     // and the first list is back
  await expect(dialog.getByRole('button', { name: /^Back to/ })).toHaveCount(0);
});

test('the inspector says when a card has no known function, or none are stored', async ({ page }) => {
  const first = await openFirst(page);
  await expect(first.similar).toContainText('No known function for this card.');
  await page.route(/\/api\/cards\/[^/]+\/similar/, (r) => r.fulfill({ json: { synced: false, functions: [], more: false, cards: [] } }));
  const again = await openFirst(page);
  await expect(again.similar).toContainText('run “Sync card functions” in Jobs');
});

test('a failed filter can be retried or undone, and ←/→ still step after using it', async ({ page }) => {
  let broken = true;
  await page.route(/\/api\/cards\/[^/]+\/similar/, (r) => (broken && r.request().url().includes('owned=true')
    ? r.fulfill({ status: 500, json: { detail: 'boom' } })
    : r.fulfill({ json: { synced: true, functions: ['Destroys all'], more: true, cards: [like('day', 'Day of Judgment')] } })));
  const { dialog, name, similar } = await openFirst(page);
  const owned = similar.getByRole('checkbox', { name: 'Only cards I own' });
  await owned.click();
  await expect(similar.getByRole('alert')).toContainText('boom', { timeout: 15_000 });
  await expect(owned).toBeVisible();
  broken = false;
  await similar.getByRole('button', { name: 'Try again' }).click();
  await expect(similar.getByRole('listitem')).toHaveCount(1);
  const more = similar.getByRole('button', { name: 'Show more' });
  await more.press('Enter');
  await expect(more).toBeFocused();                                          // still there after loading
  await owned.click();
  await page.keyboard.press('ArrowRight');
  await expect(dialog.getByRole('heading', { level: 2 })).not.toHaveText(name);
});
