export const STORAGE_KEY = 'prime-seller-demo-v1';
export const TODAY = '2026-09-18';
export const DEMO_START = '2026-08-01';
export const PLAN_END = '2026-09-30';
export const CABINETS = [
  { id: 'nord', name: 'NORD · одежда', short: 'NORD' },
  { id: 'forma', name: 'FORMA · дом', short: 'FORMA' },
];
export const PERIODS = {
  month: { label: '1–18 сентября 2026', from: '2026-09-01', to: TODAY, days: 18 },
  week: { label: '12–18 сентября 2026', from: '2026-09-12', to: TODAY, days: 7 },
  august: { label: 'Август 2026', from: '2026-08-01', to: '2026-08-31', days: 31 },
};
const seedProducts = [
  [
    'nord',
    'Худи оверсайз',
    'ND-HOOD-01',
    'Одежда',
    'Худи',
    3290,
    1120,
    24,
    186,
    240,
    '#d9d3c3',
    'hoodie',
    'AX',
  ],
  [
    'nord',
    'Футболка базовая',
    'ND-TEE-02',
    'Одежда',
    'База',
    1490,
    380,
    36,
    640,
    380,
    '#bac9b1',
    'shirt',
    'AX',
  ],
  [
    'nord',
    'Свитшот графит',
    'ND-SWT-03',
    'Одежда',
    'Худи',
    2790,
    870,
    20,
    82,
    150,
    '#81928f',
    'hoodie',
    'AY',
  ],
  [
    'nord',
    'Брюки прямые',
    'ND-PANT-04',
    'Одежда',
    'База',
    3490,
    1350,
    16,
    290,
    110,
    '#c6b9a5',
    'pants',
    'BX',
  ],
  [
    'nord',
    'Лонгслив молочный',
    'ND-LONG-05',
    'Одежда',
    'База',
    1890,
    530,
    27,
    490,
    200,
    '#e7e1d2',
    'shirt',
    'AY',
  ],
  [
    'nord',
    'Жилет стёганый',
    'ND-VEST-06',
    'Одежда',
    'Новинки',
    4290,
    1820,
    10,
    140,
    75,
    '#958676',
    'vest',
    'CZ',
  ],
  [
    'forma',
    'Чашка керамическая',
    'FM-CUP-01',
    'Посуда',
    'Керамика',
    1290,
    340,
    22,
    400,
    240,
    '#d09e85',
    'cup',
    'AX',
  ],
  [
    'forma',
    'Ваза рельефная',
    'FM-VASE-02',
    'Декор',
    'Керамика',
    2190,
    670,
    14,
    58,
    180,
    '#c5baaa',
    'vase',
    'BY',
  ],
  [
    'forma',
    'Плед хлопковый',
    'FM-THROW-03',
    'Текстиль',
    'Уютный дом',
    2990,
    960,
    17,
    220,
    120,
    '#b8bea3',
    'blanket',
    'AX',
  ],
  [
    'forma',
    'Свеча сандал',
    'FM-CANDLE-04',
    'Декор',
    'Уютный дом',
    990,
    260,
    24,
    310,
    180,
    '#d1b592',
    'candle',
    'BX',
  ],
  [
    'forma',
    'Набор тарелок',
    'FM-PLATE-05',
    'Посуда',
    'Керамика',
    2790,
    920,
    13,
    245,
    100,
    '#d0cdc3',
    'plate',
    'BY',
  ],
  [
    'forma',
    'Подушка декоративная',
    'FM-PILLOW-06',
    'Текстиль',
    'Уютный дом',
    1690,
    510,
    18,
    390,
    130,
    '#acb6a2',
    'pillow',
    'CZ',
  ],
];

