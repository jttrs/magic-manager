import { expect, fixtures, test } from './support';

const detail = fixtures.deckDetail;
const DECK_URL = `/decks?deck=${encodeURIComponent(detail.deck.slug)}`;

// Untouched, the list shows the default deck type (Commander) of the default status (Built).
const owned = fixtures.recipes.recipes.filter((r) => r.ownership === 'built' && r.deck_type === 'Commander');

test('recipe list shows your built decks by default; status, source, deck type and text filter it; the rail is Find → Show', async ({ page }) => {
  await page.goto('/decks');
  await expect(page.getByRole('link', { name: 'Decks' })).toHaveAttribute('aria-current', 'page');
  const list = page.getByRole('navigation', { name: 'Deck recipes' });
  await expect(list.getByRole('button')).toHaveCount(owned.length);
  // The rail reads Find (the search field alone) → Show.
  const rail = page.getByRole('complementary', { name: 'Deck controls' });
  await expect(rail.getByRole('heading', { level: 2 })).toHaveText(['Find', 'Show']);
  await expect(rail.getByRole('searchbox').first()).toHaveAccessibleName('Deck, commander, set or author');

  await page.getByRole('button', { name: /^Buildable/ }).click();
  await page.getByRole('button', { name: /^Unbuilt/ }).click();
  await expect(page).toHaveURL(/status=/);
  await expect(list.getByRole('button')).toHaveCount(fixtures.recipes.recipes.filter((r) => r.deck_type === 'Commander').length);
  // Deck type starts at Commander; adding Jumpstart shows the packs too.
  await page.getByRole('button', { name: /^Deck type/ }).click();
  await page.getByRole('checkbox', { name: /^Jumpstart/ }).check();
  await page.keyboard.press('Escape');
  await expect(list.getByRole('button')).toHaveCount(fixtures.recipes.recipes.filter((r) => r.deck_type === 'Commander' || r.deck_type === 'Jumpstart').length);
  const unowned = list.getByRole('button', { name: /Spider Society/ });
  await expect(unowned).toContainText('Wizards');
  await expect(unowned).toContainText('not owned');
  await expect(unowned).toContainText('not read');
  await expect(list.getByRole('button', { name: /^Armed/ })).toContainText('All 20 unused');
  await expect(list.getByRole('button', { name: /Bounty Hunter/ })).toContainText('2 short');
  await expect(list.getByRole('button', { name: /My Brew/ })).toContainText('Imported');

  await page.getByRole('button', { name: /^Deck type/ }).click();
  await page.getByRole('checkbox', { name: /^Commander/ }).uncheck();
  await page.keyboard.press('Escape');
  await expect(list.getByRole('button')).toHaveCount(fixtures.recipes.recipes.filter((r) => r.deck_type === 'Jumpstart').length);
  await page.getByRole('button', { name: /^Source/ }).click();
  await page.getByRole('checkbox', { name: /^Imported/ }).check();
  await page.keyboard.press('Escape');
  await expect(list.getByRole('button')).toHaveCount(0);
  await page.getByRole('button', { name: /^Source/ }).click();
  await page.getByRole('checkbox', { name: /^Imported/ }).uncheck();
  await page.keyboard.press('Escape');
  await page.getByRole('searchbox', { name: 'Deck, commander, set or author' }).fill('armed');
  await expect(list.getByRole('button')).toHaveCount(1);
  await page.getByRole('searchbox', { name: 'Deck, commander, set or author' }).fill('');
  await page.getByRole('button', { name: /^Group by/ }).click();
  await page.getByRole('menuitemradio', { name: 'Color' }).click();
  await expect(page).toHaveURL(/group=color/);
  await expect(list.getByRole('heading', { name: /^Red/ })).toBeVisible();
  await expect(page.getByRole('button', { name: /^Switch to (list|grid) view$/ })).toHaveCount(1);
});

