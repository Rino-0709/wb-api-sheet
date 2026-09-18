// Fictional tariff snapshot, never a live WB quotation.
export const UNIT_TARIFF_DATE = '2026-09-18';
export const WAREHOUSES = [
  {
    id: 'koledino',
    name: 'Коледино',
    base: 52,
    liter: 14,
    fbsBase: 58,
    fbsLiter: 15,
    storage: 0.12,
    storageLiter: 0.04,
    acceptance: 2,
  },
  {
    id: 'kazan',
    name: 'Казань',
    base: 44,
    liter: 11,
    fbsBase: 49,
    fbsLiter: 12,
    storage: 0.08,
    storageLiter: 0.03,
    acceptance: 0,
  },
  {
    id: 'elektrostal',
    name: 'Электросталь',
    base: 60,
    liter: 17,
    fbsBase: 65,
    fbsLiter: 18,
    storage: 0.15,
    storageLiter: 0.05,
    acceptance: 3,
  },
  {
    id: 'kotovsk',
    name: 'Котовск',
    base: 46,
    liter: 12,
    fbsBase: 50,
    fbsLiter: 13,
    storage: 0.09,
    storageLiter: 0.03,
    acceptance: 1,
  },
  {
    id: 'samara',
    name: 'Самара',
    base: 48,
    liter: 13,
    fbsBase: 53,
    fbsLiter: 14,
    storage: 0.1,
    storageLiter: 0.04,
    acceptance: 1.5,
  },
  {
    id: 'krasnodar',
    name: 'Краснодар',
    base: 54,
    liter: 15,
    fbsBase: 59,
    fbsLiter: 16,
    storage: 0.11,
    storageLiter: 0.04,
    acceptance: 2.5,
  },
];
export const CATEGORY_RATES = {
  Одежда: { FBO: 23, FBS: 25 },
  Посуда: { FBO: 20, FBS: 22 },
  Декор: { FBO: 19, FBS: 21 },
  Текстиль: { FBO: 21, FBS: 23 },
};
export function unitDefaults(product) {
  return {
    product: product.id,
    category: product.category,
    price: product.price,
    cost: product.cost,
    delivery: 25,
    packaging: 18,
    width: 20,
    length: 25,
    height: 5,
    mode: 'FBO',
    tariffDate: UNIT_TARIFF_DATE,
    warehouse0: 'koledino',
    share0: 100,
    buyout: 85,
    il: 1,
    irp: 0,
    acquiring: 1.5,
    drr: 10,
    spp: 18,
    storageDays: 30,
    tax: 0,
    quantity: 100,
  };
}
export function unitResult(input) {
  const fields = [
    'price',
    'cost',
    'delivery',
    'packaging',
    'width',
    'length',
    'height',
    'buyout',
    'il',
    'irp',
    'acquiring',
    'drr',
    'spp',
    'storageDays',
    'tax',
    'quantity',
  ];
  const n = Object.fromEntries(fields.map((k) => [k, Number(input[k])]));
  if (
    fields.some((k) => input[k] === '' || input[k] == null || !Number.isFinite(n[k]) || n[k] < 0) ||
    ['price', 'width', 'length', 'height', 'buyout', 'il', 'quantity'].some((k) => n[k] <= 0) ||
    ['buyout', 'acquiring', 'drr', 'spp', 'tax'].some((k) => n[k] > 100) ||
    n.irp > 1 ||
    n.il > 100 ||
    ['width', 'length', 'height'].some((k) => n[k] > 1000) ||
    !Number.isSafeInteger(n.quantity) ||
    n.quantity > 10000000 ||
    !Number.isInteger(n.storageDays) ||
    n.storageDays > 3650
  )
    throw new Error('Проверьте числа: габариты, цена и выкуп больше нуля, доли от 0 до 100%.');
  if (!['FBO', 'FBS'].includes(input.mode) || !Object.hasOwn(CATEGORY_RATES, input.category))
    throw new Error('Выберите схему и категорию с тестовым тарифом.');
  if (input.tariffDate !== UNIT_TARIFF_DATE)
    throw new Error(
      'Нет тестовых тарифов на эту дату. Доступен только снимок 18.09.2026; нулём тариф не заменяем.',
    );
  const allocations = [];
  for (let i = 0; i < 6; i++) {
    const id = input[`warehouse${i}`] || '',
      share = Number(input[`share${i}`] || 0);
    if (!Number.isFinite(share) || share < 0 || share > 100 || (!id && share > 0))
      throw new Error('Укажите склад для каждой доли от 0 до 100%.');
    if (!id || share === 0) continue;
    const warehouse = WAREHOUSES.find((w) => w.id === id);
    if (!warehouse || allocations.some((a) => a.id === id))
      throw new Error('Склад неизвестен или повторяется.');
    allocations.push({ ...warehouse, share });
  }
  if (Math.abs(allocations.reduce((s, a) => s + a.share, 0) - 100) > 0.000001)
    throw new Error('Сумма долей складов должна быть 100%.');
  const volume = (n.width * n.length * n.height) / 1000;
  const buyerPrice = n.price * (1 - n.spp / 100);
  const buyout = n.buyout / 100;
  // Template-compatible bases. Coefficients already included in fictional rates.
  const breakdown = allocations.map((w) => {
    const small = volume <= 0.2 ? 23 : volume <= 0.4 ? 26 : volume <= 0.6 ? 29 : volume <= 0.8 ? 30 : 32;
    const forward =
      input.mode === 'FBS'
        ? w.fbsBase + Math.max(0, volume - 1) * w.fbsLiter
        : volume < 1
          ? volume * small
          : w.base + (volume - 1) * w.liter;
    return {
      ...w,
      forward,
      dailyStorage: input.mode === 'FBS' ? 0 : w.storage + Math.max(0, volume - 1) * w.storageLiter,
      acceptanceCost: input.mode === 'FBS' ? 0 : volume * 1.7 * w.acceptance,
    };
  });
  const weighted = (key) => breakdown.reduce((s, w) => s + (w[key] * w.share) / 100, 0);
  const forward = weighted('forward') * n.il + n.price * n.irp;
  const forwardPerBuyout = forward / buyout;
  const reversePerBuyout = (forward * (1 - buyout)) / buyout;
  const logistics = forwardPerBuyout + reversePerBuyout;
  const dailyStorage = weighted('dailyStorage'),
    storage = dailyStorage * n.storageDays;
  const acceptance = weighted('acceptanceCost');
  const fullCost = n.cost + n.delivery + n.packaging;
  const commissionRatio = CATEGORY_RATES[input.category][input.mode] / 100;
  const commission = buyerPrice * commissionRatio,
    acquiring = (buyerPrice * n.acquiring) / 100;
  const ads = (buyerPrice * n.drr) / 100;
  const additional = storage + acceptance + commission + acquiring + ads;
  const afterWb = n.price - logistics - additional;
  // Optional template estimate, not a tax-accounting engine. Negative tax is not an income.
  const tax = (Math.max(0, afterWb) * n.tax) / 100;
  const profitBeforeTax = afterWb - fullCost,
    profit = profitBeforeTax - tax;
  const variable =
    (1 - n.spp / 100) * (commissionRatio + (n.acquiring + n.drr) / 100) + (n.irp * (2 - buyout)) / buyout;
  const denominator = (1 - variable) * (1 - n.tax / 100);
  const fixed = (weighted('forward') * n.il * (2 - buyout)) / buyout + storage + acceptance;
  const breakeven = denominator > 0 ? (fullCost + fixed * (1 - n.tax / 100)) / denominator : null;
  const result = {
    volume,
    buyerPrice,
    fullCost,
    forwardPerBuyout,
    reversePerBuyout,
    logistics,
    dailyStorage,
    storage,
    acceptance,
    commissionRatio,
    commission,
    acquiring,
    ads,
    additional,
    afterWb,
    tax,
    profitBeforeTax,
    profit,
    expenses: n.price - profit,
    margin: profit / n.price,
    roi: fullCost ? profit / fullCost : null,
    markup: fullCost ? (n.price - fullCost) / fullCost : null,
    breakeven,
    quantity: n.quantity,
    batchCost: fullCost * n.quantity,
    batchRevenue: afterWb * n.quantity,
    batchProfit: profit * n.quantity,
    breakdown,
  };
  if (Object.values(result).some((v) => typeof v === 'number' && !Number.isFinite(v)))
    throw new Error('Слишком большие значения для расчёта.');
  return result;
}
