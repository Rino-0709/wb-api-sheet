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
  heatmapFilters,
  heatmapReport,
  normalizePeriod,
  previousPeriod,
  monthPeriods,
  planKey,
  getPlan,
  planForPeriod,
  dateList,
  PLAN_END,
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

test('heatmap filters are cabinet scoped and stale SKUs are removed', () => {
  const state = createDemo();
  const f = heatmapFilters(state, 'nord', { brand: 'FORMA', category: 'Посуда', sku: 'p7' });
  assert.deepEqual(f.brands, ['NORD', 'NORD BASIC']);
  assert.deepEqual(f.categories, ['Одежда']);
  assert.equal(f.brand, '');
  assert.equal(f.category, '');
  assert.equal(f.sku, '');
  assert.ok(f.products.every((p) => p.cabinet === 'nord'));
  const narrowed = heatmapFilters(state, 'forma', { brand: 'FORMA HOME', category: 'Декор', sku: 'p7' });
  assert.deepEqual(
    narrowed.products.map((p) => p.id),
    ['p8', 'p10'],
  );
  assert.equal(narrowed.sku, '');
  assert.equal(heatmapReport(state, 'forma', { brand: 'FORMA HOME', category: 'Посуда' }).orders, 0);
});

test('heatmap aggregates actual selected dates and products without losing orders', () => {
  const state = createDemo();
  for (const period of Object.values(PERIODS)) {
    for (const cabinet of ['all', 'nord', 'forma']) {
      const result = heatmapReport(state, cabinet, period);
      assert.equal(result.orders, sumMetrics(report(state, cabinet, period)).orders);
      assert.ok(result.cells.flat().every((v) => Number.isInteger(v) && v >= 0));
      assert.equal(
        result.observations.reduce((a, b) => a + b),
        period.days,
      );
    }
  }
  const range = { from: '2026-09-18', to: '2026-09-18', sku: 'p1' };
  const result = heatmapReport(state, 'nord', range);
  assert.deepEqual(result.observations, [0, 0, 0, 0, 1, 0, 0]);
  assert.equal(result.orders, productMetrics(state.products[0], range).orders);
  assert.equal(
    result.cells
      .filter((_, i) => i !== 4)
      .flat()
      .reduce((a, b) => a + b),
    0,
  );
  assert.notDeepEqual(result.cells, heatmapReport(state, 'nord', { ...range, sku: 'p2' }).cells);
});

test('invalid URL dates are bounded and old local edits survive brand migration', () => {
  for (const from of ['bad', '2026-08-99', '2026-09-31', '2026-07-01', '9999-01-01']) {
    const f = heatmapFilters(createDemo(), 'all', { from, to: '2026-08-01' });
    assert.ok(f.from >= '2026-08-01');
    assert.ok(f.to <= '2026-09-18');
    assert.ok(f.to >= f.from);
  }
  const old = createDemo();
  old.products[0].cost = 1234;
  for (const p of old.products) delete p.brand;
  old.tasks = [{ title: 'Legacy example' }];
  old.settings.plan = 'Legacy plan';
  const migrated = restoreDemo(JSON.stringify(old));
  assert.equal(migrated.products[0].cost, 1234);
  assert.equal(migrated.products[0].brand, 'NORD');
  assert.equal(migrated.tasks, undefined);
  assert.equal(migrated.settings.plan, undefined);
});

test('removed sections are not exposed through navigation or overview', () => {
  assert.equal(SECTIONS.length, 11);
  assert.ok(!SECTIONS.some((s) => ['tasks', 'subscription'].includes(s.id)));
});

test('range endpoints are order independent, inclusive, bounded and comparable', () => {
  const forward = normalizePeriod({ from: '2026-08-29', to: '2026-09-03' });
  assert.deepEqual(normalizePeriod({ from: '2026-09-03', to: '2026-08-29' }), forward);
  assert.equal(forward.days, 6);
  assert.equal(dateList(forward).length, 6);
  assert.equal(normalizePeriod({ from: '2026-09-18', to: '2026-09-18' }).days, 1);
  assert.deepEqual(previousPeriod(forward), { from: '2026-08-23', to: '2026-08-28' });
  assert.deepEqual(
    monthPeriods(forward).map((m) => [m.month, m.days, m.from, m.to]),
    [
      ['2026-08', 31, '2026-08-29', '2026-08-31'],
      ['2026-09', 30, '2026-09-01', '2026-09-03'],
    ],
  );
  assert.equal(normalizePeriod({ from: '2026-09-01', to: PLAN_END }).to, '2026-09-18');
  assert.equal(normalizePeriod({ from: '2026-09-01', to: PLAN_END }, PLAN_END).days, 30);
});

test('monthly plans are isolated and plan-fact sums only days in the selected range', () => {
  const state = createDemo(),
    p = state.products[0];
  const august = getPlan(state, p, '2026-08'),
    september = getPlan(state, p, '2026-09');
  assert.equal(august.days.length, 31);
  assert.equal(september.days.length, 30);
  state.plans[planKey(p.id, '2026-08')] = { total: 3100, days: distributePlan(3100, 31), status: 'draft' };
  state.plans[planKey(p.id, '2026-09')] = { total: 6000, days: distributePlan(6000, 30), status: 'draft' };
  assert.equal(planForPeriod(state, p, { from: '2026-08-29', to: '2026-09-03' }), 900);
  assert.equal(getPlan(state, p).total, 6000);
  assert.equal(planForPeriod(state, p, { from: '2026-08-31', to: '2026-08-31' }), 100);
});

test('calendar date arithmetic handles leap days and year boundaries', () => {
  assert.deepEqual(dateList({ from: '2024-02-28', to: '2024-03-01' }), [
    '2024-02-28',
    '2024-02-29',
    '2024-03-01',
  ]);
  assert.deepEqual(
    monthPeriods({ from: '2026-12-31', to: '2027-01-02' }).map((m) => [m.month, m.days]),
    [
      ['2026-12', 31],
      ['2027-01', 31],
    ],
  );
  const state = createDemo();
  assert.equal(getPlan(state, state.products[0], '2024-02').days.length, 29);
  assert.equal(getPlan(state, state.products[0], '2025-02').days.length, 28);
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