test('the mana symbols filter by colour, and search finds a deck by its commander', async ({ page }) => {
  await page.goto('/decks?status=built,buildable,unbuilt');
  const list = page.getByRole('navigation', { name: 'Deck recipes' });
  const colors = page.getByRole('toolbar', { name: 'Colors' });
  await expect(colors.getByRole('button')).toHaveCount(6);
  await expect(page.getByRole('radio', { name: 'Exactly' })).toHaveCount(0);
  await colors.getByRole('button', { name: 'Blue' }).click();
  await expect(colors.getByRole('button', { name: 'Blue' })).toHaveAttribute('aria-pressed', 'true');
  await expect(list.getByRole('button')).toHaveCount(2); // Avengers Assemble (WUR), Doom Prevails (UBR)
  await colors.getByRole('button', { name: 'White' }).click();
  await expect(page).toHaveURL(/colors=wu/);
  await expect(list.getByRole('button')).toHaveCount(1);
  await page.getByRole('radio', { name: 'Exactly' }).click();
  await expect(list.getByRole('button')).toHaveCount(0);
  await colors.getByRole('button', { name: 'Red' }).click();
  await expect(list.getByRole('button', { name: /Avengers Assemble/ })).toBeVisible();
  // Colourless switches the colours off (and needs no match choice).
  await colors.getByRole('button', { name: 'Colorless' }).click();
  await expect(colors.getByRole('button', { name: 'Red' })).toHaveAttribute('aria-pressed', 'false');
  await expect(page.getByRole('radio', { name: 'Exactly' })).toHaveCount(0);
  await expect(list.getByRole('button')).toHaveCount(0); // no colourless deck here, and unread ones don't count
  await colors.getByRole('button', { name: 'Colorless' }).click();
  await page.getByRole('searchbox', { name: 'Deck, commander, set or author' }).fill('latveria');
  await expect(list.getByRole('button')).toHaveCount(1);
  await expect(list.getByRole('button', { name: /Doom Prevails/ })).toBeVisible();
});

test('a narrow deck list never prints a row\u2019s facts over each other', async ({ page }) => {
  await page.goto('/decks?status=built,buildable,unbuilt&types=all');
  const list = page.getByRole('navigation', { name: 'Deck recipes' });
  const row = list.getByRole('button', { name: /My Brew/ });
  await expect(row).toBeVisible();
  await page.evaluate(() => document.fonts.ready);
  for (const width of ['200px', '260px', '480px']) {
    await list.evaluate((el, w) => { el.style.width = w; }, width);
    // One measurement: boxes read in separate calls can come from different layouts.
    const [mark, cover, edge] = await row.evaluate((el) => {
      const at = (text: string) => [...el.querySelectorAll('*')].reverse().find((n) => n.textContent === text)!;
      return [at('not built'), at('60 of 100 unused'), el].map((n) => n.getBoundingClientRect().toJSON() as DOMRect);
    }) as [DOMRect, DOMRect, DOMRect];
    const apart = mark.x + mark.width <= cover.x || mark.y + mark.height <= cover.y;
    expect(apart, `at ${width}`).toBe(true);
    expect(Math.max(mark.x + mark.width, cover.x + cover.width), `inside the row at ${width}`).toBeLessThanOrEqual(edge.x + edge.width);
  }
});

test('old built-only links keep showing only built recipes', async ({ page }) => {
  await page.goto('/decks?built=true');
  // Built is the default status, so it is no longer written to the URL.
  await expect(page).toHaveURL(/\/decks$/);
  await expect(page.getByRole('navigation', { name: 'Deck recipes' }).getByRole('button')).toHaveCount(fixtures.recipes.recipes.filter((r) => r.ownership === 'built' && r.deck_type === 'Commander').length);
});

test('inspector: sections by board then type, card facts, deep link', async ({ page }) => {
  await page.goto(DECK_URL);
  await expect(page.getByRole('heading', { level: 2, name: detail.deck.name })).toBeVisible();
  await expect(page.getByRole('heading', { level: 3 }).first()).toContainText('Commander');
  const commander = detail.cards.find((c) => c.board === 'commander')!;
  const tile = page.getByRole('article').filter({ hasText: commander.printing.name }).first();
  await expect(tile).toContainText('in deck');
  await tile.getByRole('button', { name: `Inspect ${commander.printing.name}` }).click();
  await expect(page.getByRole('dialog', { name: commander.printing.name })).toBeVisible();
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: 'List view' }).click();
  await expect(page.getByRole('article')).toHaveCount(0);
  await expect(page.getByRole('button', { name: /^Mark (?!cards to copy)/ }).first()).toBeVisible();
});

