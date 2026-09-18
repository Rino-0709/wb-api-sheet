const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');
const source = fs.readFileSync(path.join(__dirname, '../google_apps_script/manual_storage_sync.gs'), 'utf8');

function setup({rows = 1, firstCol = 10, lastCol = 45, fail = false, busy = false, invalid = false, duplicate = false} = {}) {
  const calls = {reads: 0, writes: [], requests: [], refresh: [], toast: [], releases: 0};
  const values = Array.from({length: rows}, () => {
    const r = Array(37).fill('');
    r[0] = 999; r[1] = 2; r[2] = 3; r[32] = 123; r[34] = 0.8; r[35] = 0; r[36] = 620;
    return r;
  });
  if (invalid) values[rows - 1][36] = 'bad';
  const sheet = {
    getName: () => vm.runInContext('PLANNING_SHEET', ctx),
    getRange: (row, col, count, width) => ({
      getDisplayValues: () => {calls.reads++; return values.map((_, i) => ['', 'vendor' + (duplicate ? 0 : i), '00' + (duplicate ? 0 : i)]);},
      getFormulas: () => {calls.reads++; return values.map(() => ['=IMAGE("https://x/catalog/1/images/1.jpg")']);},
      getValues: () => {calls.reads++; return values.map(r => r.slice());},
      setValues: data => calls.writes.push({row, col, width, data: JSON.parse(JSON.stringify(data))}),
      setFormulas: () => calls.writes.push({col, formulas: true}),
    }),
  };
  const range = {getRow: () => 7, getLastRow: () => 6 + rows, getColumn: () => firstCol,
    getLastColumn: () => lastCol, getSheet: () => sheet, getA1Notation: () => 'test'};
  const ss = {getId: () => 'sheet', getActiveRange: () => range, toast: text => calls.toast.push(text)};
  const lock = {tryLock: () => !busy, releaseLock: () => calls.releases++};
  const ctx = vm.createContext({SpreadsheetApp: {getActiveSpreadsheet: () => ss, flush() {}},
    LockService: {getDocumentLock: () => lock},
    PropertiesService: {getScriptProperties: () => ({setProperty() {}})}});
  vm.runInContext(source, ctx);
  ctx.getApiConfig_ = () => ({baseUrl: 'unused', apiKey: 'unused'});
  ctx.parsePlanningSelectorDate_ = () => new Date(2026, 1, 1);
  ctx.toDateKey_ = () => '2026-02-01';
  ctx.postJsonApi_ = (url, payload, held) => {
    calls.requests.push({url, payload: JSON.parse(JSON.stringify(payload)), held});
    if (fail) throw new Error('HTTP 429');
    return {saved: true, saved_count: payload.items.length};
  };
  ctx.refreshPlanFactFromApi_ = () => calls.refresh.push('plan_fact');
  ctx.refreshClusterSheetFromApi_ = () => calls.refresh.push('cluster');
  return {ctx, range, values, calls, run: () => ctx.onEditInstallable({range})};
}

test('mixed paste saves all days and metrics in one request and keeps explicit days', () => {
  const x = setup({rows: 4, firstCol: 9}); x.run();
  assert.equal(x.calls.requests.length, 1);
  const {payload, held} = x.calls.requests[0];
  assert.equal(held, true);
  assert.equal(payload.items.length, 4 * 36);
  assert.equal(payload.items.find(i => i.field_key === 'month_plan_qty').value, 5);
  assert.equal(payload.items.find(i => i.field_key === 'day_01').value, 2);
  assert.equal(payload.items.find(i => i.field_key === 'internal_ads').value, 0);
  assert.equal(payload.items.find(i => i.field_key === 'external_ads').value, 620);
  assert.equal(payload.items.some(i => i.field_key === 'cost'), false);
  assert.equal(x.calls.reads, 3);
  assert.equal(x.calls.writes[0].width, 1);
  assert.deepEqual(x.calls.refresh, ['plan_fact', 'cluster']);
  assert.equal(x.calls.releases, 1);
});

