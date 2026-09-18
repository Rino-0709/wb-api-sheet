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
  assert.equal(
    await page.locator('.nav-list a[href*="tasks"], .nav-list a[href*="subscription"]').count(),
    0,
  );
  await page.locator('[data-action="login-demo"]').click();
  for (const step of ['bot', 'identity', 'success', 'expired', 'renew', 'start']) {
    await page.locator(`dialog [data-action="login-step"][data-value="${step}"]`).click();
    assert.ok((await page.locator('dialog').textContent()).includes('Интерактивный макет'));
  }
  await page.screenshot({ path: 'artifacts/login.png' });
  await page.keyboard.press('Escape');
  const original = await page.locator('.stat').first().textContent();
  await page.selectOption('#cabinet-filter', 'nord');
  await page.waitForURL(/cabinet=nord/);
  assert.notEqual(await page.locator('.stat').first().textContent(), original);
  await page.locator('#period-filter').click();
  await page.locator('[data-date="2026-09-18"]').click();
  assert.ok(await page.locator('[data-range-action="apply"]').isDisabled());
  await page.locator('[data-date="2026-09-12"]').hover();
  assert.equal(await page.locator('.calendar-grid .in-range').count(), 7);
  await page.locator('[data-date="2026-09-12"]').click();
  assert.equal(await page.locator('.calendar-grid .in-range').count(), 7);
  await page.locator('[data-range-action="apply"]').click();
  await page.waitForURL(/from=2026-09-12/);
  const week = await page.locator('.stat').first().textContent();
  await page.locator('#period-filter').click();
  await page.locator('[data-date="2026-09-01"]').click();
  await page.locator('[data-date="2026-09-18"]').click();
  await page.locator('[data-range-action="apply"]').click();
  await page.waitForURL(/from=2026-09-01/);
  assert.notEqual(await page.locator('.stat').first().textContent(), week);
  const beforeCancel = page.url();
  await page.locator('#period-filter').click();
  await page.locator('[data-date="2026-09-05"]').click();
  await page.keyboard.press('Escape');
  assert.equal(page.url(), beforeCancel);
  assert.ok(await page.locator('#period-filter').evaluate((el) => document.activeElement === el));
  await page.locator('#period-filter').click();
  assert.ok(await page.locator('[data-date="2026-09-19"]').isDisabled());
  await page.selectOption('#calendar-month', '2026-08');
  await page.locator('[data-date="2026-09-03"]').click();
  await page.locator('[data-date="2026-08-29"]').click();
  assert.equal(await page.locator('.calendar-grid .in-range').count(), 6);
  await page.screenshot({ path: 'artifacts/calendar.png' });
  await page.locator('[data-range-action="apply"]').click();
  await page.waitForURL(/from=2026-08-29&to=2026-09-03/);
  assert.ok(await page.locator('#period-filter').evaluate((el) => document.activeElement === el));
  await page.reload();
  assert.ok((await page.locator('#period-filter').textContent()).includes('29.08.2026'));
  await go('analytics/products');
  assert.ok((await page.locator('#period-filter').textContent()).includes('03.09.2026'));
  await page.locator('#period-filter').click();
  await page.locator('#range-manual [name="first"]').fill('2026-09-17');
  await page.locator('#range-manual [name="second"]').fill('2026-09-09');
  assert.ok((await page.locator('#range-summary').textContent()).includes('9 дн.'));
  await page.locator('[data-range-action="apply"]').click();
  await page.waitForURL(/from=2026-09-09&to=2026-09-17/);
  await page.locator('#period-filter').click();
  await page.locator('#range-manual [name="first"]').fill('');
  assert.ok(await page.locator('[data-range-action="apply"]').isDisabled());
  await page.locator('[data-range-action="cancel"]').last().click();
  await page.locator('#period-filter').click();
  await page.locator('[data-date="2026-09-09"]').focus();
  await page.keyboard.press('Enter');
  await page.keyboard.press('ArrowLeft');
  await page.keyboard.press('Enter');
  assert.equal(await page.locator('.calendar-grid .in-range').count(), 2);
  await page.locator('[data-range-action="apply"]').click();
  await page.waitForURL(/from=2026-09-08&to=2026-09-09/);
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
  await page.evaluate(() => {
    window.planDOM = {
      view: document.querySelector('#view'),
      table: document.querySelector('.plan-grid table'),
      input: document.querySelector('[data-plan-total="p1"]'),
    };
  });
  await page.locator('[data-plan-total="p1"]').fill('1000');
  await page.locator('[data-plan-total="p1"]').press('Tab');
  assert.equal(
    (await stored()).plans.p1.days.reduce((a, b) => a + b, 0),
    1000,
  );
  await page.locator('[data-plan-day="p1"][data-day="0"]').fill('50');
  await page.locator('[data-plan-day="p1"][data-day="0"]').press('Tab');
  assert.equal((await stored()).plans.p1.total, 1016);
  assert.ok(
    await page.evaluate(
      () =>
        window.planDOM.view === document.querySelector('#view') &&
        window.planDOM.table === document.querySelector('.plan-grid table') &&
        window.planDOM.input === document.querySelector('[data-plan-total="p1"]'),
    ),
  );
  await page.locator('[data-plan-day="p1"][data-day="10"]').fill('67');
  const scrollBefore = await page.locator('.plan-grid').evaluate((el) => el.scrollLeft);
  await page.locator('[data-plan-day="p1"][data-day="10"]').press('Enter');
  assert.equal(await page.locator('.plan-grid').evaluate((el) => el.scrollLeft), scrollBefore);
  assert.ok(
    await page.locator('[data-plan-day="p1"][data-day="10"]').evaluate((el) => document.activeElement === el),
  );
  const validTotal = (await stored()).plans.p1.total;
  await page.locator('[data-plan-day="p1"][data-day="10"]').fill('-1');
  await page.locator('[data-plan-day="p1"][data-day="10"]').press('Enter');
  assert.equal((await stored()).plans.p1.total, validTotal);
  assert.equal(
    await page.locator('[data-plan-day="p1"][data-day="10"]').getAttribute('aria-invalid'),
    'true',
  );
  assert.ok(await page.evaluate(() => window.planDOM.table === document.querySelector('.plan-grid table')));
  await page.locator('[data-plan-day="p1"][data-day="10"]').fill('67');
  await page.locator('[data-plan-day="p1"][data-day="10"]').press('Enter');
  await page.locator('[data-action="publish-plan"]').click();
  await page.locator('[data-confirm="publish-plan"]').click();
  assert.equal((await stored()).plans.p1.status, 'published');
  await go('planning/plans?cabinet=all&from=2026-08-29&to=2026-09-03');
  assert.equal(await page.locator('.plan-grid').count(), 2);
  const augustTotal = page.locator('[data-plan-total="p1"][data-month="2026-08"]');
  await augustTotal.fill('3100');
  await augustTotal.press('Enter');
  assert.equal((await stored()).plans['2026-08:p1'].days.length, 31);
  assert.equal((await stored()).plans.p1.total, validTotal);
  await go('planning/plan-fact');
  assert.ok((await page.locator('#view').textContent()).includes('план и факт за одинаковые дни'));
  await go('planning/plans?cabinet=all&period=month');
  await page.locator('#period-filter').click();
  assert.ok(await page.locator('[data-date="2026-09-30"]').isEnabled());
  await page.keyboard.press('Escape');
  await go('planning/unit');
  const before = await page.locator('#unit-result').textContent();
  await page.locator('#unit-form [name="price"]').fill('9000');
  await page.locator('#unit-form button[type="submit"]').click();
  assert.notEqual(await page.locator('#unit-result').textContent(), before);
  assert.equal(await page.locator('[name="logistics"]').count(), 0);
  const resultText = () => page.locator('#unit-result').textContent();
  const expensive = await resultText();
  await page.selectOption('#unit-form [name="warehouse0"]', 'kazan');
  assert.notEqual(await resultText(), expensive);
  const smallBox = await resultText();
  await page.locator('#unit-form [name="height"]').fill('20');
  await page.locator('#unit-form [name="height"]').press('Tab');
  assert.notEqual(await resultText(), smallBox);
  await page.locator('#unit-form [name="share0"]').fill('50');
  await page.locator('#unit-form [name="share0"]').press('Tab');
  assert.ok((await resultText()).includes('Расчёт недоступен'));
  await page.selectOption('#unit-form [name="warehouse1"]', 'elektrostal');
  await page.locator('#unit-form [name="share1"]').fill('50');
  await page.locator('#unit-form [name="share1"]').press('Tab');
  assert.ok((await resultText()).includes('Платная приёмка'));
  assert.equal(await page.locator('#unit-form .form-error').textContent(), '');
  await page.locator('#unit-form [name="tariffDate"]').fill('2026-09-19');
  await page.locator('#unit-form [name="tariffDate"]').press('Tab');
  assert.ok((await resultText()).includes('Расчёт недоступен'));
  await page.locator('#unit-form [name="tariffDate"]').fill('2026-09-18');
  await page.locator('#unit-form [name="tariffDate"]').press('Tab');
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({ path: 'artifacts/unit.png', fullPage: true });
  await go('analytics/products?cabinet=nord');
  for (const label of [
    'СПП',
    'Выкуп',
    'Заморожено в себестоимости',
    'Заморожено в прибыли',
    'Эквайринг',
    'Платное хранение',
  ])
    assert.ok((await page.locator('#view').textContent()).includes(label), label);
  await page.locator('[data-action="product"][data-id="p1"]').first().click();
  await page.locator('[data-action="drawer-tab"][data-value="Все метрики"]').click();
  await page.locator('dialog .rnp-block summary').first().click();
  assert.ok((await page.locator('dialog').textContent()).includes('Конверсия в корзину'));
  await page.screenshot({ path: 'artifacts/rnp.png' });
  await page.keyboard.press('Escape');
  await go('planning/scenarios');
  assert.equal(await page.locator('[data-action="scenario"]').count(), 0);
  assert.ok(!new URL(page.url()).hash.includes('/scenarios'));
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
  await go('finance/reconciliation?cabinet=all&from=2026-08-01&to=2026-08-31');
  await page.locator('[data-action="close-period"]').click();
  await page.locator('[data-confirm="close-period"]').click();
  assert.equal((await stored()).settings.closedMonths['2026-08'], true);
  await go('finance/reconciliation?cabinet=all&from=2026-08-02&to=2026-08-31');
  assert.equal(await page.locator('[data-action="close-period"]').count(), 0);
  await go('overview?cabinet=all&period=month');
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
  await go('analytics/heatmap?cabinet=forma');
  assert.equal(await page.locator('#period-filter').count(), 0);
  assert.deepEqual(await page.locator('#heat-filters [name="brand"] option').allTextContents(), [
    'Все',
    'FORMA',
    'FORMA HOME',
  ]);
  assert.equal(await page.locator('#heat-filters [name="sku"] option').count(), 7);
  const heatOrders = await page.locator('.heatmap').getAttribute('data-orders');
  await page.selectOption('#heat-filters [name="brand"]', 'FORMA HOME');
  await page.selectOption('#heat-filters [name="category"]', 'Декор');
  assert.equal(await page.locator('#heat-filters [name="sku"] option').count(), 3);
  await page.selectOption('#heat-filters [name="sku"]', 'p8');
  await page.locator('#heat-filters [data-action="date-range"]').click();
  await page.locator('[data-date="2026-09-18"]').click();
  await page.locator('[data-date="2026-09-18"]').click();
  assert.equal(await page.locator('.calendar-grid .in-range').count(), 1);
  await page.locator('[data-range-action="apply"]').click();
  await page.waitForURL(/sku=p8/);
  assert.equal(await page.locator('.heatmap').getAttribute('data-products'), '1');
  assert.notEqual(await page.locator('.heatmap').getAttribute('data-orders'), heatOrders);
  assert.equal(await page.locator('.heat-cell').filter({ hasText: '—' }).count(), 144);
  await page.reload();
  assert.equal(await page.locator('#heat-filters [name="sku"]').inputValue(), 'p8');
  assert.ok(
    (await page.locator('#heat-filters [data-action="date-range"]').textContent()).includes('18.09.2026'),
  );
  await page.selectOption('#cabinet-filter', 'nord');
  await page.waitForURL(/cabinet=nord/);
  assert.equal(await page.locator('#heat-filters [name="brand"]').inputValue(), '');
  assert.equal(await page.locator('#heat-filters [name="sku"]').inputValue(), '');
  assert.ok(!(await page.locator('#heat-filters').textContent()).includes('FORMA'));
  await page.locator('[data-action="heat-reset"]').click();
  await page.waitForURL(/from=2026-09-01/);
  await page.screenshot({ path: 'artifacts/heatmap.png', fullPage: true });
  await go('analytics/heatmap?cabinet=forma&brand=FORMA+HOME&category=' + encodeURIComponent('Посуда'));
  await page.locator('#view .empty').waitFor();
  assert.equal(await page.locator('.heat-cell').count(), 0);
  await page.locator('[data-action="heat-reset"]').click();
  await page.locator('.heat-cell').first().waitFor();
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
  await mobile.goto(`${base}/#planning/unit?cabinet=forma`);
  await mobile.locator('#unit-form').waitFor();
  await mobile.selectOption('#unit-form [name="warehouse0"]', 'kazan');
  assert.equal(await mobile.locator('#unit-form .form-error').textContent(), '');
  assert.ok((await mobile.locator('#unit-result').textContent()).includes('0,13'));
  await mobile.screenshot({ path: 'artifacts/unit-mobile.png', fullPage: true });
  await mobile.goto(`${base}/#analytics/heatmap?cabinet=forma`);
  await mobile.locator('#heat-filters').waitFor();
  await mobile.screenshot({ path: 'artifacts/heatmap-mobile.png', fullPage: true });
  await mobile.locator('[data-action="login-demo"]').click();
  await mobile.locator('dialog [data-value="bot"]').click();
  assert.ok(await mobile.evaluate(() => document.querySelector('dialog').scrollWidth <= innerWidth));
  await mobile.screenshot({ path: 'artifacts/login-mobile.png' });
  await mobile.keyboard.press('Escape');
  await mobile.locator('[data-action="date-range"]').click();
  await mobile.selectOption('#calendar-month', '2026-08');
  await mobile.locator('[data-date="2026-08-31"]').click();
  await mobile.locator('[data-date="2026-09-02"]').click();
  assert.equal(await mobile.locator('.calendar-grid .in-range').count(), 3);
  assert.ok(await mobile.evaluate(() => document.querySelector('#range-dialog').scrollWidth <= innerWidth));
  await mobile.screenshot({ path: 'artifacts/calendar-mobile.png' });
  await mobile.locator('[data-range-action="apply"]').click();
  await mobile.waitForURL(/from=2026-08-31&to=2026-09-02/);
  await go('settings/preferences');
  await page.locator('[data-action="reset"]').click();
  await page.locator('[data-confirm="reset"]').click();
  await page.waitForURL(/overview/);
  assert.equal((await stored()).products[0].cost, 1120);
  assert.deepEqual(remote, []);
  assert.deepEqual(errors, []);
  console.log(
    `PASS: ${visited} desktop + ${visited} mobile screens, full RNP, warehouse/dimensions/allocation/tariff unit calculations, calendar, stable planning DOM/focus/scroll, finance, heatmap, login, persistence, CSV and reset. No external requests or browser errors.`,
  );
} finally {
  if (browser) await browser.close();
  server.kill();
}
