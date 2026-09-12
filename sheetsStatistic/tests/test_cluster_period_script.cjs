const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../google_apps_script/manual_storage_sync.gs'), 'utf8');
let base = new Date(2026, 7, 12, 15);
let month = 7;
let sent;
const sheet = {getRange: cell => ({
  getValue: () => cell === 'C3' ? 2026 : base,
  getDisplayValue: () => String(month),
})};
const context = vm.createContext({Date, SpreadsheetApp: {
  getActiveSpreadsheet: () => ({getSheetByName: () => sheet, getId: () => 'test'}),
}, PropertiesService: {getScriptProperties: () => ({setProperty: () => {}})}});
vm.runInContext(source, context);
context.monthIndexFromName_ = value => Number(value);
context.getYesterdayInScriptTimeZone_ = () => new Date(2026, 8, 11);
context.getApiConfig_ = () => ({});
context.toDateKey_ = d => `${d.getFullYear()}-${d.getMonth() + 1}-${d.getDate()}`;
context.postJsonApi_ = (endpoint, payload) => {sent = {endpoint, payload};};

context.refreshClusterSheetFromApi_();
assert.equal(sent.payload.date_from, '2026-8-12');
assert.equal(sent.payload.date_to, '2026-9-11');
assert.equal(context.getSkuRefreshPeriod_().dateFrom.getDate(), 1);
assert.equal(context.getSkuRefreshPeriod_(true).dateFrom.getHours(), 0);
month = 8;
context.refreshClusterSheetFromApi_(true);
assert.equal(sent.payload.date_from, '2026-9-1');
assert.equal(sent.payload.force_full, true);
month = 7;
for (base of ['', new Date(NaN), new Date(2026, 6, 15), new Date(2026, 7, 1)]) {
  context.refreshClusterSheetFromApi_();
  assert.equal(sent.payload.date_from, '2026-8-1');
}
console.log('Cluster period tests passed');

base = new Date(2026, 7, 12, 15);
month = 7;
context.refreshSkuSheetFromApi_(true);
assert.equal(sent.endpoint, '/api/v1/sheets/refresh-rnp-sku');
assert.equal(sent.payload.date_from, '2026-8-12');
assert.equal(sent.payload.date_to, '2026-9-11');
assert.equal(sent.payload.force_full, true);
assert.equal(sent.payload.vendor_code, '7');
month = 8;
context.refreshSkuSheetFromApi_();
assert.equal(sent.payload.date_from, '2026-9-1');
assert.equal(sent.payload.force_full, undefined);
month = 7;
for (base of ['', new Date(NaN), new Date(2026, 6, 15), new Date(2026, 7, 1)]) {
  context.refreshSkuSheetFromApi_();
  assert.equal(sent.payload.date_from, '2026-8-1');
}
console.log('SKU period tests passed');
