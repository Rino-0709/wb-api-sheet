import test from 'node:test';
import assert from 'node:assert/strict';
import { ApiClient, telegramLink } from '../public/api-client.js';
import { metricValue, moduleAvailable, permitted, reportData } from '../public/api-reports.js';
import { calendarPeriod } from '../public/dates.js';

const response = (data, status = 200, headers = {}) =>
  new Response(JSON.stringify({ data, meta: { request_id: 'req_test' } }), {
    status,
    headers: { 'Content-Type': 'application/json', ...headers },
  });
const csrf = { csrf_token: 'x'.repeat(32), expires_at: '2099-01-01T00:00:00Z' };

test('mutations use cookie session, CSRF and stable idempotency, preserving the original body', async () => {
  const calls = [];
  const api = new ApiClient({
    fetcher: async (url, options) => {
      calls.push({ url, ...options });
      return response(url.endsWith('/csrf') ? csrf : { saved: true });
    },
  });
  const body = { item: 1 };
  const save = api.mutation('/test', body, { etag: '"v7"' });
  body.item = 2;
  await save();
  await save();
  assert.equal(calls.length, 3);
  const [first, retry] = calls.slice(1);
  assert.equal(first.headers['Idempotency-Key'], retry.headers['Idempotency-Key']);
  assert.equal(first.headers['If-Match'], '"v7"');
  assert.equal(first.headers['X-CSRF-Token'], csrf.csrf_token);
  assert.equal(first.body, '{"item":1}');
  assert.equal(first.credentials, 'same-origin');
  assert.equal(first.redirect, 'error');
  await api.mutation('/test', { item: 3 }, { method: 'PATCH', etag: '"v8"' })();
  assert.equal(calls.at(-1).method, 'PATCH');
  assert.notEqual(calls.at(-1).headers['Idempotency-Key'], first.headers['Idempotency-Key']);
});

test('report POST uses CSRF but does not get a mutation key', async () => {
  const calls = [];
  const api = new ApiClient({
    fetcher: async (url, options) => {
      calls.push(options);
      return response(url.endsWith('/csrf') ? csrf : {});
    },
  });
  await api.request('/reports/test', { method: 'POST', body: {} });
  assert.ok(calls[1].headers['X-CSRF-Token']);
  assert.equal(calls[1].headers['Idempotency-Key'], undefined);
});

test('structured error metadata is preserved, no automatic retries', async () => {
  let calls = 0;
  const api = new ApiClient({
    fetcher: async () => {
      calls++;
      return new Response(
        JSON.stringify({
          error: {
            code: 'ETAG_MISMATCH',
            message: 'Conflict',
            request_id: 'req_conflict',
            current_version: 8,
            field_errors: [{ pointer: '/value', message: 'changed' }],
          },
        }),
        { status: 412, headers: { 'Content-Type': 'application/json', 'Retry-After': '10' } },
      );
    },
  });
  await assert.rejects(
    api.request('/test'),
    (e) =>
      e.status === 412 &&
      e.requestId === 'req_conflict' &&
      e.currentVersion === 8 &&
      e.retryAfter === '10' &&
      e.fieldErrors.length === 1,
  );
  assert.equal(calls, 1);
});

test('HTML success and malformed JSON are not accepted as data', async () => {
  const api = new ApiClient({
    fetcher: async () => new Response('<html>login</html>', { headers: { 'Content-Type': 'text/html' } }),
  });
  await assert.rejects(api.request('/test'), { code: 'INVALID_RESPONSE' });
});

test('401 clears CSRF and aborted/timeout requests do not retry', async () => {
  const api = new ApiClient({ fetcher: async () => response(null, 401) });
  api.csrf = csrf;
  await assert.rejects(api.request('/test'), { status: 401 });
  assert.equal(api.csrf, null);
  let calls = 0;
  const slow = new ApiClient({
    timeout: 5,
    fetcher: (_url, { signal }) =>
      new Promise((_resolve, reject) => {
        calls++;
        signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')));
      }),
  });
  await assert.rejects(slow.request('/test'), { code: 'TIMEOUT' });
  const controller = new AbortController();
  controller.abort();
  await assert.rejects(slow.request('/test', { signal: controller.signal }), { name: 'AbortError' });
  assert.equal(calls, 1);
});

test('transport rejects external paths; login only links to HTTPS Telegram', async () => {
  const api = new ApiClient();
  for (const path of ['https://evil.example', '//evil.example', '/../../test'])
    await assert.rejects(api.request(path));
  for (const link of [
    'javascript:alert(1)',
    'https://t.me.evil.example/bot',
    'http://t.me/bot',
    'https://u@t.me/bot',
    'https://t.me:8443/bot',
  ])
    assert.equal(telegramLink(link), null);
  assert.equal(telegramLink('https://t.me/example_bot?start=hello'), 'https://t.me/example_bot?start=hello');
});

test('empty cabinet permission is not a wildcard; features fail closed', () => {
  const org = { permissions: [{ code: 'analytics.read', cabinet_ids: [] }] };
  assert.equal(permitted(org, 'analytics.read', ['cabinet_test']), false);
  const caps = [{ module: 'analytics', status: 'available', required_feature: 'rnp' }];
  assert.equal(moduleAvailable(caps, { features: [] }, 'analytics'), false);
  assert.equal(moduleAvailable(caps, { features: ['rnp'] }, 'analytics'), true);
});

test('server metric zero, missing, percent and large decimals remain distinct', () => {
  assert.equal(metricValue({ value: '0', unit: 'rub', status: 'ok' }), '0 ₽');
  assert.equal(metricValue({ value: null, unit: 'rub', status: 'missing' }), 'Нет значения');
  assert.equal(metricValue({ value: '10', unit: 'rub', status: 'restricted' }), 'Нет значения');
  assert.equal(metricValue({ value: '0.185', unit: 'ratio', status: 'ok' }), '18,5%');
  assert.equal(
    metricValue({ value: '9007199254740993.25', unit: 'rub', status: 'ok' }),
    '9 007 199 254 740 993,25 ₽',
  );
  assert.throws(() => reportData({ rows: [], totals: [] }), { code: 'INVALID_RESPONSE' });
});

test('shared calendar is independent of fixed demo dates and orders both endpoints', () => {
  assert.deepEqual(calendarPeriod({ from: '2027-02-03', to: '2027-01-31' }, '2000-01-01', '2028-01-01'), {
    from: '2027-01-31',
    to: '2027-02-03',
    days: 4,
    label: '31.01.2027 – 03.02.2027',
  });
});