export function createDemo() {
  const products = seedProducts.map((p, i) => ({
    id: `p${i + 1}`,
    cabinet: p[0],
    brand: p[0] === 'nord' ? (i % 2 ? 'NORD BASIC' : 'NORD') : i % 2 ? 'FORMA HOME' : 'FORMA',
    name: p[1],
    sku: p[2],
    category: p[3],
    group: p[4],
    price: p[5],
    cost: p[6],
    demand: p[7],
    stock: p[8],
    own: p[9],
    color: p[10],
    shape: p[11],
    segment: p[12],
    active: true,
    lead: 12,
    box: 10,
  }));
  const operations = [];
  for (const cabinet of CABINETS)
    for (const month of ['08', '09']) {
      for (let i = 0; i < 4; i++)
        operations.push({
          id: `op-${cabinet.id}-${month}-${i}`,
          cabinet: cabinet.id,
          date: `2026-${month}-${String(i * 4 + 2).padStart(2, '0')}`,
          type: i % 2 ? 'out' : 'in',
          amount: (i % 2 ? 93000 : 284000) * (cabinet.id === 'nord' ? 1.5 : 1),
          category: i % 2 ? 'Закупка товара' : 'Выплата WB',
          note: i % 2 ? 'Партия от поставщика' : 'Перечисление по отчёту WB',
          status: 'posted',
        });
      operations.push({
        id: `op-rent-${cabinet.id}-${month}`,
        cabinet: cabinet.id,
        date: `2026-${month}-05`,
        type: 'out',
        amount: 28000,
        category: 'Аренда',
        note: 'Аренда склада',
        status: 'posted',
      });
    }
  return {
    version: 1,
    products,
    operations,
    plans: {},
    supplies: [
      {
        id: 's1',
        cabinet: 'nord',
        product: 'p3',
        qty: 240,
        date: '2026-09-22',
        warehouse: 'Коледино',
        status: 'draft',
      },
    ],
    placements: [
      {
        id: 'e1',
        cabinet: 'nord',
        name: 'Осенняя капсула',
        channel: 'Telegram',
        amount: 24000,
        status: 'Запланировано',
      },
      { id: 'e2', cabinet: 'forma', name: 'Утро с FORMA', channel: 'VK', amount: 18000, status: 'Завершено' },
    ],
    team: [
      { name: 'Алексей Смирнов', role: 'Владелец', initials: 'АС' },
      { name: 'Мария Волкова', role: 'Аналитик', initials: 'МВ' },
      { name: 'Елена Петрова', role: 'Финансист', initials: 'ЕП' },
    ],
    settings: { ai: false, closedMonths: {} },
    notes: [],
    aiHistory: [],
  };
}

export function restoreDemo(raw) {
  try {
    const value = JSON.parse(raw);
    const base = createDemo();
    if (
      value?.version !== 1 ||
      !Array.isArray(value.products) ||
      value.products.length !== base.products.length
    )
      return base;
    for (const key of ['products', 'operations', 'supplies', 'placements', 'team', 'notes', 'aiHistory'])
      if (!Array.isArray(value[key])) return base;
    if (
      !value.settings ||
      !value.plans ||
      value.products.some(
        (p) => !base.products.some((b) => b.id === p.id) || !Number.isFinite(p.cost) || p.cost < 0,
      )
    )
      return base;
    value.products = value.products.map((p) => ({
      ...p,
      brand: p.brand || base.products.find((b) => b.id === p.id).brand,
    }));
    delete value.tasks;
    delete value.settings.digest;
    delete value.settings.autoRenew;
    delete value.settings.plan;
    value.settings.closedMonths ||= value.settings.closed ? { '2026-08': true } : {};
    delete value.settings.closed;
    return value;
  } catch {
    return createDemo();
  }
}

export function dateList(period) {
  const result = [];
  for (
    let date = new Date(`${period.from}T12:00:00Z`);
    date <= new Date(`${period.to}T12:00:00Z`);
    date.setUTCDate(date.getUTCDate() + 1)
  )
    result.push(date.toISOString().slice(0, 10));
  return result;
}

