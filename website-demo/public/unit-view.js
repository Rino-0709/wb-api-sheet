import { WAREHOUSES, unitDefaults, unitResult } from './unit.js';
import { esc, num, pct, card, field, selectField, note, table, empty } from './ui.js';
const money = (value) => `${num(value, 2)} ₽`;

export function unitView(c) {
  const p = c.rows[0];
  if (!p) return empty('Нет товаров для расчёта', 'Сбросьте поиск или выберите другой кабинет.');
  const d = unitDefaults(p);
  const number = (key, label, extra = '') =>
    field(key, label, d[key], 'number', `min="0" max="10000000" step="any" required ${extra}`);
  return (
    note(
      'ДЕМО · тарифы вымышленные, снимок 18.09.2026. Структура и базы расчёта перенесены из UNIT-экономики. Это не предложение WB и не налоговый расчёт. Изменения не затрагивают товары, планы и таблицы.',
    ) +
    `<div class="unit-layout">${card(
      'Параметры товара и поставки',
      'Расчёт обновляется без перерисовки формы',
      `<form id="unit-form" class="card-body">
      <div class="form-grid">${selectField(
        'product',
        'Товар',
        c.rows.map((p) => [p.id, p.sku + ' · ' + p.name]),
        p.id,
      )}
      ${selectField(
        'category',
        'Категория · тестовая комиссия',
        [...new Set(c.rows.map((p) => p.category))].map((k) => [k, k]),
        d.category,
      )}
      ${number('cost', 'Закупочная себестоимость, ₽/шт.')}${number('delivery', 'Доставка до WB, ₽/шт.')}${number('packaging', 'Упаковка, ₽/шт.')}
      ${number('width', 'Ширина упаковки, см')}${number('length', 'Длина упаковки, см')}${number('height', 'Высота упаковки, см')}
      ${selectField(
        'mode',
        'Схема продаж',
        [
          ['FBO', 'FBO / FBW · склад WB'],
          ['FBS', 'FBS · склад продавца'],
        ],
        d.mode,
      )}
      ${field('tariffDate', 'Дата тарифного снимка', d.tariffDate, 'date', 'required')}
      </div><h3 class="section-gap">Распределение по складам</h3><p class="muted">До 6 складов, сумма долей 100%. Приёмка выбирается автоматически по складу и дате. Для FBS приёмка и хранение WB равны нулю; расходы своего склада сюда не входят.</p>
      <div class="unit-warehouses">${Array.from({ length: 6 }, (_, i) => `<div class="unit-warehouse">${selectField('warehouse' + i, 'Склад ' + (i + 1), [['', 'Не используется'], ...WAREHOUSES.map((w) => [w.id, `${w.name} · приёмка ×${w.acceptance}`])], d['warehouse' + i] || '')}${field('share' + i, 'Доля, %', i ? 0 : 100, 'number', 'min="0" max="100" step="0.1" required')}</div>`).join('')}</div>
      <h3 class="section-gap">Продажи и расходы</h3><div class="form-grid">
      ${number('price', 'Цена до СПП, ₽')}${number('spp', 'СПП, %')}${number('buyout', 'Процент выкупа, %')}
      ${number('il', 'ИЛ · множитель логистики')}${number('irp', 'ИРП · доля цены, 0…1')}
      ${number('storageDays', 'Срок хранения, дней')}${number('acquiring', 'Эквайринг, %')}${number('drr', 'ДРР, % цены после СПП')}
      ${number('tax', 'Оценка налога по шаблону, %')}${number('quantity', 'Партия: продать все, шт.')}</div>
      <p class="muted section-gap">Логистику вручную вводить не нужно. ИЛ применяется один раз, ИРП — доля цены до СПП. Налог по умолчанию 0; база шаблона — положительная выручка после расходов WB, не автоматически УСН.</p>
      <div class="form-actions"><button class="btn primary" type="submit">Пересчитать</button></div><p class="form-error" role="alert"></p></form>`,
    )}
    ${card('Экономика единицы и партии', 'Одна выкупленная единица · с повторными попытками доставки', `<div class="card-body" id="unit-result" aria-live="polite">${unitMarkup(unitResult(d))}</div>`)}</div>`
  );
}
export function unitMarkup(r) {
  const rows = [
    ['Объём упаковки', num(r.volume, 3) + ' л'],
    ['Цена покупателя после СПП', money(r.buyerPrice)],
    ['Итоговая себестоимость с упаковкой и доставкой', money(r.fullCost)],
    ['Комиссия категории · ' + pct(r.commissionRatio), money(r.commission)],
    ['Эквайринг', money(r.acquiring)],
    ['Прямая логистика / выкуп', money(r.forwardPerBuyout)],
    ['Обратная логистика / выкуп', money(r.reversePerBuyout)],
    ['Логистика всего / выкуп · автоматически', money(r.logistics)],
    ['Платная приёмка / шт.', money(r.acceptance)],
    ['Хранение / день / шт.', money(r.dailyStorage)],
    ['Хранение за выбранный срок / шт.', money(r.storage)],
    ['Реклама / выкуп', money(r.ads)],
    ['Доп. расходы (без логистики и себестоимости)', money(r.additional)],
    ['Выручка после расходов WB (база шаблона)', money(r.afterWb)],
    ['Результат до налога', money(r.profitBeforeTax)],
    ['Оценка налога', money(r.tax)],
    ['Маржинальность', pct(r.margin)],
    ['ROI', r.roi == null ? '—' : pct(r.roi)],
    ['Наценка', r.markup == null ? '—' : pct(r.markup)],
    [
      'Цена безубыточности до СПП',
      r.breakeven == null ? 'Не достигается при этих расходах' : money(r.breakeven),
    ],
    ['Себестоимость партии', money(r.batchCost)],
    ['Выручка партии после расходов WB', money(r.batchRevenue)],
    ['Результат партии после оценки налога', money(r.batchProfit)],
  ];
  return (
    `<div class="mini-label">РЕЗУЛЬТАТ НА ВЫКУП · ТЕСТОВЫЙ РАСЧЁТ</div><div class="big-value ${r.profit < 0 ? 'negative' : 'positive'}">${money(r.profit)}</div>` +
    rows
      .map(
        ([label, value]) =>
          `<div class="setting-row"><span>${esc(label)}</span><strong>${value}</strong></div>`,
      )
      .join('') +
    `<details class="section-gap"><summary>Расшифровка по складам</summary>${table(
      ['Склад', 'Доля', 'В один конец, ₽', 'Хранение, ₽/день', 'Приёмка, ₽/шт.'],
      r.breakdown.map((w) => [
        esc(w.name),
        pct(w.share / 100),
        money(w.forward),
        money(w.dailyStorage),
        money(w.acceptanceCost),
      ]),
    )}</details>
    <p class="muted section-gap">Логистика = (взвешенный тариф × ИЛ + цена до СПП × ИРП) × (2 − выкуп) / выкуп. Возврат принят равным прямому тарифу, как в шаблоне. Доли выкупа здесь 0…1. Комиссия, эквайринг и реклама считаются от цены после СПП; результат — от цены до СПП. Партия предполагает продажу всех ${num(r.quantity)} единиц, а не один цикл заказов. Данные и правила требуют сверки перед реальным запуском.</p>`
  );
}