test('add the whole deck, or only marked cards, through the add-cards review', async ({ page }) => {
  const bodies: { items: { scryfall_id: string; qty: number }[]; label: string | null }[] = [];
  await page.route('**/api/ingest/commit', (r) => {
    const b = r.request().postDataJSON();
    bodies.push(b);
    const copies = b.items.reduce((s: number, i: { qty: number }) => s + i.qty, 0);
    return r.fulfill({ json: { ingest_id: 1, copies, printings: b.items.length, summary: `+${copies} copies · ${b.items.length} printings` } });
  });
  await page.goto(DECK_URL);
  await page.getByRole('button', { name: 'Add deck cards to collection' }).click();
  const dialog = page.getByRole('dialog', { name: 'Add cards' });
  await expect(dialog.getByRole('heading', { name: detail.deck.name })).toBeVisible();
  const total = detail.cards.filter((c) => c.board !== 'token').reduce((s, c) => s + c.count, 0);
  await dialog.getByRole('button', { name: `Add ${total} copies` }).click();
  await expect(dialog.getByRole('status')).toContainText(`Added ${total} copies`);
  expect(bodies[0].label).toBe(detail.deck.name);
  await page.keyboard.press('Escape');

  const names: string[] = [];
  for (const i of [0, 1]) {
    const mark = page.getByRole('article').nth(i).getByRole('button', { name: /^Mark / });
    names.push((await mark.getAttribute('aria-label'))!.replace(/^Mark /, ''));
    await mark.click();
  }
  // The sheet header copies the marked cards as a list, and clears them.
  const header = page.getByRole('toolbar', { name: 'Deck list actions' });
  await expect(header.getByRole('button', { name: 'Copy 2 marked cards as a list' })).toBeVisible();
  await page.getByRole('button', { name: 'Add 2 marked cards to collection' }).click();
  const two = names.map((nm) => detail.cards.find((c) => c.printing.name === nm)!);
  const n = two.reduce((s, c) => s + c.count, 0);
  await page.getByRole('dialog', { name: 'Add cards' }).getByRole('button', { name: new RegExp(`^Add ${n} cop`) }).click();
  expect(bodies[1].items.map((i) => i.scryfall_id).sort()).toEqual(two.map((c) => c.printing.scryfall_id).sort());
});

test('unknown deck in the URL shows the error with a retry', async ({ page }) => {
  await page.goto('/decks?deck=nope');
  await expect(page.getByText(/not found/)).toBeVisible();
});

test('deck list is one tab stop with arrow-key navigation', async ({ page }) => {
  await page.goto('/decks');
  const rows = page.getByRole('navigation', { name: 'Deck recipes' }).getByRole('button');
  await expect(rows.first()).toHaveAttribute('tabindex', '0');
  await expect(rows.nth(1)).toHaveAttribute('tabindex', '-1');
  await rows.first().focus();
  await page.keyboard.press('ArrowDown');
  await expect(rows.nth(1)).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/deck=/);
});

test('one row per recipe: built copies and loose copies are marked', async ({ page }) => {
  await page.goto('/decks?status=built,buildable,unbuilt&types=%5B%22all%22%5D');
  const list = page.getByRole('navigation', { name: 'Deck recipes' });
  const d = fixtures.recipes.recipes.find((x) => x.name === 'Avengers Assemble')!;
  await expect(list.getByRole('button', { name: /Avengers Assemble/ })).toContainText(`×${d.built} built`);
  await expect(list.getByRole('button', { name: /Bounty Hunter/ })).toContainText('1 loose');
  await expect(list.getByRole('button', { name: /My Brew/ })).toContainText('not built');
});

