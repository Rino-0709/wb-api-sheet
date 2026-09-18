import { planForPeriod } from './model.js';
import { esc, num, money, pct, card, table, empty } from './ui.js';

const catalog = [];
const add = (row, key, label, unit, group, rule = 'Сумма за период') =>
  catalog.push({ row, key, label, unit, group, rule });
const ratio = (a, b) => (b ? a / b : null);
const groups = [
  'Заказы и воронка',
  'Цены и качество',
  'Реклама',
  'Выкупы',
  'Остатки',
  'Замороженные средства',
  'Финансовый результат',
];
for (const [row, key, label, unit] of [
  [6, 'orders', 'Заказов', 'шт'],
  [7, 'artificial', 'Искусственные заказы', 'шт'],
  [8, 'organic', 'Органические заказы', 'шт'],
  [9, 'amount', 'Заказов', '₽'],
  [10, 'artificialAmount', 'Искусственные заказы', '₽'],
  [11, 'organicAmount', 'Органические заказы', '₽'],
  [13, 'plan', 'Заказов: план', 'шт'],
  [14, 'planAmount', 'Заказов: план', '₽'],
  [16, 'carts', 'Корзины', 'шт'],
])
  add(row, key, label, unit, groups[0]);
add(18, 'crCart', 'Конверсия в корзину (общая)', '%', groups[0], 'Корзины / переходы');
add(19, 'crOrder', 'Конверсия в заказ (общая)', '%', groups[0], 'Заказы / корзины');
for (const [row, key, label, unit] of [
  [21, 'price', 'Стоимость товара до СПП', '₽'],
  [22, 'spp', 'СПП', '%'],
  [23, 'buyerPrice', 'Стоимость товара с СПП', '₽'],
  [25, 'rating', 'Средний балл крайних 10 отзывов', 'балл'],
])
  add(
    row,
    key,
    label,
    unit,
    groups[1],
    'Снимок на конец периода; итог цены взвешен заказами, рейтинг по отзывам',
  );
add(null, 'averageCheck', 'Средний чек', '₽', groups[1], 'Сумма заказов / количество заказов');
for (const [row, key, label, denominator] of [
  [27, 'drr', 'ДРР от заказов', 'заказы ₽'],
  [28, 'drrOrganic', 'ДРР от органики', 'органические заказы ₽'],
  [29, 'drrAll', 'ДРР от органики + искусственных', 'органические + искусственные заказы ₽'],
  [30, 'drrBuyout', 'ДРР от выкупов', 'выкупы ₽'],
])
  add(row, key, label, '%', groups[2], 'Внутренняя реклама / ' + denominator);
const adSets = [
  [32, 34, 33, 'adSpend', 'Расходы на рекламу', '₽', 'Сумма за период'],
  [35, 36, 37, 'cpm', 'Рекламная ставка CPM', '₽', 'Расход / показы × 1000'],
  [38, 39, 40, 'views', 'Показы из рекламы', 'шт', 'Сумма за период'],
  [41, 42, 43, 'clicks', 'Клики из рекламы', 'шт', 'Сумма за период'],
  [44, 45, 46, 'ctr', 'CTR из рекламы', '%', 'Клики / показы'],
  [47, 48, 49, 'cpc', 'CPC из рекламы', '₽', 'Расход / клики'],
  [50, 51, 52, 'adCarts', 'Корзины из рекламы', 'шт', 'Сумма за период'],
  [53, 54, 55, 'adOrders', 'Заказы из рекламы', 'шт', 'Сумма за период'],
];
for (const [total, manual, unified, key, label, unit, rule] of adSets)
  for (const [row, suffix, title] of [
    [total, '', 'Все РК'],
    [manual, 'Manual', 'Ручная РК'],
    [unified, 'Unified', 'Единая РК'],
  ])
    add(row, key + suffix, label + ' · ' + title, unit, groups[2], rule);
for (const [row, key, label, unit, rule] of [
  [57, 'cpo', 'CPO', '₽', 'Расход / рекламные заказы'],
  [58, 'cps', 'CPS', '₽', 'Расход / (рекламные заказы × доля выкупа)'],
  [59, 'ordersPer1000', 'Заказов с 1000 показов', 'шт', 'Все заказы / рекламные показы × 1000'],
  [61, 'organicClickShare', 'Процент органических кликов', '%', 'Органические переходы / все переходы'],
  [62, 'opens', 'Сумма переходов в карточку из воронки', 'шт', 'Сумма за период'],
  [63, 'organicOpens', 'Сумма органических переходов в карточку', 'шт', 'Переходы минус рекламные клики'],
])
  add(row, key, label, unit, groups[2], rule);
