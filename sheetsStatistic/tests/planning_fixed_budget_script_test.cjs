const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../google_apps_script/manual_storage_sync.gs'), 'utf8');
const context = vm.createContext({});
vm.runInContext(source, context);
vm.runInContext(`
  var saved = [];
  savePlanningRowField_ = function(sheet, row, field, value) {
    saved.push({row: row, field: field, value: value});
    return true;
  };
  var sheet = { getRange: function(row, col) {
    return { getValue: function() { return col === 44 ? 0 : 620; } };
  } };
  var edited = { getRow: function() { return 7; }, getLastRow: function() { return 7; },
    getColumn: function() { return 44; }, getLastColumn: function() { return 45; },
    getSheet: function() { return sheet; } };
  syncPlanningManualMetricEdit_({range: edited});
`, context);
assert.deepEqual(JSON.parse(vm.runInContext('JSON.stringify(saved)', context)), [
  {row: 7, field: 'internal_ads', value: 0},
  {row: 7, field: 'external_ads', value: 620},
]);
assert.equal(typeof context.syncPlanningDrrModeEdit_, 'undefined');
console.log('Planning Apps Script: shifted advertising inputs and zero budget OK');