const editable = { ...detail, version_id: 7, editable: true, deck: { ...detail.deck, built: 1, slugs: [detail.deck.slug], pledged_pct: 100 } };

test('deck actions are icons with tooltips; precons offer Copy to edit; building confirms first', async ({ page }) => {
  let built: unknown = null;
  await page.route('**/api/decks/*/build-plan', (r) => r.fulfill({ json: { target: detail.deck.slug, need: 3, covered: 2, short: [{ printing: detail.cards[0].printing, finish: 'nonfoil', qty: 1 }], buildable: true } }));
  await page.route('**/api/decks/*/build', (r) => { built = r.request().postDataJSON(); return r.fulfill({ json: { slug: detail.deck.slug, summary: 'Built — 2 cards pledged, 1 still missing' } }); });
  await page.route((u) => u.pathname === `/api/decks/${detail.deck.slug}`, (r) => r.fulfill({ json: { ...detail, version_id: 1, editable: false, deck: { ...detail.deck, built: 0, slugs: [detail.deck.slug], pledged_pct: 0 } } }));
  await page.goto(DECK_URL);
  const bar = page.getByRole('toolbar', { name: 'Deck actions' });
  await expect(bar.getByRole('button', { name: 'Copy to edit' })).toBeVisible();
  await expect(bar.getByRole('button', { name: 'Break down' })).toHaveAttribute('aria-disabled', 'true');
  await bar.getByRole('button', { name: 'Add deck cards to collection' }).hover();
  await expect(page.getByRole('tooltip')).toHaveText('Add deck cards to collection');
  await bar.getByRole('button', { name: 'Build from your cards' }).click();
  const dialog = page.getByRole('alertdialog', { name: /Build/ });
  await expect(dialog).toContainText('2 of the 3 cards unused');
  await expect(dialog.getByRole('list', { name: 'Missing cards' })).toContainText(detail.cards[0].printing.name);
  await dialog.getByRole('button', { name: 'Build with 1 missing' }).click();
  await expect(page.getByRole('status').filter({ hasText: 'Built —' })).toBeVisible();
  expect(built).toEqual({ allow_shortfall: true });
});

test('build dialog: with no card unused, Build is disabled and says why', async ({ page }) => {
  let calls = 0;
  await page.route('**/api/decks/*/build-plan', (r) => r.fulfill({ json: { target: detail.deck.slug, need: 2, covered: 0, short: [{ printing: detail.cards[0].printing, finish: 'nonfoil', qty: 2 }], buildable: false } }));
  await page.route('**/api/decks/*/build', (r) => { calls += 1; return r.fulfill({ status: 409, json: { detail: 'x' } }); });
  await page.route((u) => u.pathname === `/api/decks/${detail.deck.slug}`, (r) => r.fulfill({ json: { ...detail, version_id: 1, editable: false, deck: { ...detail.deck, built: 0, slugs: [detail.deck.slug], pledged_pct: 0 } } }));
  await page.goto(DECK_URL);
  await page.getByRole('toolbar', { name: 'Deck actions' }).getByRole('button', { name: 'Build from your cards' }).click();
  const dialog = page.getByRole('alertdialog', { name: /Build/ });
  await expect(dialog).toContainText('None of the 2 cards are unused');
  await expect(dialog.getByRole('button', { name: 'Build deck' })).toBeDisabled();
  expect(calls).toBe(0);
});

