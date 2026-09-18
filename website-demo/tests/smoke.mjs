import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdir } from 'node:fs/promises';
import { SECTIONS } from '../public/views.js';
import { STORAGE_KEY } from '../public/model.js';

const port = Number(process.env.TEST_PORT || 4195),
  base = `http://127.0.0.1:${port}`;
const server = spawn(process.execPath, ['server.mjs'], {
  cwd: new URL('..', import.meta.url),
  env: { ...process.env, DEMO_PORT: String(port) },
  windowsHide: true,
  stdio: 'pipe',
});
let browser;
try {
  for (let i = 0; i < 50; i++) {
    try {
      if ((await fetch(base)).ok) break;
    } catch {}
    await new Promise((r) => setTimeout(r, 150));
  }
  browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL || 'msedge', headless: true });
  const context = await browser.newContext({
    viewport: { width: 1440, height: 1000 },
    reducedMotion: 'reduce',
  });
  const page = await context.newPage();
  const errors = [],
    remote = [];
  page.on('pageerror', (e) => {
    errors.push(e.message);
    console.error('Browser error:', e.message);
  });
  page.on('request', (r) => {
    if (!r.url().startsWith(base) && !r.url().startsWith('data:')) remote.push(r.url());
  });
  await page.goto(base);
  await page.locator('h1').waitFor();
  await mkdir('artifacts', { recursive: true });
  await page.screenshot({ path: 'artifacts/desktop.png', fullPage: true });
  const go = async (route) => {
    await page.goto(`${base}/#${route}`);
    await page.locator('#view').waitFor();
  };
  const stored = () => page.evaluate((key) => JSON.parse(localStorage.getItem(key)), STORAGE_KEY);
  let visited = 0;
  for (const s of SECTIONS)
    for (const [tab] of s.tabs.length ? s.tabs : [['']]) {
      await go(`${s.id}${tab ? '/' + tab : ''}`);
      assert.equal(await page.locator('h1').textContent(), s.title);
      assert.ok((await page.locator('#view').textContent()).length > 30);
      assert.ok(
        await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
        `${s.id}/${tab}: page overflow`,
      );
      visited++;
    }
  await go('overview');
  const original = await page.locator('.stat').first().textContent();
  await page.selectOption('#cabinet-filter', 'nord');
  await page.waitForURL(/cabinet=nord/);
  assert.notEqual(await page.locator('.stat').first().textContent(), original);
  await page.selectOption('#period-filter', 'week');
  await page.waitForURL(/period=week/);
  const week = await page.locator('.stat').first().textContent();
  await page.selectOption('#period-filter', 'month');
  await page.waitForURL(/period=month/);
  assert.notEqual(await page.locator('.stat').first().textContent(), week);
  await go('products/costs?cabinet=all&period=month');
  await page.locator('[data-cost="p1"]').fill('1234');
  await page.locator('[data-cost="p1"]').press('Tab');
  assert.equal((await stored()).products[0].cost, 1234);
  await page.reload();
  assert.equal(await page.locator('[data-cost="p1"]').inputValue(), '1234');
  await page.locator('[data-action="product"][data-id="p1"]').click();
  for (const name of ['Динамика', 'Реклама', 'Остатки', 'Экономика', 'План', 'События']) {
    await page.locator(`[data-action="drawer-tab"][data-value="${name}"]`).click();
    assert.ok(await page.locator('dialog').isVisible());
  }
  await page.locator('dialog textarea[name="text"]').fill('<img src=x onerror=alert(1)>');
  await page.locator('dialog button[type="submit"]').click();
  assert.equal(await page.locator('dialog img').count(), 0);
  assert.ok((await page.locator('dialog').textContent()).includes('<img src=x'));
  await page.keyboard.press('Escape');
  await go('planning/plans');
  await page.locator('[data-plan-total="p1"]').fill('1000');
  await page.locator('[data-plan-total="p1"]').press('Tab');
  assert.equal(
    (await stored()).plans.p1.days.reduce((a, b) => a + b, 0),
    1000,
  );
  await page.locator('[data-plan-day="p1"][data-day="0"]').fill('50');
  await page.locator('[data-plan-day="p1"][data-day="0"]').press('Tab');
  assert.equal((await stored()).plans.p1.total, 1016);
  await page.locator('[data-action="publish-plan"]').click();
  await page.locator('[data-confirm="publish-plan"]').click();
  assert.equal((await stored()).plans.p1.status, 'published');
  await go('planning/unit');
  const before = await page.locator('#unit-result').textContent();
  await page.locator('#unit-form [name="price"]').fill('9000');
  await page.locator('#unit-form button[type="submit"]').click();
  assert.notEqual(await page.locator('#unit-result').textContent(), before);
  await go('finance/operations');
  await page.locator('[data-action="add-operation"]').first().click();
  await page.locator('dialog [name="amount"]').fill('7777');
  await page.locator('dialog [name="note"]').fill('E2E cash example');
  await page.locator('dialog button[type="submit"]').click();
  let operation = (await stored()).operations.find((o) => o.note === 'E2E cash example');
  assert.equal(operation.status, 'draft');
  await page.locator(`[data-action="post-operation"][data-id="${operation.id}"]`).click();
  await page.locator('[data-confirm="post-operation"]').click();
  assert.equal((await stored()).operations.find((o) => o.id === operation.id).status, 'posted');
  await page.locator(`[data-action="reverse-operation"][data-id="${operation.id}"]`).click();
  await page.locator('[data-confirm="reverse-operation"]').click();
  assert.equal((await stored()).operations.find((o) => o.id === operation.id).status, 'reversed');
  await go('tasks/board');
  await page.locator('[data-action="add-task"]').click();
  await page.locator('dialog [name="title"]').fill('Check demo flow');
  await page.locator('dialog button[type="submit"]').click();
  const task = (await stored()).tasks.find((t) => t.title === 'Check demo flow');
  await page.locator(`[data-action="task-next"][data-id="${task.id}"]`).click();
  assert.equal((await stored()).tasks.find((t) => t.id === task.id).status, 'progress');
  await go('stocks/recommendations');
  await page.locator('[data-action="add-supply"]').first().click();
  await page.locator('dialog button[type="submit"]').click();
  await page.waitForURL(/stocks\/supplies/);
  assert.equal((await stored()).supplies.length, 2);
  await go('ai/questions');
  await page.locator('[data-action="prompt"]').first().click();
  assert.ok((await page.locator('#ai-answer').textContent()).includes('не GigaChat'));
  assert.equal((await stored()).aiHistory.length, 1);
  await go('analytics/products');
  const download = page.waitForEvent('download');
  await page.locator('[data-action="export"]').click();
  assert.ok((await download).suggestedFilename().endsWith('.csv'));
  await go('products/catalog');
  await page.locator('#global-search').fill('несуществующий-товар');
  await page.locator('#global-search').press('Enter');
  await page.waitForURL(/q=/);
  await page.locator('#view .empty').waitFor();
  assert.equal(await page.locator('#view tbody tr').count(), 0);
  await page.locator('[data-action="clear-search"]').click();
  await page.waitForURL((url) => !url.hash.includes('q='));
  await page.locator('#view tbody tr').first().waitFor();
  assert.equal(await page.locator('#view tbody tr').count(), 12);
  const mobile = await context.newPage();
  await mobile.setViewportSize({ width: 390, height: 844 });
  mobile.on('pageerror', (e) => errors.push(e.message));
  await mobile.goto(base);
  await mobile.locator('h1').waitFor();
  await mobile.screenshot({ path: 'artifacts/mobile.png', fullPage: true });
  for (const s of SECTIONS)
    for (const [tab] of s.tabs.length ? s.tabs : [['']]) {
      await mobile.goto(`${base}/#${s.id}${tab ? '/' + tab : ''}`);
      await mobile.locator('#view').waitFor();
      assert.ok(
        await mobile.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1),
        `mobile ${s.id}/${tab}: overflow`,
      );
    }
  await mobile.locator('[data-action="menu"]').click();
  assert.ok(await mobile.locator('.sidebar.open').isVisible());
  await mobile.locator('.sidebar [href*="finance"]').click();
  assert.equal(await mobile.locator('.sidebar.open').count(), 0);
  await go('settings/preferences');
  await page.locator('[data-action="reset"]').click();
  await page.locator('[data-confirm="reset"]').click();
  await page.waitForURL(/overview/);
  assert.equal((await stored()).products[0].cost, 1120);
  assert.deepEqual(remote, []);
  assert.deepEqual(errors, []);
  console.log(
    `PASS: ${visited} desktop + ${visited} mobile screens, filters, persistence, edits, plans, unit calculator, finance, tasks, supplies, AI mock, CSV, XSS escaping, reset. No external requests or browser errors.`,
  );
} finally {
  if (browser) await browser.close();
  server.kill();
}
