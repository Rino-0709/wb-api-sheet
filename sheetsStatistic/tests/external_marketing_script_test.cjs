const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');
const source = fs.readFileSync(path.join(__dirname, '../google_apps_script/manual_storage_sync.gs'), 'utf8');

test('opening the workbook never replaces calculated external spend with manual zeros', () => {
  const writes = [];
  const sheet = {
    getLastColumn: () => 5,
    getRange: (row, col) => ({
      getDisplayValue: () => 'sku',
      getValues: () => [[new Date(2026, 9, 4)]],
      setValues: values => writes.push({row, col, values}),
    }),
  };
  const ctx = vm.createContext({
    SpreadsheetApp: {getActiveSpreadsheet: () => ({getSheetByName: () => sheet})},
  });
  vm.runInContext(source, ctx);
  // Discover labels from the source so this test stays independent of UI language.
  const fields = Array.from(vm.runInContext('MANUAL_SKU_FIELDS', ctx));
  const externalLabel = 'Затраты на внешний маркетинг';
  ctx.getSheetLabelRowMap_ = () => ({[fields[0]]: 69, [fields[1]]: 127, [externalLabel]: 110});
  ctx.toDateKey_ = () => '2026-10-04';
  ctx.loadManualValuesFromApi_ = (_type, _key, requested) => {
    assert.equal(requested.includes(externalLabel), false);
    return [];
  };
  ctx.loadSkuManualInputs_();
  assert.equal(writes.some(write => write.row === 110), false);
  assert.equal(writes.length, 2);
});