export function isDateKey(value) {
  const time = new Date(`${value}T12:00:00Z`);
  return (
    /^\d{4}-\d{2}-\d{2}$/.test(value || '') &&
    Number.isFinite(time.getTime()) &&
    time.toISOString().slice(0, 10) === value
  );
}
export function shiftDate(value, days) {
  const time = new Date(`${value}T12:00:00Z`);
  time.setUTCDate(time.getUTCDate() + days);
  return time.toISOString().slice(0, 10);
}
export function normalizePeriod(input = {}, max = TODAY) {
  const clamp = (v, fallback) =>
    isDateKey(v) ? (v < DEMO_START ? DEMO_START : v > max ? max : v) : fallback;
  const dates = [clamp(input.from, PERIODS.month.from), clamp(input.to, PERIODS.month.to)].sort();
  const [from, to] = dates;
  return {
    from,
    to,
    days: Math.round((new Date(to) - new Date(from)) / 86400000) + 1,
    label: `${from.split('-').reverse().join('.')} – ${to.split('-').reverse().join('.')}`,
  };
}
export function previousPeriod(period) {
  return { from: shiftDate(period.from, -period.days), to: shiftDate(period.from, -1) };
}
export function monthPeriods(period) {
  return [...new Set(dateList(period).map((d) => d.slice(0, 7)))].map((month) => {
    const [year, number] = month.split('-').map(Number);
    const days = new Date(Date.UTC(year, number, 0)).getUTCDate();
    const start = `${month}-01`,
      end = `${month}-${days}`;
    return {
      month,
      days,
      from: period.from > start ? period.from : start,
      to: period.to < end ? period.to : end,
      label: new Date(`${start}T12:00:00Z`).toLocaleDateString('ru-RU', {
        month: 'long',
        year: 'numeric',
        timeZone: 'UTC',
      }),
    };
  });
}

export function productMetrics(product, period = PERIODS.month) {
  const index = Number(product.id.slice(1));
  const days = dateList(period).map((date) => {
    const day = Number(date.slice(-2));
    const month = Number(date.slice(5, 7));
    const wave = 0.84 + ((day * 7 + index * 3) % 11) / 25 + day / 170 + Math.sin(day / 2.4) * 0.14;
    const orders = Math.round(product.demand * wave * (month === 8 ? 0.82 : 1));
    const bought = Math.round(orders * (0.77 + (index % 4) * 0.03));
    const amount = orders * product.price;
    const revenue = bought * product.price;
    const ads = Math.round(amount * (index === 1 ? 0.19 : 0.075 + (index % 3) * 0.013));
    const fees = Math.round(revenue * 0.23);
    const logistics = bought * 95;
    const cogs = bought * product.cost;
    return {
      date,
      orders,
      bought,
      amount,
      revenue,
      ads,
      fees,
      logistics,
      cogs,
      profit: revenue - ads - fees - logistics - cogs,
    };
  });
  const totals = sumMetrics(days);
  return {
    ...product,
    ...totals,
    days,
    drr: totals.amount ? totals.ads / totals.amount : 0,
    margin: totals.revenue ? totals.profit / totals.revenue : 0,
    cover: Math.floor(product.stock / product.demand),
  };
}

export function sumMetrics(rows) {
  return Object.fromEntries(
    ['orders', 'bought', 'amount', 'revenue', 'ads', 'fees', 'logistics', 'cogs', 'profit'].map((key) => [
      key,
      rows.reduce((s, row) => s + (row[key] || 0), 0),
    ]),
  );
}

export function selectedProducts(state, cabinet = 'all') {
  return state.products.filter((p) => cabinet === 'all' || p.cabinet === cabinet);
}
export function report(state, cabinet, period) {
  return selectedProducts(state, cabinet).map((p) => productMetrics(p, period));
}

export function heatmapFilters(state, cabinet, input = {}) {
  const catalog = selectedProducts(state, cabinet);
  const { from, to } = normalizePeriod(input);
  const brands = [...new Set(catalog.map((p) => p.brand))].sort();
  const categories = [...new Set(catalog.map((p) => p.category))].sort();
  const brand = brands.includes(input.brand) ? input.brand : '';
  const category = categories.includes(input.category) ? input.category : '';
  const products = catalog.filter(
    (p) => (!brand || p.brand === brand) && (!category || p.category === category),
  );
  const sku = products.some((p) => p.id === input.sku) ? input.sku : '';
  return { from, to, brand, category, sku, brands, categories, products };
}