test('month-only edit distributes February and clears nonexistent days', () => {
  const x = setup({firstCol: 9, lastCol: 9}); x.values[0][0] = 30; x.run();
  const items = x.calls.requests[0].payload.items;
  assert.equal(items.length, 32);
  assert.equal(items.find(i => i.field_key === 'day_01').value, 2);
  assert.equal(items.find(i => i.field_key === 'day_28').value, 1);
  assert.equal(items.find(i => i.field_key === 'day_29').value, '');
  assert.equal(x.calls.writes[0].width, 32);
});

test('metric-only edit keeps zeros and blank clears; no plan/fact refresh', () => {
  const x = setup({firstCol: 44, lastCol: 45}); x.values[0][36] = ''; x.run();
  assert.deepEqual(x.calls.requests[0].payload.items.map(i => [i.field_key, i.value]), [['internal_ads', 0], ['external_ads', '']]);
  assert.equal(x.calls.writes.length, 0);
  assert.deepEqual(x.calls.refresh, ['cluster']);
});

test('50 rows use the same three bulk reads and one save request', () => {
  const x = setup({rows: 50}); x.run();
  assert.equal(x.calls.requests.length, 1);
  assert.equal(x.calls.requests[0].payload.items.length, 1800);
  assert.equal(x.calls.reads, 3);
});

for (const [name, options] of [['oversized', {rows: 51}], ['invalid', {rows: 2, invalid: true}], ['duplicate', {rows: 2, duplicate: true}], ['busy', {busy: true}]]) {
  test(name + ' edit sends and writes nothing', () => {
    const x = setup(options); x.run();
    assert.equal(x.calls.requests.length, 0);
    assert.equal(x.calls.writes.length, 0);
    assert.equal(x.calls.refresh.length, 0);
    assert.ok(x.calls.toast.length);
  });
}

test('failed save is not retried silently and never starts refresh', () => {
  const x = setup({fail: true}); x.run();
  assert.equal(x.calls.requests.length, 1);
  assert.equal(x.calls.refresh.length, 0);
  assert.equal(x.calls.releases, 1);
  assert.match(x.calls.toast.at(-1), /не подтверждено/);
});

test('missing acknowledgement is an error, not success', () => {
  const x = setup(); x.ctx.postJsonApi_ = () => null; x.run();
  assert.equal(x.calls.refresh.length, 0);
  assert.match(x.calls.toast.at(-1), /не подтверждено/);
});

test('refresh failure is reported separately from a successful save', () => {
  const x = setup(); x.ctx.refreshPlanFactFromApi_ = () => {throw Error('refresh');}; x.run();
  assert.equal(x.calls.requests.length, 1);
  assert.match(x.calls.toast.at(-1), /Данные сохранены/);
});

test('recovery menu uses the same bounded batch path', () => {
  const x = setup(); x.ctx.saveSelectedPlanningRange();
  assert.equal(x.calls.requests.length, 1);
});

test('clearing days sends explicit clears and zero month total', () => {
  const x = setup({firstCol: 10, lastCol: 40}); x.values[0].fill('', 1, 32); x.run();
  const items = x.calls.requests[0].payload.items;
  assert.equal(items[0].value, 0);
  assert.ok(items.slice(1).every(i => i.value === ''));
});

test('numeric overflow is rejected before writes or HTTP', () => {
  const x = setup(); x.values[0][1] = 1e308; x.values[0][2] = 1e308; x.run();
  assert.equal(x.calls.requests.length, 0);
  assert.equal(x.calls.writes.length, 0);
});

test('transport does not reacquire or release a lock owned by its caller', () => {
  let locks = 0; let releases = 0;
  const ctx = vm.createContext({
    LockService: {getDocumentLock: () => ({waitLock: () => locks++, releaseLock: () => releases++})},
    UrlFetchApp: {fetch: () => ({getResponseCode: () => 200, getContentText: () => '{"saved":true}'})},
  });
  vm.runInContext(source, ctx);
  ctx.getApiConfig_ = () => ({baseUrl: 'unused', apiKey: 'unused'});
  ctx.postJsonApi_('/test', {}, true);
  assert.equal(locks, 0); assert.equal(releases, 0);
  ctx.postJsonApi_('/test', {});
  assert.equal(locks, 1); assert.equal(releases, 1);
});
