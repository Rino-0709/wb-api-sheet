const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const path = require('node:path');
const context = { Date };
vm.createContext(context);
vm.runInContext(fs.readFileSync(path.join(__dirname, '../google_apps_script/manual_storage_sync.gs'), 'utf8'), context);
let refreshes = 0;
context.refreshDateDependentFromApi_ = () => refreshes++;
context.refreshPlanningFromApi_ = () => refreshes++;
context.refreshPlanFactFromApi_ = () => refreshes++;
context.SpreadsheetApp = { getUi: () => ({ alert() {} }) };
// Old deployed versions can leave these properties behind. They must not block edits.
context.PropertiesService = { getScriptProperties: () => ({ getProperty: () => 'true' }) };
const year = new Date().getFullYear();
context.getAnalyticsBaseDate_ = () => new Date(year, 0, 1);
context.buildAnalyticsMonthRestrictionMessage_ = () => 'Invalid period';
function sheet(values) {
  return {getRange: cell => ({getValue: () => values[cell],
    getDisplayValue: () => String(values[cell]), setValue: v => {values[cell] = v;}})};
}
for (const [handler, yCell, mCell, row, col, count] of [
  ['syncGlobalDateEdit_', 'C3', 'B3', 3, 2, 1],
  ['syncPlanningSelectorEdit_', 'AO2', 'AP2', 2, 41, 2],
  ['syncPlanFactSelectorEdit_', 'B2', 'C2', 2, 2, 1],
]) {
  const values = {B2: new Date(year, 0, 1), [yCell]: year - 1, [mCell]: 'Январь'};
  const s = sheet(values);
  const event = {range: {getRow: () => row, getLastRow: () => row,
    getColumn: () => col, getLastColumn: () => col, getSheet: () => s}};
  refreshes = 0;
  context[handler](event);
  assert.equal(refreshes, 0, handler + ': invalid date must not refresh');
  assert.equal(Number(values[yCell]), year);
  context[handler](event);
  assert.equal(refreshes, count, handler + ': next valid edit must refresh');
  context[handler](event);
  assert.equal(refreshes, count * 2, handler + ': later edits must also refresh');
}
console.log('Date selector regression tests passed');