add(
  65,
  'buyout',
  'Процент выкупа',
  '%',
  groups[3],
  'В демо: выкупы / (выкупы + отмены). Не делим на незавершённые заказы',
);
add(66, 'bought', 'Выкупов', 'шт', groups[3]);
add(67, 'revenue', 'Выкупов', '₽', groups[3]);
add(null, 'cancelled', 'Отмены (для расчёта выкупа)', 'шт', groups[3]);
for (const [row, key, label, unit] of [
  [69, 'own', 'Остаток FBS / свой склад', 'шт'],
  [70, 'stock', 'Остаток на складах WB', 'шт'],
  [92, 'transit', 'Ещё катается', 'шт'],
  [93, 'toCustomer', 'В пути к покупателю', 'шт'],
  [94, 'fromCustomer', 'В пути от покупателя', 'шт'],
  [95, 'cover', 'Хватит на дней', 'дн'],
  [96, 'sizes', 'Размеры в наличии', 'шт'],
])
  add(
    row,
    key,
    label,
    unit,
    groups[4],
    key === 'cover'
      ? 'Остаток WB / скорость 30/7/3/1 дней (15/30/45/10%); в демо скорость постоянная'
      : 'Снимок на конец периода, не сумма по дням',
  );
for (const [i, title] of ['Коледино', 'Казань', 'Электросталь'].entries())
  add(
    '71–91',
    'warehouse' + i,
    'Остаток · ' + title,
    'шт',
    groups[4],
    'Динамический список складов; снимок на конец периода',
  );
for (const [row, prefix, label] of [
  [98, 'frozenCost', 'себестоимости'],
  [102, 'frozenRevenue', 'выручке'],
  [106, 'frozenProfit', 'прибыли'],
]) {
  const rule =
    prefix === 'frozenCost'
      ? 'Остаток (WB + FBS + в пути) × текущая себестоимость'
      : prefix === 'frozenRevenue'
        ? 'Остаток (WB + FBS + в пути) × цена до СПП'
        : 'Замороженная выручка − себестоимость; потенциал ДО расходов, не заработанная прибыль';
  add(row, prefix, 'Заморожено в ' + label, '₽', groups[5], rule);
  add(row + 1, prefix + 'Stock', 'На складах · в ' + label, '₽', groups[5], rule.replace(' + в пути', ''));
  add(
    row + 2,
    prefix + 'Transit',
    'В пути · в ' + label,
    '₽',
    groups[5],
    rule.replace('WB + FBS + в пути', 'в пути'),
  );
}
for (const [row, key, label, unit, rule] of [
  [110, 'externalAds', 'Затраты на внешний маркетинг', '₽', 'Сумма за период'],
  [112, 'marketing', 'Расходы на весь маркетинг', '₽', 'Внутренняя + внешняя реклама'],
  [114, 'marketingShare', 'Процент, заложенный на маркетинг', '%', 'План маркетинга / заказы ₽'],
  [115, 'marketingBudget', 'Должны потратить на маркетинг', '₽', 'Демо: 15% заказов ₽'],
  [
    116,
    'marketingGap',
    'Разница с бюджетом маркетинга',
    '₽',
    'План − факт; отрицательное значение = перерасход',
  ],
  [117, 'cost', 'Себестоимость товара', '₽', 'Текущая O; для нескольких SKU не суммировать, открыть товар'],
  [118, 'commission', 'Комиссия WB', '₽', 'Сумма за период; исправлено ошибочное название строки шаблона'],
  [119, 'acquiring', 'Эквайринг', '₽', 'Сумма за период, не процент; по фактическому коду РНП'],
  [120, 'fees', 'Комиссия WB + эквайринг', '₽', 'Сумма за период'],
  [121, 'forwardLogistics', 'Логистика до клиента', '₽', 'Сумма за период'],
  [122, 'reverseLogistics', 'Обратная логистика', '₽', 'Сумма за период'],
  [123, 'logistics', 'Итоговая логистика', '₽', 'Сумма за период, не на 1 выкуп; по фактическому коду РНП'],
  [null, 'logisticsPerBuyout', 'Логистика на 1 выкуп', '₽', 'Вся логистика / выкупы шт.'],
  [null, 'storage', 'Платное хранение', '₽', 'Фактический расход; в демо вымышленный'],
  [null, 'acceptance', 'Платная приёмка', '₽', 'Фактический расход; в демо вымышленный'],
  [null, 'cogs', 'Себестоимость выкупленных товаров', '₽', 'Текущая стоимость × выкупы'],
  [124, 'roi', 'ROI (в таблице «за день»)', '%', 'Результат за период / себестоимость выкупов за период'],
  [125, 'profitPerSale', 'Результат с 1 продажи (ЧП в таблице)', '₽', 'Результат / выкупы шт.'],
  [
    126,
    'profit',
    'Результат за период (ЧП за день в таблице)',
    '₽',
    'Выручка − себестоимость − комиссии − логистика − хранение − приёмка − весь маркетинг. Без налога',
  ],
])
  add(row, key, label, unit, groups[6], rule);