export function heatmapReport(state, cabinet, input = {}) {
  const filters = heatmapFilters(state, cabinet, input);
  const products = filters.products.filter((p) => !filters.sku || p.id === filters.sku);
  const cells = Array.from({ length: 7 }, () => Array(24).fill(0));
  const dates = dateList(filters);
  const observations = Array(7).fill(0);
  for (const date of dates) observations[(new Date(`${date}T12:00:00Z`).getUTCDay() + 6) % 7]++;
  for (const product of products) {
    const index = Number(product.id.slice(1));
    const weights = Array.from({ length: 24 }, (_, hour) => 1.2 + Math.sin((hour - 9 - (index % 4)) / 5));
    const weightSum = weights.reduce((a, b) => a + b, 0);
    for (const day of productMetrics(product, filters).days) {
      const weekday = (new Date(`${day.date}T12:00:00Z`).getUTCDay() + 6) % 7;
      // Cumulative rounding preserves the exact daily order count.
      let cumulative = 0,
        assigned = 0;
      weights.forEach((weight, hour) => {
        cumulative += weight;
        const next = Math.round((day.orders * cumulative) / weightSum);
        cells[weekday][hour] += next - assigned;
        assigned = next;
      });
    }
  }
  return {
    filters,
    cells,
    observations,
    productCount: products.length,
    orders: cells.flat().reduce((a, b) => a + b, 0),
    max: Math.max(1, ...cells.flat()),
  };
}

export function cashflow(state, cabinet = 'all', period = PERIODS.month) {
  const rows = state.operations.filter(
    (o) => o.status === 'posted' && (cabinet === 'all' || o.cabinet === cabinet) && o.date <= period.to,
  );
  const openingBase = cabinet === 'all' ? 540000 : cabinet === 'nord' ? 380000 : 160000;
  const balance = rows
    .filter((o) => o.date < period.from)
    .reduce((s, o) => s + (o.type === 'in' ? o.amount : -o.amount), openingBase);
  const current = rows.filter((o) => o.date >= period.from);
  const inflow = current.filter((o) => o.type === 'in').reduce((s, o) => s + o.amount, 0);
  const outflow = current.filter((o) => o.type === 'out').reduce((s, o) => s + o.amount, 0);
  return { opening: balance, inflow, outflow, closing: balance + inflow - outflow, rows: current };
}

export function distributePlan(total, count = 30) {
  if (!Number.isSafeInteger(total) || total < 0 || !Number.isInteger(count) || count < 28 || count > 31)
    throw new Error('Некорректный план');
  return Array.from({ length: count }, (_, i) => Math.floor(total / count) + (i < total % count ? 1 : 0));
}
export function planKey(productId, month = '2026-09') {
  return month === '2026-09' ? productId : `${month}:${productId}`;
}
export function getPlan(state, product, month = '2026-09') {
  const [year, number] = month.split('-').map(Number);
  const count = new Date(Date.UTC(year, number, 0)).getUTCDate();
  return (
    state.plans[planKey(product.id, month)] || {
      total: product.demand * 36,
      days: distributePlan(product.demand * 36, count),
      status: 'draft',
    }
  );
}
export function planForPeriod(state, product, period) {
  return dateList(period).reduce(
    (sum, day) => sum + getPlan(state, product, day.slice(0, 7)).days[Number(day.slice(-2)) - 1],
    0,
  );
}
export function unitResult({ price, cost, commission, buyout, logistics, ads }) {
  if (
    ![price, cost, commission, buyout, logistics, ads].every(Number.isFinite) ||
    price <= 0 ||
    cost < 0 ||
    commission < 0 ||
    commission >= 100 ||
    buyout <= 0 ||
    buyout > 100 ||
    logistics < 0 ||
    ads < 0
  )
    throw new Error('Проверьте значения сценария');
  const expenses = cost + (price * commission) / 100 + logistics / (buyout / 100) + ads;
  return {
    expenses,
    profit: price - expenses,
    margin: (price - expenses) / price,
    breakeven: (cost + logistics / (buyout / 100) + ads) / (1 - commission / 100),
  };
}
export function csv(rows) {
  return (
    '\ufeff' +
    rows
      .map((row) =>
        row
          .map((value) => {
            let text = String(value ?? '');
            if (/^[=+\-@\t\r]/.test(text)) text = "'" + text;
            return `"${text.replaceAll('"', '""')}"`;
          })
          .join(';'),
      )
      .join('\r\n')
  );
}
