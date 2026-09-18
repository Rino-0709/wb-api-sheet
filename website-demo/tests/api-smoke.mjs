import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdir } from 'node:fs/promises';

const port = Number(process.env.API_TEST_PORT || 4196);
const base = `http://127.0.0.1:${port}`;
const server = spawn(process.execPath, ['server.mjs'], {
  cwd: new URL('..', import.meta.url),
  env: { ...process.env, DEMO_PORT: String(port) },
  windowsHide: true,
  stdio: 'pipe',
});
let browser;
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
try {
  for (let i = 0; i < 50; i++) {
    try {
      if ((await fetch(base)).ok) break;
    } catch {}
    await sleep(100);
  }
  browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL || 'msedge', headless: true });
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  const page = await context.newPage();
  const errors = [],
    requests = [],
    assets = [];
  page.on('pageerror', (e) => errors.push(e.message));
  page.on('request', (r) => assets.push(new URL(r.url()).pathname));
  let loggedIn = false,
    subscribed = true,
    reportStatus = 200,
    logoutFails = false;
  let challengeStatus = 'approved',
    delayReport = false,
    pollCount = 0;
  const user = { id: 'user_test', display_name: 'Тестовый владелец API', telegram_id: '123456789' };
  const session = { user, expires_at: '2099-01-01T00:00:00Z', organization_ids: ['org_first', 'org_second'] };
  const orgs = session.organization_ids.map((id) => ({
    id,
    version: 1,
    name: id === 'org_first' ? 'Первая организация API' : 'Вторая организация API',
    timezone: 'Europe/Moscow',
    currency: 'RUB',
    permissions: [{ code: 'analytics.read', cabinet_ids: [id + '_cabinet'] }],
  }));
  const challenge = (status) => ({
    id: 'challenge_test',
    status,
    bot_url: 'https://t.me/example_bot?start=test',
    comparison_code: '123456',
    expires_at: '2099-01-01T00:00:00Z',
    user: status === 'approved' ? user : null,
  });
  await context.route('**/api/web/v1/**', async (route) => {
    const request = route.request(),
      url = new URL(request.url()),
      path = url.pathname.replace('/api/web/v1', '');
    const body = request.postDataJSON();
    requests.push({ path, body, headers: request.headers() });
    const send = (data, status = 200) =>
      route.fulfill({
        status,
        contentType: 'application/json',
        body: JSON.stringify({ data, meta: { request_id: 'req_test', next_cursor: null } }),
      });
    const fail = (status, code) =>
      route.fulfill({
        status,
        contentType: 'application/json',
        body: JSON.stringify({
          error: {
            code,
            message: 'Тестовая ошибка API',
            request_id: 'req_error',
            retryable: false,
            field_errors: [],
          },
        }),
      });
    if (path === '/auth/csrf')
      return send({ csrf_token: 'x'.repeat(32), expires_at: '2099-01-01T00:00:00Z' });
    if (path === '/auth/me') return loggedIn ? send(session) : fail(401, 'AUTH_REQUIRED');
    if (path === '/auth/telegram/challenges') return send(challenge('pending'), 201);
    if (path === '/auth/telegram/challenges/challenge_test') {
      pollCount++;
      return send(challenge(challengeStatus));
    }
    if (path === '/auth/telegram/exchange') {
      loggedIn = true;
      return send(session);
    }
    if (path === '/auth/logout') {
      if (logoutFails) return fail(503, 'SERVICE_UNAVAILABLE');
      loggedIn = false;
      return route.fulfill({ status: 204 });
    }
    if (path === '/organizations') return send({ items: orgs });
    if (path.endsWith('/entitlements'))
      return send({
        products: subscribed ? ['web'] : ['sheets'],
        features: [],
        cabinet_limit: 2,
        seat_limit: 3,
        ai_budget_remaining: '0',
        web_state: subscribed ? 'active' : 'expired',
      });
    if (path.endsWith('/capabilities'))
      return send({ items: [{ module: 'analytics', status: 'available', required_feature: null }] });
    const org = path.split('/')[2];
    if (path.endsWith('/cabinets'))
      return send({
        items: [
          {
            id: org + '_cabinet',
            version: 1,
            name: 'Кабинет ' + org,
            status: 'ready',
            marketplace: 'wb',
            seller_sid: null,
            coverage: [],
            spreadsheet_connected: true,
          },
        ],
      });
    if (path.endsWith('/metrics'))
      return send({
        items: Array.from({ length: 95 }, (_, i) => ({
          code: `metric_${i}`,
          name: `Показатель ${i}`,
          required_permission: 'analytics.read',
          unit: 'rub',
          formula: 'server',
          aggregation: 'sum',
          required_datasets: [],
          calculation_version: 'calc_test',
        })),
      });
    if (path.includes('/reports/')) {
      if (reportStatus !== 200)
        return fail(reportStatus, reportStatus === 401 ? 'AUTH_REQUIRED' : 'UPSTREAM_ERROR');
      const capturedOrg = org;
      if (delayReport) await sleep(650);
      const metrics = (body.metrics || ['orders_amount', 'buyouts_amount']).map((code, i) => ({
        code,
        value: i === 1 ? null : '12345.67',
        unit: 'rub',
        status: i === 1 ? 'missing' : 'ok',
        comparison_value: null,
        delta: null,
        delta_ratio: null,
        evidence_id: null,
      }));
      return send({
        totals: metrics,
        rows: [
          {
            entity_id: null,
            label: body.cursor ? 'Вторая страница' : capturedOrg,
            date: body.date_from,
            metrics,
          },
        ],
        meta: {
          request_id: 'req_test',
          report_id: 'report_test',
          data_version: 'snapshot_test',
          calculation_version: 'calc_test',
          as_of: '2026-09-19T08:00:00Z',
          timezone: 'Europe/Moscow',
          coverage: [],
          warnings: ['Проверка неполных источников'],
          next_cursor: body.cursor ? null : 'cursor_test',
        },
      });
    }
    return fail(503, 'FEATURE_NOT_READY');
  });
  await page.goto(base + '/api.html');
  await page.getByRole('button', { name: 'Войти через Telegram', exact: true }).click();
  await page.locator('.api-code').waitFor();
  assert.equal(await page.locator('.api-code').textContent(), '123456');
  assert.equal(
    await page.getByRole('link', { name: 'Открыть бота' }).getAttribute('href'),
    'https://t.me/example_bot?start=test',
  );
  assert.equal(requests.filter((r) => r.path.endsWith('/exchange')).length, 0);
  await page.getByRole('button', { name: 'Да, войти в кабинет' }).waitFor();
  assert.equal(
    requests.filter((r) => r.path.endsWith('/exchange')).length,
    0,
    'explicit identity confirmation required',
  );
  await page.getByRole('button', { name: 'Да, войти в кабинет' }).click();
  await page.locator('.api-table').waitFor();
  assert.ok((await page.locator('#api-view').textContent()).includes('12 345,67 ₽'));
  assert.ok((await page.locator('#api-view').textContent()).includes('Нет значения'));
  assert.equal(
    requests.find((r) => r.path.endsWith('/exchange')).body.expected_telegram_id,
    user.telegram_id,
  );
  assert.ok(requests.find((r) => r.path.endsWith('/exchange')).headers['idempotency-key']);
  assert.ok(requests.find((r) => r.path.endsWith('/reports/overview')).headers['x-csrf-token']);
  assert.equal(
    requests.find((r) => r.path.endsWith('/reports/overview')).headers['idempotency-key'],
    undefined,
  );
  assert.equal(await page.evaluate(() => localStorage.length + sessionStorage.length), 0);
  assert.equal(
    assets.some((p) => ['/model.js', '/app.js', '/views.js', '/unit.js', '/rnp.js'].includes(p)),
    false,
    'API bundle must not import demo data',
  );
  await page.getByRole('button', { name: 'Следующая страница' }).click();
  await page.getByRole('cell', { name: 'Вторая страница', exact: true }).first().waitFor();
  assert.equal(requests.at(-1).body.data_version, 'snapshot_test');
  assert.equal(requests.at(-1).body.cursor, 'cursor_test');
  await page.goto(base + '/api.html#analytics/products');
  await page.locator('#api-metric-block').waitFor();
  await page.locator('.api-table').waitFor();
  await page.selectOption('#api-metric-block', '2');
  await page.getByRole('cell', { name: 'Показатель 94', exact: true }).waitFor();
  assert.equal(requests.at(-1).body.metrics.length, 15);
  assert.equal(requests.at(-1).body.data_version, 'snapshot_test');
  assert.equal(await page.locator('#api-metric-block option').count(), 3, 'all 95 metrics accessible');
  await page.getByRole('button', { name: /\d{2}\.\d{2}\.\d{4}/ }).click();
  await page.locator('#range-dialog').waitFor();
  assert.ok(!(await page.locator('.calendar-limits').textContent()).includes('демо'));
  await page.keyboard.press('Escape');
  await mkdir('artifacts', { recursive: true });
  await page.screenshot({ path: 'artifacts/api-report.png', fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
  await page.screenshot({ path: 'artifacts/api-mobile.png', fullPage: true });
  await page.setViewportSize({ width: 1440, height: 1000 });

  delayReport = true;
  await page.getByRole('button', { name: 'Обновить', exact: true }).click();
  await page.selectOption('#api-organization', 'org_second');
  await page.getByRole('cell', { name: 'org_second', exact: true }).first().waitFor();
  await sleep(700);
  assert.equal(
    await page.getByRole('cell', { name: 'org_first', exact: true }).count(),
    0,
    'late response from previous organization is discarded',
  );
  delayReport = false;
  reportStatus = 502;
  await page.getByRole('button', { name: 'Обновить', exact: true }).click();
  await page.getByRole('alert').waitFor();
  assert.ok((await page.getByRole('alert').textContent()).includes('req_error'));
  assert.equal(await page.locator('.api-table').count(), 0);
  reportStatus = 200;
  await page.getByRole('button', { name: 'Повторить', exact: true }).click();
  await page.locator('.api-table').waitFor();

  subscribed = false;
  await page.reload();
  await page.getByRole('heading', { name: 'Доступ к сайту не активен' }).waitFor();
  assert.equal(await page.locator('.api-table').count(), 0);
  subscribed = true;
  await page.getByRole('button', { name: 'Проверить после оплаты' }).click();
  await page.locator('.api-table').waitFor();
  reportStatus = 401;
  await page.getByRole('button', { name: 'Обновить', exact: true }).click();
  await page.getByRole('button', { name: 'Войти через Telegram', exact: true }).waitFor();
  assert.equal(await page.locator('.api-shell').count(), 0);
  reportStatus = 200;
  await page.reload();
  await page.locator('.api-table').waitFor();
  logoutFails = true;
  await page.getByRole('button', { name: 'Выйти', exact: true }).click();
  await page.getByRole('alert').waitFor();
  const logoutKey = requests.at(-1).headers['idempotency-key'];
  logoutFails = false;
  await page.getByRole('button', { name: 'Повторить', exact: true }).click();
  await page.getByRole('button', { name: 'Войти через Telegram', exact: true }).waitFor();
  assert.equal(requests.at(-1).headers['idempotency-key'], logoutKey);

  challengeStatus = 'expired';
  await page.getByRole('button', { name: 'Войти через Telegram', exact: true }).click();
  await page.getByRole('button', { name: 'Новый запрос', exact: true }).waitFor();
  challengeStatus = 'pending';
  await page.getByRole('button', { name: 'Новый запрос', exact: true }).click();
  await page.locator('.api-code').waitFor();
  await page.getByRole('button', { name: 'Отменить', exact: true }).click();
  const before = pollCount;
  await sleep(2800);
  assert.equal(pollCount, before, 'cancel stops polling');
  await page.screenshot({ path: 'artifacts/api-login.png', fullPage: true });
  assert.deepEqual(errors, []);
  await context.close();
  const offline = await browser.newPage();
  await offline.goto(base + '/api.html');
  await offline.getByRole('alert').waitFor();
  assert.ok((await offline.getByRole('alert').textContent()).includes('API не подключён'));
  assert.equal(await offline.locator('.api-table').count(), 0);
  console.log(
    'API browser checks passed: Telegram confirmation, session, logout retry, CSRF, 95 metrics, snapshot pagination, calendar, responsive layout, stale-request isolation, errors, subscription, expiry, cancellation, demo isolation, disconnected API.',
  );
} finally {
  await browser?.close();
  server.kill();
}