export const RNP_CATALOG = catalog;
add(
  null,
  'capitalization',
  'Капитализация остатков (склейка)',
  '₽',
  groups[5],
  'Алиас замороженной выручки на складах из РНП по склейке',
);
add(
  null,
  'frozenMoney',
  'Денег заморожено в товаре (склейка)',
  '₽',
  groups[5],
  'Алиас замороженной выручки, а не себестоимости; по формулам склейки',
);
add(
  null,
  'costSum',
  'Себестоимость товара в сумме (склейка)',
  '₽',
  groups[6],
  'Сумма текущих себестоимостей SKU, не себестоимость проданных единиц',
);

export function rnpValues(products, state, period) {
  if (!products.length) return Object.fromEntries(catalog.map((m) => [m.key, null]));
  const sum = (key) => products.reduce((s, p) => s + (p[key] || 0), 0);
  const v = Object.fromEntries(
    [
      'orders',
      'amount',
      'bought',
      'revenue',
      'ads',
      'fees',
      'logistics',
      'cogs',
      'profit',
      'storage',
      'acceptance',
      'externalAds',
      'own',
      'stock',
      'demand',
    ].map((k) => [k, sum(k)]),
  );
  const perProduct = products.map((p) => {
    const artificial = p.days.reduce((s, d) => s + Math.floor(d.orders * 0.03), 0);
    const cancelled = p.days.reduce((s, d) => s + Math.floor((d.orders - d.bought) * 0.8), 0);
    const views = p.orders * 180,
      clicks = p.orders * 7,
      adOrders = p.days.reduce((s, d) => s + Math.floor(d.orders * 0.4), 0);
    return {
      ...p,
      artificial,
      artificialAmount: artificial * p.price,
      cancelled,
      plan: planForPeriod(state, p, period),
      views,
      clicks,
      adOrders,
      adCarts: adOrders * 3,
      toCustomer: p.demand * 3,
      fromCustomer: p.demand,
      sizes: p.cabinet === 'nord' ? 5 : 1,
    };
  });
  const detailSum = (key) => perProduct.reduce((s, p) => s + p[key], 0);
  for (const key of [
    'artificial',
    'artificialAmount',
    'cancelled',
    'plan',
    'views',
    'clicks',
    'adOrders',
    'adCarts',
    'toCustomer',
    'fromCustomer',
    'sizes',
  ])
    v[key] = detailSum(key);
  v.planAmount = perProduct.reduce((s, p) => s + p.plan * p.price, 0);
  v.organic = v.orders - v.artificial;
  v.organicAmount = v.amount - v.artificialAmount;
  v.carts = v.orders * 3;
  v.opens = v.orders * 14;
  v.organicOpens = v.opens - v.clicks;
  v.crCart = ratio(v.carts, v.opens);
  v.crOrder = ratio(v.orders, v.carts);
  v.price = products.length === 1 ? products[0].price : ratio(v.amount, v.orders);
  v.averageCheck = ratio(v.amount, v.orders);
  v.spp = v.price == null ? null : 0.18;
  v.buyerPrice = v.price == null ? null : v.price * 0.82;
  v.rating = 4.7;
  v.drr = ratio(v.ads, v.amount);
  v.drrOrganic = ratio(v.ads, v.organicAmount);
  v.drrAll = ratio(v.ads, v.organicAmount + v.artificialAmount);
  v.drrBuyout = ratio(v.ads, v.revenue);
  v.adSpend = v.ads;
  for (const key of ['adSpend', 'views', 'clicks', 'adCarts', 'adOrders']) {
    const daily = (d) =>
      ({
        adSpend: d.ads,
        views: d.orders * 180,
        clicks: d.orders * 7,
        adOrders: Math.floor(d.orders * 0.4),
        adCarts: Math.floor(d.orders * 0.4) * 3,
      })[key];
    v[key + 'Manual'] = perProduct.reduce(
      (s, p) => s + p.days.reduce((a, d) => a + Math.floor(daily(d) * 0.4), 0),
      0,
    );
    v[key + 'Unified'] = v[key] - v[key + 'Manual'];
  }
  for (const suffix of ['', 'Manual', 'Unified']) {
    v['cpm' + suffix] = ratio(v['adSpend' + suffix] * 1000, v['views' + suffix]);
    v['ctr' + suffix] = ratio(v['clicks' + suffix], v['views' + suffix]);
    v['cpc' + suffix] = ratio(v['adSpend' + suffix], v['clicks' + suffix]);
  }
  v.buyout = ratio(v.bought, v.bought + v.cancelled);
  v.cpo = ratio(v.ads, v.adOrders);
  v.cps = ratio(v.ads, v.adOrders * v.buyout);
  v.ordersPer1000 = ratio(v.orders * 1000, v.views);
  v.organicClickShare = ratio(v.organicOpens, v.opens);
  v.transit = v.toCustomer + v.fromCustomer;
  v.cover = ratio(v.stock, v.demand);
  v.warehouse0 = products.reduce((s, p) => s + Math.floor(p.stock * 0.5), 0);
  v.warehouse1 = products.reduce((s, p) => s + Math.floor(p.stock * 0.3), 0);
  v.warehouse2 = v.stock - v.warehouse0 - v.warehouse1;
  for (const [key, priceKey] of [
    ['frozenCost', 'cost'],
    ['frozenRevenue', 'price'],
  ]) {
    v[key + 'Stock'] = products.reduce((s, p) => s + (p.stock + p.own) * p[priceKey], 0);
    v[key + 'Transit'] = products.reduce((s, p) => s + p.demand * 4 * p[priceKey], 0);
    v[key] = v[key + 'Stock'] + v[key + 'Transit'];
  }
  for (const suffix of ['', 'Stock', 'Transit'])
    v['frozenProfit' + suffix] = v['frozenRevenue' + suffix] - v['frozenCost' + suffix];
  v.capitalization = v.frozenRevenueStock;
  v.frozenMoney = v.frozenRevenue;
  v.costSum = sum('cost');
  v.marketing = v.ads + v.externalAds;
  v.marketingShare = v.amount ? 0.15 : null;
  v.marketingBudget = v.amount * 0.15;
  v.marketingGap = v.marketingBudget - v.marketing;
  v.cost = products.length === 1 ? products[0].cost : null;
  v.acquiring = products.reduce(
    (s, p) => s + p.days.reduce((a, d) => a + Math.round(d.revenue * 0.015), 0),
    0,
  );
  v.commission = v.fees - v.acquiring;
  v.forwardLogistics = v.bought * 80;
  v.reverseLogistics = v.logistics - v.forwardLogistics;
  v.logisticsPerBuyout = ratio(v.logistics, v.bought);
  v.roi = ratio(v.profit, v.cogs);
  v.profitPerSale = ratio(v.profit, v.bought);
  return v;
}