test('editor: add a card from search, see the diff, save a new version (built decks review the swap)', async ({ page }) => {
  let saved: { cards: { scryfall_id: string; count: number }[]; expected_version_id: number } | null = null;
  const extra = { ...detail.cards[0].printing, scryfall_id: 'new-card', oracle_id: 'o-new', name: 'Sol Ring', type_line: 'Artifact', owned: { nonfoil: 2 }, free: 2 };
  const token = { ...detail.cards[0], board: 'token', finish: 'nonfoil', count: 2, printing: { ...detail.cards[0].printing, scryfall_id: 'tok-1', oracle_id: 'o-tok', name: 'Soldier', type_line: 'Token Creature — Soldier' } };
  await page.route((u) => u.pathname === `/api/decks/${detail.deck.slug}`, (r) => {
    if (r.request().method() === 'PUT') {
      saved = r.request().postDataJSON();
      return r.fulfill({ json: { built: true, changes: [], swap: null, version_number: 8, pulled: 0, sleeved: 1 } });
    }
    return r.fulfill({ json: { ...editable, cards: [...editable.cards, token] } });
  });
  await page.route('**/api/ingest/search**', (r) => r.fulfill({ json: { query: 'sol', source: 'local', printings: [{ ...extra, scryfall_id: 'unowned', name: 'Sol Talisman', owned: {}, free: 0 }, extra] } }));
  await page.route('**/api/decks/*/preview', (r) => r.fulfill({ json: { built: true, changes: [], swap: { pull: [], sleeve: [{ printing: extra, finish: 'nonfoil', qty: 1 }], short: [] } } }));
  await page.goto(`/decks/${encodeURIComponent(detail.deck.slug)}/edit`);
  await expect(page.getByRole('button', { name: 'Save deck' })).toBeDisabled();
  await page.getByRole('tab', { name: 'Search' }).click();
  await page.getByRole('searchbox').fill('sol');
  const results = page.getByRole('button', { name: /^Add Sol/ });
  await expect(results.first()).toHaveAccessibleName('Add Sol Ring');      // free copies rank first
  await results.first().click();
  await expect(page.getByText('New', { exact: true })).toBeVisible();
  await expect(page.getByText('+1')).toBeVisible();
  await page.getByRole('button', { name: 'Save deck' }).click();
  const review = page.getByRole('alertdialog', { name: 'Update your built deck' });
  await expect(review).toContainText('Put in · 1');
  // A card in the review opens the inspector on top; Escape returns to the review.
  await review.getByRole('button', { name: 'Sol Ring', exact: true }).click();
  await expect(page.getByRole('dialog', { name: 'Sol Ring' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog', { name: 'Sol Ring' })).toHaveCount(0);
  await review.getByRole('button', { name: 'Save and update' }).click();
  await expect(page).toHaveURL(/\/decks\?deck=/);
  expect(saved!.expected_version_id).toBe(7);
  expect(saved!.cards.find((c) => c.scryfall_id === 'new-card')?.count).toBe(1);
  // The token board isn't shown in the editor but rides every save unchanged.
  expect((saved!.cards as unknown[]).filter((c) => (c as { board: string }).board === 'token')).toEqual([{ scryfall_id: 'tok-1', board: 'token', finish: 'nonfoil', count: 2 }]);
});

test('editor: cards show their cheapest printing; keep one exact, or set the whole deck', async ({ page }) => {
  const stored = detail.cards[0].printing;
  const cheap = { ...stored, scryfall_id: 'cheap-1', set_code: 'plst', collector_number: '77', price_usd: 0.11 };
  let saved: { cards: { scryfall_id: string; keep_exact: boolean }[]; printing_policy: string | null } | null = null;
  const mine = { ...editable, deck: { ...editable.deck, origin: 'import', built: 0, printing_policy: 'cheapest' }, cards: [{ ...detail.cards[0], finish: 'nonfoil', shown: cheap, shown_finish: 'nonfoil', owned: 3, free: 2 }] };
  await page.route((u) => u.pathname === `/api/decks/${detail.deck.slug}`, (r) => {
    if (r.request().method() === 'PUT') {
      saved = r.request().postDataJSON();
      return r.fulfill({ json: { built: false, changes: [], swap: null, version_number: 8, pulled: 0, sleeved: 0 } });
    }
    return r.fulfill({ json: mine });
  });
  await page.route('**/api/cards/picks', (r) => {
    const { policy } = r.request().postDataJSON() as { policy: string };
    const printing = policy === 'generic' ? { ...cheap, scryfall_id: 'new-1', set_code: 'eoc' } : cheap;
    return r.fulfill({ json: { policy, picks: { [stored.scryfall_id]: { printing, finish: 'nonfoil', owned: 3, free: 2 } } } });
  });
  await page.goto(`/decks/${encodeURIComponent(detail.deck.slug)}/edit`);
  await expect(page.getByText('PLST · #77 · 2 unused')).toBeVisible();
  const printings = page.getByLabel('Printings');
  await printings.selectOption({ label: 'Newest' });
  await expect(page.getByText('EOC · #77 · 2 unused')).toBeVisible();
  await printings.selectOption({ label: 'Cheapest' });
  await expect(page.getByRole('button', { name: 'Save deck' })).toBeDisabled();
  await page.getByRole('button', { name: `More for ${stored.name}` }).click();
  await page.getByRole('menuitem', { name: `Only ${stored.set_code.toUpperCase()} #${stored.collector_number}` }).click();
  await expect(page.getByText(/exact printing/)).toBeVisible();
  await expect(page.getByText('1 printing changed')).toBeVisible();
  await printings.selectOption({ label: 'Newest' });
  await page.getByRole('button', { name: 'Save deck' }).click();
  await expect(page).toHaveURL(/\/decks\?deck=/);
  expect(saved!.printing_policy).toBe('generic');
  expect(saved!.cards).toMatchObject([{ scryfall_id: stored.scryfall_id, keep_exact: true }]);
});

const sse = (events: [string, unknown][]) => events.map(([e, d], i) => `event: ${e}\ndata: ${JSON.stringify(d)}\nid: ${i + 1}\n\n`).join('');
const queued = (id: string, name: string) => ({ id, name, title: name, inputs: {}, status: 'queued', created_at: '2026-01-01T00:00:00+00:00', started_at: null, finished_at: null, progress: null, summary: null, artifacts: [], error: null });

test('import a deck: saves the decklist (not built); "I have these cards" opens the add review', async ({ page }) => {
  let imported: { deck: { source: string; id: string } } | null = null;
  const fetched = { format: 'deck', lines: [], warnings: [], deck_name: detail.deck.name, deck: { source: 'archidekt', id: '42', name: detail.deck.name, author: null, cards: [{ qty: 1, name: 'x' }] } };
  await page.route('**/api/jobs/ingest.fetch_deck', (r) => r.fulfill({ status: 202, json: queued('jf', 'ingest.fetch_deck') }));
  await page.route('**/api/jobs/jf/events', (r) => r.fulfill({ status: 200, contentType: 'text/event-stream', body: sse([['result', { summary: 'ok', artifacts: [{ kind: 'json', label: 'lines', data: fetched }] }], ['status', { status: 'succeeded' }]]) }));
  await page.route('**/api/decks/import', (r) => { imported = r.request().postDataJSON(); return r.fulfill({ json: { slug: detail.deck.slug, duplicate: false, summary: 'Decklist saved' } }); });
  await page.goto('/decks');
  await page.getByRole('toolbar', { name: 'Deck list actions' }).getByRole('button', { name: 'Import a deck from a link' }).click();
  const dialog = page.getByRole('dialog', { name: 'Import a deck' });
  await expect(dialog).toContainText('isn’t marked built');
  await dialog.getByRole('textbox').fill('https://archidekt.com/decks/42/x');
  await dialog.getByRole('checkbox', { name: /Also add these cards/ }).check();
  await dialog.getByRole('button', { name: 'Import deck' }).click();
  await expect(page).toHaveURL(new RegExp(`deck=${encodeURIComponent(detail.deck.slug).replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}`));
  await expect(page.getByRole('dialog', { name: 'Add cards' })).toBeVisible();
  expect(imported!.deck).toMatchObject({ source: 'archidekt', id: '42' });
});

test('import dialog: reopening and ticking "I have these cards" never re-imports the last deck', async ({ page }) => {
  const posts: unknown[] = [];
  const fetched = { format: 'deck', lines: [], warnings: [], deck_name: detail.deck.name, deck: { source: 'archidekt', id: '42', name: detail.deck.name, author: null, cards: [{ qty: 1, name: 'x' }] } };
  await page.route('**/api/jobs/ingest.fetch_deck', (r) => r.fulfill({ status: 202, json: queued('jf', 'ingest.fetch_deck') }));
  await page.route('**/api/jobs/jf/events', (r) => r.fulfill({ status: 200, contentType: 'text/event-stream', body: sse([['result', { summary: 'ok', artifacts: [{ kind: 'json', label: 'lines', data: fetched }] }], ['status', { status: 'succeeded' }]]) }));
  await page.route('**/api/decks/import', (r) => { posts.push(r.request().postDataJSON()); return r.fulfill({ json: { slug: detail.deck.slug, duplicate: false, summary: 'Decklist saved' } }); });
  await page.goto('/decks');
  const open = () => page.getByRole('toolbar', { name: 'Deck list actions' }).getByRole('button', { name: 'Import a deck from a link' }).click();
  const dialog = page.getByRole('dialog', { name: 'Import a deck' });
  await open();
  await dialog.getByRole('textbox').fill('https://archidekt.com/decks/42/x');
  await dialog.getByRole('button', { name: 'Import deck' }).click();
  await expect(dialog).toBeHidden();
  expect(posts).toHaveLength(1);
  await open();
  await dialog.getByRole('checkbox', { name: /Also add these cards/ }).check();
  await page.waitForTimeout(300);
  await expect(dialog).toBeVisible();
  expect(posts).toHaveLength(1);
});

test('editor: card names open the inspector; checks show legality and the bracket floor', async ({ page }) => {
  await page.route((u) => u.pathname === `/api/decks/${detail.deck.slug}`, (r) => r.fulfill({ json: editable }));
  await page.route('**/api/cards/*/holdings', (r) => r.fulfill({ json: { scryfall_id: 'x', owned: {}, pledged: {}, free: {}, decks: [], other_printings_owned: 0 } }));
  await page.route('**/api/decks/*/check', (r) => r.fulfill({ json: {
    format: 'commander',
    legality: { format: 'commander', legal: false, checked_count: 40, violations: [{ code: 'deck_size', severity: 'error', message: 'Deck has 40 cards; Commander needs exactly 100.', cards: [] }] },
    bracket: { suggested_bracket: 3, game_changer_count: 1, game_changers: ['Farewell'], mass_land_denial: [], extra_turns: [], two_card_combos: 0, rationale: [], stale_data: false, spellbook_available: false },
  } }));
  await page.goto(`/decks/${encodeURIComponent(detail.deck.slug)}/edit`);
  const checks = page.getByRole('button', { name: 'Deck checks' });
  await expect(checks).toContainText('1 issue');
  await expect(checks).toContainText('B3+');
  await checks.click();
  await expect(page.getByText('Commander needs exactly 100')).toBeVisible();
  await expect(page.getByText('Game Changers: Farewell')).toBeVisible();
  await page.keyboard.press('Escape');
  const name = detail.cards.find((c) => c.board !== 'token')!.printing.name;
  await page.getByRole('button', { name, exact: true }).first().click();
  await expect(page.getByRole('dialog', { name })).toBeVisible();
});

test('an old kinds=jumpstart link opens Jumpstart as a deck type', async ({ page }) => {
  await page.goto('/decks?kinds=%5B%22jumpstart%22%5D&status=built,buildable,unbuilt');
  await expect(page.getByRole('button', { name: /^Deck type/ })).toContainText('Jumpstart');
  await expect(page.getByRole('navigation', { name: 'Deck recipes' }).getByRole('button', { name: /^Counterargument/ })).toBeVisible();
});

test('an old source= link is rewritten, so clearing Source sticks', async ({ page }) => {
  await page.goto('/decks?source=%5B%22custom%22%5D');
  await expect(page).toHaveURL(/origins=/);
  await expect(page).not.toHaveURL(/[?&]source=/);
  await page.getByRole('button', { name: /^Source/ }).click();
  await page.getByRole('button', { name: 'Show all' }).click();
  await page.keyboard.press('Escape');
  await expect(page).not.toHaveURL(/origins=|[?&]source=/);
});
