const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const code = fs.readFileSync(path.join(__dirname, '../google_apps_script/manual_storage_sync.gs'), 'utf8');
function scenario({ history = true, invalid = false, expanded = false } = {}) {
  const actions = [];
  let converted = !history;
  const values = [[0], [200], ['']];
  const sheet = {
    getMaxColumns: () => converted ? 18 : 52,
    getLastRow: () => 6,
    getMaxRows: () => 10,
    getRange(a1) {
      if (a1 === 'S3:AX3') return { getDisplayValues: () => [Array.from({ length: 32 }, (_, i) => i % 2 ? 'Дата' : 'Себестоимость')] };
      if (a1 === 'AY3:AZ3') return { getDisplayValues: () => [expanded ? ['Себестоимость', 'Дата'] : ['Для выбора', '']] };
      return {
        getValues: () => invalid ? [['#REF!']] : values,
        setValues(v) { assert.deepEqual(v, values); actions.push('freeze'); },
      };
    },
    deleteColumns(start, count) {
      assert.equal(start, 17);
      assert.equal(count, 34);
      assert.deepEqual(actions, ['freeze', 'flush']);
      converted = true;
      actions.push('delete');
    },
  };
  const context = vm.createContext({
    SpreadsheetApp: {
      getActiveSpreadsheet: () => ({ getSheetByName: () => sheet }),
      flush: () => actions.push('flush'),
    },
  });
  vm.runInContext(code, context);
  context.setupMyProductsCurrentCosts_ = () => actions.push('validate');
  return { context, actions };
}

const migrated = scenario();
migrated.context.prepareMyProductsCurrentCosts();
assert.deepEqual(migrated.actions, ['freeze', 'flush', 'delete', 'validate']);
migrated.context.prepareMyProductsCurrentCosts();
assert.equal(migrated.actions.filter(a => a === 'delete').length, 1);
for (const options of [{ invalid: true }, { expanded: true }]) {
  const item = scenario(options);
  assert.throws(() => item.context.prepareMyProductsCurrentCosts());
  assert.deepEqual(item.actions, []);
}

const current = scenario({ history: false });
current.context.prepareMyProductsCurrentCosts();
assert.deepEqual(current.actions, ['validate']);
const formula = current.context.planningCostFormula_(7);
assert.ok(formula.includes('$O$4:$O<>""'));
assert.ok(!formula.includes('$P$'));
assert.ok(formula.endsWith(';"")'));
const refreshes = [];
for (const name of ['refreshDateDependentFromApi_', 'refreshPlanningFromApi_', 'refreshPlanFactFromApi_', 'refreshClusterSelectorValidation_']) {
  current.context[name] = () => refreshes.push(name);
}
assert.equal(current.context.syncMyProductsCostEdit_({ range: {
  getRow: () => 4, getLastRow: () => 4, getColumn: () => 15, getLastColumn: () => 15,
}, value: 0 }), true);
assert.equal(refreshes.length, 4);
console.log('Apps Script current costs: migration, idempotency, safety, formulas, edit refresh OK');