export function rnpPanel(products, state, period, onlyGroups = groups) {
  if (!products.length) return empty('Нет товаров для РНП', 'Измените фильтры.');
  const totals = rnpValues(products, state, period);
  const columns =
    products.length > 1
      ? products.map((p) => ({ title: p.sku, values: rnpValues([p], state, period) }))
      : products[0].days.map((d) => ({
          title: d.date.slice(5),
          values: rnpValues([{ ...products[0], ...d, days: [d] }], state, { from: d.date, to: d.date }),
        }));
  const format = (value, unit) =>
    value == null ? '—' : unit === '%' ? pct(value) : unit === '₽' ? money(value, 2) : num(value, 2);
  return card(
    'Полный РНП',
    'Все строки SKU + показатели кабинета и групп · тестовые данные',
    `<div class="card-body"><p class="muted">Раскройте блок. Итог за период; цены и остатки на ${esc(period.to)}. Проценты пересчитаны, а не сложены. «Заморожено в прибыли» — потенциал до расходов, не фактическая прибыль. Прочерк — показатель неприменим.</p></div>` +
      onlyGroups
        .map(
          (group) =>
            `<details class="rnp-block" ${group === 'Замороженные средства' ? 'open' : ''}><summary>${esc(group)} <small>${catalog.filter((m) => m.group === group).length} показателей</small></summary>${table(
              ['Показатель', 'Итог / снимок', ...columns.map((c) => esc(c.title))],
              catalog
                .filter((m) => m.group === group)
                .map((m) => [
                  `<span title="${esc(m.rule)}">${esc(m.label)}${m.unit ? ', ' + m.unit : ''}</span><small class="metric-definition">${esc(m.rule)}${m.row ? ' · РНП SKU, строка ' + m.row : ''}</small>`,
                  format(totals[m.key], m.unit),
                  ...columns.map((c) => format(c.values[m.key], m.unit)),
                ]),
              'rnp-grid',
            )}</details>`,
        )
        .join(''),
  );
}
