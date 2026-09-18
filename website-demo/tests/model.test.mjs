import test from 'node:test';
import assert from 'node:assert/strict';
import {
  createDemo,
  restoreDemo,
  PERIODS,
  report,
  productMetrics,
  sumMetrics,
  cashflow,
  distributePlan,
  unitResult,
  csv,
} from '../public/model.js';
import { SECTIONS, VIEW } from '../public/views.js';

test('deterministic fictional fixtures with two isolated cabinets', () => {
  assert.deepEqual(createDemo(), createDemo());
  for (const cabinet of ['nord', 'forma'])
    assert.equal(report(createDemo(), cabinet, PERIODS.month).length, 6);
});
test('unit cost is separate from aggregate cost of goods', () => {
  const p = createDemo().products[0],
    m = productMetrics(p);
  assert.equal(m.cost, p.cost);
  assert.equal(m.cogs, m.bought * p.cost);
  assert.equal(m.profit, m.revenue - m.cogs - m.ads - m.fees - m.logistics);
  assert.equal(productMetrics({ ...p, cost: 0 }).profit - m.profit, m.cogs);
});
test('daily and cabinet aggregates reconcile in each date range', () => {
  const s = createDemo();
  for (const period of Object.values(PERIODS)) {
    const all = sumMetrics(report(s, 'all', period));
    assert.deepEqual(all, sumMetrics([...report(s, 'nord', period), ...report(s, 'forma', period)]));
    for (const p of report(s, 'all', period)) {
      assert.equal(p.days.length, period.days);
      assert.equal(
        p.orders,
        p.days.reduce((sum, d) => sum + d.orders, 0),
      );
      assert.equal(
        p.profit,
        p.days.reduce((sum, d) => sum + d.profit, 0),
      );
    }
  }
});
test('cashflow: opening plus posted in minus posted out equals closing', () => {
  const s = createDemo();
  const initial = cashflow(s);
  s.operations.push({
    id: 'demo-new',
    cabinet: 'nord',
    status: 'draft',
    type: 'in',
    date: '2026-09-18',
    amount: 12345,
  });
  assert.equal(cashflow(s).closing, initial.closing);
  s.operations.at(-1).status = 'posted';
  assert.equal(cashflow(s).closing, initial.closing + 12345);
  s.operations.at(-1).status = 'reversed';
  assert.equal(cashflow(s).closing, initial.closing);
  for (const p of Object.values(PERIODS))
    for (const c of ['all', 'nord', 'forma']) {
      const f = cashflow(s, c, p);
      assert.equal(f.closing, f.opening + f.inflow - f.outflow);
    }
});
test('month plan distribution is exact for short and leap months', () => {
  for (const days of [28, 29, 30, 31])
    for (const total of [0, 1, 29, 80, 1001, 10000000]) {
      const values = distributePlan(total, days);
      assert.equal(values.length, days);
      assert.equal(
        values.reduce((a, b) => a + b, 0),
        total,
      );
      assert.ok(values.every(Number.isInteger));
      assert.ok(Math.max(...values) - Math.min(...values) <= 1);
    }
  for (const total of [-1, 0.3, NaN, Infinity]) assert.throws(() => distributePlan(total));
});
test('unit scenario rejects impossible denominators', () => {
  const params = { price: 2000, cost: 500, commission: 20, buyout: 80, logistics: 100, ads: 150 };
  assert.equal(unitResult(params).profit, 825);
  assert.throws(() => unitResult({ ...params, buyout: 0 }));
  assert.throws(() => unitResult({ ...params, commission: 100 }));
});
test('local state recovers when unavailable, malformed or old', () => {
  for (const raw of [null, 'not-json', '{}', '{"version":0}'])
    assert.deepEqual(restoreDemo(raw), createDemo());
  const state = createDemo();
  state.products[0].cost = 123;
  assert.equal(restoreDemo(JSON.stringify(state)).products[0].cost, 123);
});
test('CSV quotes fields and neutralizes spreadsheet formulas', () => {
  const text = csv([['=SUM(1;2)', 'name "quoted"', 'line\nbreak', '123']]);
  assert.ok(text.startsWith('\ufeff"\'=SUM(1;2)"'));
  assert.ok(text.includes('"name ""quoted"""'));
});
test('all tabs render for both cabinets and empty search results', () => {
  const state = createDemo();
  let count = 0;
  for (const cabinet of ['all', 'nord', 'forma'])
    for (const s of SECTIONS)
      for (const [tab] of s.tabs.length ? s.tabs : [['']]) {
        for (const empty of [false, true]) {
          const rows = empty ? [] : report(state, cabinet, PERIODS.month);
          const html = VIEW[s.id]({
            state,
            cabinet,
            period: PERIODS.month,
            section: s.id,
            tab,
            segment: '',
            chartMode: 'amount',
            rows,
            total: sumMetrics(rows),
            previous: sumMetrics(rows),
          });
          assert.equal(typeof html, 'string');
          assert.ok(html.length > 100, `${s.id}/${tab}, empty=${empty}`);
          assert.ok(!html.includes('undefined'));
          assert.ok(!html.includes('NaN'));
          count++;
        }
      }
  console.log(`Rendered ${count} tab/scope/empty combinations`);
});
