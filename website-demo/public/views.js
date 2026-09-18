import {
  CABINETS,
  PERIODS,
  TODAY,
  productMetrics,
  getPlan,
  sumMetrics,
  cashflow,
  unitResult,
} from './model.js';
import {
  esc,
  num,
  money,
  pct,
  short,
  date,
  icon,
  badge,
  button,
  empty,
  card,
  stat,
  productArt,
  productName,
  table,
  progress,
  chart,
  field,
  selectField,
  note,
} from './ui.js';

export const SECTIONS = [
  {
    id: 'overview',
    title: 'Обзор бизнеса',
    nav: 'Обзор',
    icon: 'grid',
    description: 'Главное о вашем бизнесе. Без лишнего шума.',
    tabs: [],
  },
  {
    id: 'analytics',
    title: 'Аналитика',
    icon: 'chart',
    description: 'От общей картины до одного товара. Все показатели рядом.',
    tabs: [
      ['cabinet', 'Кабинет'],
      ['products', 'По товарам'],
      ['groups', 'По группам'],
      ['abc', 'ABC-XYZ'],
      ['prices', 'Цены и СПП'],
      ['heatmap', 'Тепловая карта'],
    ],
  },
  {
    id: 'products',
    title: 'Товары',
    icon: 'box',
    description: 'Ваш ассортимент, себестоимость и параметры в одном месте.',
    tabs: [
      ['catalog', 'Каталог'],
      ['groups', 'Группы'],
      ['costs', 'Себестоимость'],
      ['parameters', 'Параметры'],
    ],
  },
  {
    id: 'marketing',
    title: 'Маркетинг',
    icon: 'megaphone',
    description: 'Не просто тратить на рекламу. Понимать её результат.',
    tabs: [
      ['campaigns', 'Кампании'],
      ['expenses', 'Расходы'],
      ['drr', 'ДРР'],
      ['external', 'Внешние размещения'],
      ['adjustments', 'Корректировки'],
    ],
  },
  {
    id: 'stocks',
    title: 'Склад и поставки',
    icon: 'warehouse',
    description: 'Достаточно товара сегодня. Понятный план на завтра.',
    tabs: [
      ['balances', 'Остатки'],
      ['own', 'Свой склад / ФФ'],
      ['recommendations', 'Рекомендации'],
      ['supplies', 'План поставок'],
    ],
  },
  {
    id: 'planning',
    title: 'Планирование',
    icon: 'calendar',
    description: 'Превратите ожидания в измеримые цели.',
    tabs: [
      ['plans', 'Планы'],
      ['plan-fact', 'План-факт'],
      ['scenarios', 'Сценарии'],
      ['unit', 'Юнит-экономика'],
    ],
  },
  {
    id: 'finance',
    title: 'Финансы',
    icon: 'wallet',
    description: 'Отделяем деньги от прибыли. Видим, что остаётся.',
    tabs: [
      ['operations', 'Операции'],
      ['cashflow', 'ДДС'],
      ['pnl', 'ОПиУ'],
      ['reconciliation', 'Сверка WB'],
      ['dictionaries', 'Справочники'],
    ],
  },
  {
    id: 'ai',
    title: 'ИИ-аналитик',
    icon: 'sparkle',
    description: 'От цифр к гипотезам, от гипотез к решениям.',
    tabs: [
      ['questions', 'Задать вопрос'],
      ['history', 'История разборов'],
    ],
  },
  {
    id: 'tasks',
    title: 'Задачи и уведомления',
    nav: 'Задачи',
    icon: 'tasks',
    description: 'Чтобы важное не оставалось только на графиках.',
    tabs: [
      ['board', 'Задачи'],
      ['alerts', 'Уведомления'],
    ],
  },
  {
    id: 'team',
    title: 'Команда',
    icon: 'users',
    description: 'Общее пространство. Понятная ответственность.',
    tabs: [],
  },
  {
    id: 'subscription',
    title: 'Подписка',
    icon: 'crown',
    description: 'Инструменты, которые растут вместе с бизнесом.',
    tabs: [],
  },
  {
    id: 'settings',
    title: 'Настройки',
    icon: 'settings',
    description: 'Кабинеты, источники и правила вашего пространства.',
    tabs: [
      ['cabinets', 'Кабинеты'],
      ['sources', 'Источники'],
      ['preferences', 'Предпочтения'],
    ],
  },
  {
    id: 'help',
    title: 'Помощь',
    icon: 'help',
    description: 'Короткий маршрут по возможностям прототипа.',
    tabs: [],
  },
];

const cabinetName = (id) => CABINETS.find((c) => c.id === id)?.short || 'Все кабинеты';
const link = (label, route) => `<a class="btn small ghost" href="#${route}">${label}${icon('arrow')}</a>`;
const delta = (a, b) => (b ? (a - b) / b : 0);
function stats(c) {
  return `<div class="stats">${stat('Заказы, ₽', money(c.total.amount), delta(c.total.amount, c.previous.amount), 'box')}${stat('Выкупы, ₽', money(c.total.revenue), delta(c.total.revenue, c.previous.revenue), 'wallet')}${stat('Рекламные расходы', money(c.total.ads), delta(c.total.ads, c.previous.ads), 'megaphone')}${stat('Маржинальный результат', money(c.total.profit), delta(c.total.profit, c.previous.profit), 'chart', 'featured')}</div>`;
}
function reportTable(c, rows = c.rows, full = false) {
  return table(
    [
      'Товар',
      `Заказы ${button('↕', 'sort', '', 'ghost small')}`,
      'Выкупы',
      'ДРР, заказы',
      'Марж. результат',
      ...(full ? ['Запас, дни', 'Сегмент'] : []),
    ],
    rows.map((p) => [
      productName(p),
      `<strong>${money(p.amount)}</strong><br><small>${num(p.orders)} шт.</small>`,
      money(p.revenue),
      `<span class="${p.drr > 0.15 ? 'negative' : ''}">${pct(p.drr)}</span>`,
      `<span class="positive">${money(p.profit)}</span>`,
      ...(full ? [badge(`${p.cover} дн.`, p.cover < 10 ? 'orange' : 'green'), badge(p.segment)] : []),
    ]),
  );
}
function dynamicChart(c) {
  const key = c.chartMode === 'revenue' ? 'revenue' : 'amount';
  const days =
    c.rows[0]?.days.map((d, i) => ({
      date: d.date,
      value: c.rows.reduce((s, p) => s + p.days[i][key], 0),
    })) || [];
  return card(
    'Динамика продаж',
    'По дням · выбранный период',
    `<div class="card-body"><div class="chart-summary"><strong>${money(c.total[key])}</strong>${badge(`${c.total.orders ? pct(delta(c.total[key], c.previous[key])) : '0%'} к сравнению`)}</div>${chart(
      days.map((d) => d.value),
      days.map((d) => date(d.date)),
    )}<div class="legend"><span><i></i>${key === 'amount' ? 'Сумма заказов' : 'Сумма выкупов'}</span><span>Наведите на точку для деталей</span></div></div>`,
    `<div class="segmented"><button data-action="chart-mode" data-value="amount" class="${key === 'amount' ? 'active' : ''}">Заказы</button><button data-action="chart-mode" data-value="revenue" class="${key === 'revenue' ? 'active' : ''}">Выкупы</button></div>`,
  );
}
function attention(c) {
  const low = c.rows.filter((p) => p.cover < 10);
  return card(
    'В фокусе сегодня',
    'Сначала то, что влияет на результат',
    `<div class="attention-list"><div class="attention"><span class="attention-icon">${icon('warehouse')}</span><div><strong>${low.length} товара требуют пополнения</strong><p>${
      low.length
        ? esc(
            low
              .map((p) => p.name)
              .slice(0, 2)
              .join(', '),
          )
        : 'Запаса достаточно по всем товарам'
    }</p><a href="#stocks/recommendations">К поставкам ${icon('arrow')}</a></div></div><div class="attention"><span class="attention-icon">${icon('megaphone')}</span><div><strong>Проверить рекламную нагрузку</strong><p>Сравните ДРР товаров с ориентиром 15%.</p><a href="#marketing/drr">Посмотреть ДРР ${icon('arrow')}</a></div></div><div class="attention"><span class="attention-icon green">${icon('calendar')}</span><div><strong>Сентябрь идёт по плану?</strong><p>Сопоставьте факт и ожидаемый темп продаж.</p><a href="#planning/plan-fact">Открыть план-факт ${icon('arrow')}</a></div></div></div>`,
    badge('3 сигнала', 'gray'),
  );
}

function overview(c) {
  const leaders = [...c.rows].sort((a, b) => b.amount - a.amount).slice(0, 5);
  const topTasks = c.state.tasks
    .filter((t) => t.status !== 'done' && (c.cabinet === 'all' || t.cabinet === c.cabinet))
    .slice(0, 3);
  return (
    stats(c) +
    `<div class="dashboard-grid">${dynamicChart(c)}${attention(c)}</div><section class="ai-banner"><div class="ai-symbol">${icon('sparkle')}</div><div><h3>Посмотрим на бизнес чуть глубже?<span class="ai-tag">ДЕМО ИИ</span></h3><p>Разберите рост заказов, рекламную нагрузку и риски остатков в одном диалоге.</p></div><a class="btn small" href="#ai/questions">Спросить аналитика ${icon('arrow')}</a></section><div class="dashboard-grid">${card('Товары, которые делают результат', 'Топ-5 по сумме заказов', reportTable(c, leaders), link('Все товары', 'analytics/products'))}${card('Ближайшие задачи', 'От наблюдения к действию', `<div class="attention-list">${topTasks.map((t) => `<div class="attention"><span class="attention-icon green">${icon('tasks')}</span><div><strong>${esc(t.title)}</strong><p>${esc(t.owner)} · до ${date(t.due)}</p><a href="#tasks/board">Перейти к задаче ${icon('arrow')}</a></div></div>`).join('') || empty('Всё под контролем', 'Открытых задач нет.')}</div>`, link('Все', 'tasks/board'))}</div>`
  );
}
function analytics(c) {
  if (c.tab === 'cabinet') {
    const funnel = card(
      'Воронка спроса',
      'Синтетический пример',
      `<div class="card-body"><div class="bar-list">${[
        ['Переходы в карточку', c.total.orders * 14, 100],
        ['Добавления в корзину', c.total.orders * 3, 66],
        ['Заказы', c.total.orders, 38],
        ['Выкупы', c.total.bought, 30],
      ]
        .map(
          ([label, value, width]) =>
            `<div class="bar-row"><div class="bar-info"><span>${label}</span><strong>${num(value)}</strong></div><div class="bar-track"><span style="width:${width}%"></span></div></div>`,
        )
        .join('')}</div></div>`,
    );
    const metrics = [
      ['Спрос', 'Заказы', `${num(c.total.orders)} шт.`, 'Сумма заказанных единиц'],
      ['Продажи', 'Выкупы', money(c.total.revenue), 'Выкупленные единицы × цена'],
      ['Продажи', 'Доля выкупа', pct(c.total.bought / c.total.orders), 'Демонстрационная оценка периода'],
      ['Реклама', 'ДРР от заказов', pct(c.total.ads / c.total.amount), 'Реклама / сумма заказов'],
      ['Экономика', 'Себестоимость', money(c.total.cogs), 'Текущая стоимость × выкупы'],
      ['Экономика', 'Комиссия и эквайринг', money(c.total.fees), '23% от выручки в демо'],
      ['Экономика', 'Логистика', money(c.total.logistics), '95 ₽ на выкуп в демо'],
      ['Экономика', 'Маржинальный результат', money(c.total.profit), 'До налогов и общих расходов'],
    ];
    return (
      stats(c) +
      `<div class="dashboard-grid">${dynamicChart(c)}${funnel}</div>` +
      card(
        'Все показатели кабинета',
        'РНП · сумма за выбранный период',
        table(['Блок', 'Показатель', 'Значение', 'Как считаем'], metrics),
      )
    );
  }
  if (c.tab === 'products')
    return (
      stats(c) +
      card(
        'Результаты по товарам',
        `${c.rows.length} вариантов · нажмите на название для подробностей`,
        reportTable(c, c.rows, true),
        button('CSV', 'export', 'download'),
      )
    );
  if (c.tab === 'groups') return groupView(c, true);
  if (c.tab === 'abc') {
    const filtered = c.segment ? c.rows.filter((p) => p.segment === c.segment) : c.rows;
    return (
      note(
        'Классы заданы для демонстрации интерфейса. Это не вычисленный ABC-XYZ и не рекомендация по реальному ассортименту.',
      ) +
      `<div class="dashboard-grid">${card('Матрица ассортимента', 'Нажмите на ячейку, чтобы отфильтровать товары', `<div class="matrix"><span></span>${['X · стабильный', 'Y · переменный', 'Z · нерегулярный'].map((t) => `<span class="matrix-label">${t}</span>`).join('')}${['A', 'B', 'C'].map((a) => `<span class="matrix-label">${a}</span>${['X', 'Y', 'Z'].map((x) => `<button data-action="segment" data-value="${a + x}" class="${c.segment === a + x ? 'active' : ''}">${c.rows.filter((p) => p.segment === a + x).length}<small>${a + x}</small></button>`).join('')}`).join('')}</div>`, button('Сбросить', 'segment', '', 'small', 'data-value=""'))}${card('Как читать матрицу', 'Отдельно ценность и предсказуемость', `<div class="article"><h3>AX — устойчивое ядро</h3><p>Товары с большим вкладом и стабильным спросом. Для них особенно важна доступность.</p><h3>CZ — внимание к контексту</h3><p>Низкий вклад не означает, что товар нужно убрать. Проверьте новизну, сезонность и наличие.</p>${badge('Тестовая классификация', 'orange')}</div>`)}</div>${card(c.segment ? `Сегмент ${esc(c.segment)}` : 'Все сегменты', `${filtered.length} товаров`, reportTable(c, filtered, true))}`
    );
  }
  if (c.tab === 'prices')
    return `<div class="dashboard-grid">${dynamicChart(c)}${card('Цена и скидка покупателя', 'Разные базы цены не смешиваются', `<div class="article"><h3>Средняя цена заказа</h3><div class="big-value">${money(c.total.amount / c.total.orders)}</div><p class="section-gap">СПП в этом прототипе: условные 18%. Цена сделки и снимок карточки в рабочем сайте будут отдельными показателями.</p>${badge('Показаны вымышленные цены', 'gray')}</div>`)}</div>${card(
      'Мониторинг цен',
      'База продавца и условная цена покупателя',
      table(
        ['Товар', 'Цена продавца', 'СПП, демо', 'Цена покупателя', 'Заказы'],
        c.rows.map((p) => [
          productName(p),
          money(p.price),
          '18%',
          money(Math.round(p.price * 0.82)),
          num(p.orders),
        ]),
      ),
    )}`;
  return card(
    'Когда покупают ваши товары',
    'День недели × час · московское время · синтетические события',
    `<div class="heat-scroll"><div class="heatmap"><span></span>${Array.from({ length: 24 }, (_, h) => `<span class="heat-label">${h}</span>`).join('')}${[
      'Пн',
      'Вт',
      'Ср',
      'Чт',
      'Пт',
      'Сб',
      'Вс',
    ]
      .map(
        (d, i) =>
          `<span class="heat-label">${d}</span>${Array.from({ length: 24 }, (_, h) => {
            const n = Math.round(
              ((Math.sin((h - 9) / 5) + 1.15) * (((i + 3) % 5) + 3) * c.rows.length * c.period.days) / 18,
            );
            return `<button class="heat-cell" data-action="heat" data-value="${d}, ${h}:00 · ${n} заказов (демо)" style="background:rgba(96,139,63,${0.05 + Math.min(n / 200, 0.8)})" aria-label="${d} ${h}:00, ${n} заказов">${n}</button>`;
          }).join('')}`,
      )
      .join(
        '',
      )}</div><div class="legend"><span>Меньше</span>${[0.1, 0.3, 0.5, 0.7, 0.9].map((v) => `<i style="width:20px;height:12px;border-radius:3px;background:rgba(96,139,63,${v})"></i>`).join('')}<span>Больше заказов</span></div></div>`,
  );
}
function groupView(c, analyticsMode = false) {
  const names = [...new Set(c.rows.map((p) => p.group))];
  if (!names.length) return empty('Группы не найдены', 'Измените кабинет или сбросьте поиск товара.');
  return `<div class="triple-grid">${names
    .map((name) => {
      const rows = c.rows.filter((p) => p.group === name);
      return `<section class="card group-tile">${badge(analyticsMode ? 'Аналитическая группа' : 'Пользовательская группа', 'gray')}<div class="group-art">${rows
        .slice(0, 4)
        .map((p) => `<span class="thumb">${productArt(p)}</span>`)
        .join(
          '',
        )}</div><h3>${esc(name)}</h3><p>${rows.length} товара · ${money(sumMetrics(rows).amount)} заказов</p>${button('Посмотреть состав', 'group', 'arrow', 'small', `data-value="${esc(name)}"`)}</section>`;
    })
    .join('')}</div>`;
}
function products(c) {
  if (c.tab === 'groups') return groupView(c);
  if (c.tab === 'costs')
    return (
      note(
        'Попробуйте изменить себестоимость. Демонстрационная маржа пересчитается во всех разделах, изменения сохранятся только в вашем браузере.',
      ) +
      card(
        'Текущая себестоимость',
        'Аналог столбца O в «Мои товары»',
        table(
          ['Товар', 'Кабинет', 'Себестоимость, ₽', 'Выкупы, шт.', 'Маржинальный результат'],
          c.rows.map((p) => [
            productName(p),
            cabinetName(p.cabinet),
            `<input class="inline-edit" aria-label="Себестоимость ${esc(p.name)}" type="number" min="0" max="10000000" step="0.01" data-cost="${p.id}" value="${p.cost}">`,
            num(p.bought),
            money(p.profit),
          ]),
        ),
      )
    );
  if (c.tab === 'parameters')
    return card(
      'Параметры пополнения',
      'Пример логистических настроек',
      table(
        ['Товар', 'Единиц в коробе', 'Срок, дней', 'Свой склад', 'Настройки'],
        c.rows.map((p) => [
          productName(p),
          p.box,
          p.lead,
          `${num(p.own)} шт.`,
          button('Изменить', 'edit-product', 'edit', 'small', `data-id="${p.id}"`),
        ]),
      ),
    );
  return card(
    'Каталог товаров',
    `${c.rows.length} товаров · ${c.cabinet === 'all' ? 'два демонстрационных кабинета' : cabinetName(c.cabinet)}`,
    table(
      ['Товар', 'Кабинет', 'Группа', 'Цена', 'Себестоимость', 'Статус', ''],
      c.rows.map((p) => [
        productName(p),
        badge(cabinetName(p.cabinet), 'gray'),
        esc(p.group),
        money(p.price),
        money(p.cost),
        badge(p.active ? 'Активен' : 'В архиве', p.active ? 'green' : 'gray'),
        button('Изменить', 'edit-product', 'edit', 'small', `data-id="${p.id}"`),
      ]),
    ),
    button('CSV', 'export', 'download'),
  );
}
function marketing(c) {
  const drr = c.total.amount ? c.total.ads / c.total.amount : 0;
  const head = `<div class="stats three">${stat('Расходы на рекламу', money(c.total.ads), null, 'megaphone', '', 'за выбранный период')}${stat('ДРР от суммы заказов', pct(drr), null, 'chart', '', 'условный ориентир: 15%')}${stat('Стоимость заказа', money(c.total.ads / c.total.orders), null, 'box', '', 'расходы / все заказы')}</div>`;
  if (c.tab === 'external')
    return (
      head +
      card(
        'Внешние размещения',
        'Данные не отправляются в рекламные кабинеты',
        table(
          ['Размещение', 'Кабинет', 'Площадка', 'Бюджет', 'Статус'],
          c.state.placements
            .filter((p) => c.cabinet === 'all' || p.cabinet === c.cabinet)
            .map((p) => [
              esc(p.name),
              cabinetName(p.cabinet),
              esc(p.channel),
              money(p.amount),
              badge(p.status, p.status === 'Завершено' ? 'green' : 'orange'),
            ]),
        ),
        button('Размещение', 'add-placement', 'plus', 'primary'),
      )
    );
  if (c.tab === 'adjustments')
    return (
      note(
        'Это только учёт ручных корректировок. Прототип не создаёт заказы, отзывы или действия на маркетплейсе.',
      ) +
      card(
        'Корректировки качества аналитики',
        'Исходные данные не переписываются',
        table(
          ['Товар', 'Дата', 'Тип', 'Количество', 'Причина'],
          c.rows
            .slice(0, 3)
            .map((p, i) => [
              productName(p),
              '10.09.2026',
              i ? 'Раздача' : 'Тестовый заказ',
              i + 1,
              'Демонстрационная запись',
            ]),
        ),
      )
    );
  if (c.tab === 'drr')
    return (
      head +
      card(
        'Рекламная нагрузка по товарам',
        'База ДРР: сумма заказов, не выручка выкупов',
        `<div class="card-body"><div class="bar-list">${[...c.rows]
          .sort((a, b) => b.drr - a.drr)
          .map(
            (p) =>
              `<div class="bar-row"><div class="bar-info"><span>${esc(p.name)}</span><strong class="${p.drr > 0.15 ? 'negative' : ''}">${pct(p.drr)}</strong></div><div class="bar-track"><span class="${p.drr > 0.15 ? 'orange' : ''}" style="width:${p.drr * 400}%"></span></div></div>`,
          )
          .join('')}</div></div>`,
      )
    );
  if (c.tab === 'expenses')
    return (
      head +
      `<div class="dashboard-grid">${card('Расходы по дням', 'Вымышленная динамика', `<div class="card-body">${chart(c.rows[0]?.days.map((d, i) => c.rows.reduce((s, p) => s + p.days[i].ads, 0)) || [], c.rows[0]?.days.map((d) => date(d.date)) || [])}</div>`)}${card(
        'Структура бюджета',
        'Иллюстрация распределения',
        `<div class="article"><div class="bar-list">${[
          ['Поиск', 0.54],
          ['Каталог', 0.28],
          ['Рекомендации', 0.18],
        ]
          .map(
            ([n, v]) =>
              `<div class="bar-row"><div class="bar-info"><span>${n}</span><b>${money(c.total.ads * v)}</b></div><div class="bar-track"><span style="width:${v * 100}%"></span></div></div>`,
          )
          .join('')}</div></div>`,
      )}</div>`
    );
  return (
    head +
    card(
      'Кампании Wildberries',
      'Просмотр без управления ставками и бюджетами',
      table(
        ['Кампания / товар', 'Тип', 'Расходы', 'Клики, демо', 'CPC, демо', 'ДРР', 'Статус'],
        c.rows
          .slice(0, 8)
          .map((p, i) => [
            productName(p),
            i % 2 ? 'Поиск' : 'Автоматическая',
            money(p.ads),
            num(Math.round(p.orders * 4.2)),
            money(p.ads / (p.orders * 4.2)),
            pct(p.drr),
            badge('Активна'),
          ]),
      ),
    )
  );
}

function stocks(c) {
  if (c.tab === 'supplies')
    return card(
      'План поставок',
      'Только локальные черновики, без бронирования WB',
      table(
        ['Товар', 'Склад назначения', 'Количество', 'Отгрузка', 'Статус', 'Действие'],
        c.state.supplies
          .filter((s) => c.cabinet === 'all' || s.cabinet === c.cabinet)
          .map((s) => {
            const p = c.state.products.find((p) => p.id === s.product);
            return [
              productName(p),
              esc(s.warehouse),
              `${num(s.qty)} шт.`,
              date(s.date),
              badge(
                s.status === 'draft' ? 'Черновик' : 'Подтверждён',
                s.status === 'draft' ? 'orange' : 'green',
              ),
              s.status === 'draft'
                ? button('Подтвердить', 'confirm-supply', 'check', 'small', `data-id="${s.id}"`)
                : '<small>Не отправлен в WB</small>',
            ];
          }),
      ),
      button('Создать поставку', 'add-supply', 'plus', 'primary'),
    );
  if (c.tab === 'recommendations')
    return (
      note(
        'Предложения рассчитаны для демо: спрос на 30 дней минус остаток WB и свой склад, с округлением до короба. Это не реальные рекомендации для закупки.',
      ) +
      card(
        'Что пополнить в первую очередь',
        'Горизонт 30 дней · кратность короба учтена',
        table(
          ['Товар', 'Покрытие WB', 'Рекомендация', 'Коробов', 'Стоимость закупки', ''],
          [...c.rows]
            .sort((a, b) => a.cover - b.cover)
            .map((p) => {
              const need = Math.max(0, Math.ceil((p.demand * 30 - p.stock - p.own) / p.box) * p.box);
              return [
                productName(p),
                badge(`${p.cover} дней`, p.cover < 10 ? 'orange' : 'green'),
                `${need} шт.`,
                Math.ceil(need / p.box),
                money(need * p.cost),
                button(
                  'В план',
                  'add-supply',
                  'plus',
                  'small',
                  `data-id="${p.id}" data-qty="${need || p.box}"`,
                ),
              ];
            }),
        ),
      )
    );
  const own = c.tab === 'own';
  return `<div class="stats three">${stat(own ? 'На своём складе' : 'На складах WB', `${num(c.rows.reduce((s, p) => s + (own ? p.own : p.stock), 0))} шт.`, null, 'warehouse', '', 'снимок на 18 сентября')}${stat('Стоимость запаса', money(c.rows.reduce((s, p) => s + (own ? p.own : p.stock) * p.cost, 0)), null, 'wallet', '', 'по текущей себестоимости')}${stat('Риск дефицита', `${c.rows.filter((p) => p.cover < 10).length} товара`, null, 'clock', '', 'менее 10 дней на WB')}</div>${card(
    own ? 'Собственный склад и фулфилмент' : 'Остатки товаров',
    own ? 'Введите фактический остаток в демо' : 'Снимки не суммируются по дням',
    table(
      [
        'Товар',
        own ? 'Свой склад, шт.' : 'WB, шт.',
        'Свой склад / ФФ',
        'В пути, демо',
        'Покрытие WB',
        'Статус',
      ],
      c.rows.map((p) => [
        productName(p),
        own
          ? `<input class="inline-edit" type="number" min="0" max="1000000" step="1" data-stock="${p.id}" value="${p.own}" aria-label="Остаток ${esc(p.name)}">`
          : num(p.stock),
        num(p.own),
        num(Math.round(p.demand * 3)),
        `${p.cover} дней`,
        badge(p.cover < 10 ? 'Пополнить' : 'В норме', p.cover < 10 ? 'orange' : 'green'),
      ]),
    ),
  )}`;
}

function planning(c) {
  if (c.tab === 'unit') {
    const p = c.rows[0] || c.state.products[0];
    const result = unitResult({
      price: p.price,
      cost: p.cost,
      commission: 23,
      buyout: 85,
      logistics: 95,
      ads: 200,
    });
    return (
      note(
        'Сценарий до налогов и общехозяйственных расходов. Изменение параметров не меняет цену WB или себестоимость товара.',
      ) +
      `<div class="equal-grid">${card('Что будет, если…', 'Измените параметры и пересчитайте', `<form id="unit-form" class="card-body"><div class="form-grid">${field('price', 'Цена продажи, ₽', p.price, 'number', 'min="1" max="10000000" step="0.01" required')}${field('cost', 'Себестоимость, ₽', p.cost, 'number', 'min="0" max="10000000" step="0.01" required')}${field('commission', 'Комиссия и эквайринг, %', 23, 'number', 'min="0" max="99" step="0.1" required')}${field('buyout', 'Ожидаемый выкуп, %', 85, 'number', 'min="1" max="100" required')}${field('logistics', 'Логистика на заказ, ₽', 95, 'number', 'min="0" max="1000000" required')}${field('ads', 'Реклама на выкуп, ₽', 200, 'number', 'min="0" max="1000000" required')}</div><div class="form-actions"><button class="btn primary" type="submit">Пересчитать сценарий ${icon('arrow')}</button></div><p class="form-error" role="alert"></p></form>`)}${card('Экономика одной единицы', 'Ожидаемые значения сценария', `<div class="card-body" id="unit-result">${unitMarkup(result)}</div>`)}</div>`
    );
  }
  if (c.tab === 'scenarios')
    return `<div class="triple-grid">${[
      ['Осторожный', 0.8, 'Снизить риск избыточного запаса'],
      ['Базовый', 1, 'Сохранить текущий темп'],
      ['Рост', 1.3, 'Проверить потенциал расширения'],
    ]
      .map(
        ([name, f, desc]) =>
          `<section class="card pricing"><span class="mini-label">СЕНТЯБРЬ 2026</span><h3>${name}</h3><div class="price">${num(c.rows.reduce((s, p) => s + Math.round(p.demand * 36 * f), 0))} <small>шт.</small></div><p class="muted">${desc}</p><ul><li>${icon('check')}Цель рассчитана на 30 дней</li><li>${icon('check')}Отдельный черновик, не факт</li></ul>${button('Применить к черновику', 'scenario', 'arrow', 'primary', `data-value="${f}"`)}</section>`,
      )
      .join('')}</div>`;
  if (c.tab === 'plan-fact')
    return (
      note(
        'План-факт показан за 1–18 сентября независимо от общего фильтра периода. План месяца: сентябрь, 30 дней.',
      ) +
      card(
        'Идём ли мы к цели?',
        'Факт сравнивается с планом на прошедшие 18 дней',
        table(
          ['Товар', 'План месяца', 'План на дату', 'Факт на дату', 'Выполнение', 'Прогноз месяца'],
          c.rows.map((p) => {
            const plan = getPlan(c.state, p),
              fact = productMetrics(p, PERIODS.month).orders;
            return [
              productName(p),
              num(plan.total),
              num(plan.days.slice(0, 18).reduce((a, b) => a + b, 0)),
              num(fact),
              `${pct(fact / (plan.total || 1))}${progress((fact / (plan.total || 1)) * 100)}`,
              badge(`${num(Math.round((fact / 18) * 30))} шт.`, 'gray'),
            ];
          }),
        ),
      )
    );
  return (
    note(
      'Сентябрь 2026 · 30 дней. Введите план на месяц или измените отдельный день. Публикация здесь только демонстрационная, ничего не уйдёт в Google.',
    ) +
    card(
      'План продаж на сентябрь',
      'Каждая строка: месяц = сумма всех дней',
      table(
        ['Товар', 'План, шт.', 'Статус', ...Array.from({ length: 30 }, (_, i) => `${i + 1} сен.`)],
        c.rows.map((p) => {
          const plan = getPlan(c.state, p);
          return [
            productName(p),
            `<input data-plan-total="${p.id}" type="number" value="${plan.total}" min="0" max="10000000" step="1" aria-label="План месяца ${esc(p.name)}">`,
            badge(
              plan.status === 'published' ? 'Опубликован' : 'Черновик',
              plan.status === 'published' ? 'green' : 'orange',
            ),
            ...plan.days.map(
              (n, i) =>
                `<input data-plan-day="${p.id}" data-day="${i}" type="number" min="0" max="1000000" step="1" value="${n}" aria-label="${i + 1} сентября ${esc(p.name)}">`,
            ),
          ];
        }),
        'plan-grid',
      ),
      button('Опубликовать план', 'publish-plan', 'check', 'primary'),
    )
  );
}
export function unitMarkup(r) {
  return `<div class="mini-label">МАРЖИНАЛЬНЫЙ РЕЗУЛЬТАТ НА ВЫКУП</div><div class="big-value ${r.profit < 0 ? 'negative' : 'positive'}">${money(r.profit)}</div><div class="setting-row"><span>Маржинальность</span><strong>${pct(r.margin)}</strong></div><div class="setting-row"><span>Расходы на единицу</span><strong>${money(r.expenses)}</strong></div><div class="setting-row"><span>Цена безубыточности</span><strong>${money(r.breakeven)}</strong></div><p class="muted section-gap" style="font-size:11px;line-height:1.7">Цена − себестоимость − комиссия − логистика / доля выкупа − реклама. Упрощённая демонстрационная модель.</p>`;
}

function finance(c) {
  const cf = cashflow(c.state, c.cabinet, c.period);
  if (c.tab === 'operations') {
    const rows = c.state.operations
      .filter(
        (o) =>
          (c.cabinet === 'all' || o.cabinet === c.cabinet) &&
          o.date >= c.period.from &&
          o.date <= c.period.to,
      )
      .sort((a, b) => b.date.localeCompare(a.date));
    return (
      note(
        'Добавьте тестовый платёж и проведите его: он попадёт в ДДС. Выплата WB или закупка не превращается автоматически в доход/расход ОПиУ.',
      ) +
      card(
        'Журнал операций',
        'Движение денег · отдельный учёт начислений будет в рабочем API',
        table(
          ['Дата', 'Назначение', 'Статья', 'Кабинет', 'Сумма', 'Статус', ''],
          rows.map((o) => [
            date(o.date),
            esc(o.note),
            esc(o.category),
            cabinetName(o.cabinet),
            `<span class="${o.type === 'in' ? 'positive' : 'negative'}">${o.type === 'in' ? '+' : '−'}${money(o.amount)}</span>`,
            badge(
              o.status === 'posted' ? 'Проведено' : o.status === 'reversed' ? 'Сторно' : 'Черновик',
              o.status === 'posted' ? 'green' : 'gray',
            ),
            o.status === 'draft'
              ? button('Провести', 'post-operation', 'check', 'small', `data-id="${o.id}"`)
              : o.status === 'posted'
                ? button('Сторно', 'reverse-operation', '', 'ghost small', `data-id="${o.id}"`)
                : '',
          ]),
        ),
        button('Операция', 'add-operation', 'plus', 'primary'),
      )
    );
  }
  if (c.tab === 'cashflow')
    return `<div class="stats">${stat('На начало периода', money(cf.opening), null, 'wallet', '', 'фактический остаток')}${stat('Поступления', money(cf.inflow), null, 'up', '', 'проведённые операции')}${stat('Выплаты', money(cf.outflow), null, 'download', '', 'проведённые операции')}${stat('На конец периода', money(cf.closing), null, 'wallet', 'featured', 'начало + приход − расход')}</div><div class="dashboard-grid">${card('Денежный поток', 'Остаток на конец каждого дня', `<div class="card-body">${chart(c.rows[0]?.days.map((d) => cf.opening + cf.rows.filter((o) => o.date <= d.date).reduce((s, o) => s + (o.type === 'in' ? o.amount : -o.amount), 0)) || [], c.rows[0]?.days.map((d) => date(d.date)) || [])}</div>`)}${card('Деньги ≠ прибыль', 'Почему сумма на счёте другая', `<div class="article"><h3>Выплата WB</h3><p>Поступление денег, но не новая продажа.</p><h3>Закупка партии</h3><p>Деньги ушли сейчас. В ОПиУ себестоимость относится к проданным единицам.</p>${link('Открыть ОПиУ', 'finance/pnl')}</div>`)}</div>${card(
      'ДДС по статьям',
      'Проведённые платежи выбранного периода',
      table(
        ['Статья', 'Поступления', 'Выплаты', 'Чистый поток'],
        [...new Set(cf.rows.map((o) => o.category))].map((cat) => {
          const rows = cf.rows.filter((o) => o.category === cat),
            income = rows.filter((o) => o.type === 'in').reduce((s, o) => s + o.amount, 0),
            expense = rows.filter((o) => o.type === 'out').reduce((s, o) => s + o.amount, 0);
          return [esc(cat), money(income), money(expense), money(income - expense)];
        }),
      ),
    )}`;
  if (c.tab === 'pnl') {
    const overhead = Math.round(c.total.revenue * 0.045),
      payroll = Math.round(c.total.revenue * 0.055),
      net = c.total.profit - overhead - payroll;
    const lines = [
      ['Выручка от выкупов', c.total.revenue, 'total'],
      ['Себестоимость проданных товаров', -c.total.cogs, ''],
      ['Комиссии и эквайринг', -c.total.fees, ''],
      ['Логистика', -c.total.logistics, ''],
      ['Реклама', -c.total.ads, ''],
      ['Маржинальный результат', c.total.profit, 'total'],
      ['ФОТ · условное начисление', -payroll, ''],
      ['Общехозяйственные расходы · оценка', -overhead, ''],
      ['Результат до налогов', net, 'total'],
    ];
    return (
      note(
        'Демонстрационный управленческий ОПиУ. ФОТ и общие расходы заданы условно; налоги не рассчитаны. Это не отчёт о чистой прибыли.',
      ) +
      `<div class="stats three">${stat('Выручка', money(c.total.revenue), null, 'wallet', '', 'по выкупленным товарам')}${stat('До налогов', money(net), null, 'chart', 'featured', 'с учётом условных начислений')}${stat('Маржинальность', pct(net / c.total.revenue), null, 'chart', '', 'результат / выручка')}</div>${card('Отчёт о прибылях и убытках', 'Выбранный период · RUB', `<div class="table-wrap"><table><thead><tr><th>Статья</th><th>Сумма</th><th>Доля выручки</th></tr></thead><tbody>${lines.map(([name, value, kind]) => `<tr class="${kind === 'total' ? 'finance-total' : 'finance-sub'}"><td>${name}</td><td>${money(value)}</td><td>${pct(value / c.total.revenue)}</td></tr>`).join('')}</tbody></table></div>`, badge('Предварительный', 'orange'))}`
    );
  }
  if (c.tab === 'reconciliation')
    return (
      note(
        'Учебная сверка за август 2026. Закрытие лишь меняет статус демо в браузере; это не проверка реальных отчётов WB.',
      ) +
      `<div class="stats three">${stat('Детализация реализации', '4 / 4 недели', null, 'check', '', 'полнота задана для примера')}${stat('Расхождение', '0 ₽', null, 'wallet', '', 'вымышленная контрольная сумма')}${stat('Период', c.state.settings.closed ? 'Закрыт' : 'Готов к проверке', null, 'calendar', '', 'август 2026')}</div>${card(
        'Контроль перед закрытием',
        'Все статусы в этой демонстрации условные',
        `<div class="card-body">${[
          ['Отчёты реализации загружены', '4 недельных отчёта'],
          ['Себестоимость заполнена', '12 вариантов товара'],
          ['Выплаты сопоставлены', '8 операций'],
          ['Расходы классифицированы', 'Нет неопознанных статей'],
        ]
          .map(
            ([n, d]) =>
              `<div class="setting-row"><div><strong>${n}</strong><p>${d}</p></div>${badge('Проверено')}</div>`,
          )
          .join(
            '',
          )}<div class="form-actions">${button(c.state.settings.closed ? 'Переоткрыть демо-период' : 'Закрыть демо-период', 'close-period', 'check', 'primary')}</div></div>`,
      )}`
    );
  return `<div class="equal-grid">${card(
    'Счета',
    'Только демонстрационные реквизиты',
    table(
      ['Счёт', 'Валюта', 'Назначение'],
      [
        ['Основной счёт', 'RUB', 'Поступления WB'],
        ['Резервный счёт', 'RUB', 'Резерв ликвидности'],
        ['Касса', 'RUB', 'Мелкие расходы'],
      ],
    ),
  )}${card(
    'Статьи учёта',
    'Одна операция, правильный тип учёта',
    table(
      ['Статья', 'ДДС', 'ОПиУ'],
      [
        ['Выплата WB', 'Поступление', 'Не выручка'],
        ['Закупка товара', 'Выплата', 'По проданным единицам'],
        ['Реклама', 'По оплате', 'По расходованию'],
        ['Аренда', 'По оплате', 'По периоду начисления'],
      ],
    ),
  )}</div>`;
}

function ai(c) {
  if (c.tab === 'history')
    return card(
      'История демонстрационных разборов',
      'Хранится только в браузере',
      c.state.aiHistory.length
        ? table(
            ['Вопрос', 'Контекст', 'Режим'],
            c.state.aiHistory.map((a) => [
              esc(a.question),
              esc(a.context),
              badge('Демо, не GigaChat', 'gray'),
            ]),
          )
        : empty('Первый вопрос ещё впереди', 'Откройте «Задать вопрос», чтобы увидеть пример разбора.'),
    );
  return card(
    '',
    '',
    `<div class="card-body"><div class="ai-hero"><div class="ai-symbol">${icon('sparkle')}</div>${badge('Сценарный помощник · без API', 'orange')}<h2 class="section-gap">Цифры есть. Давайте разберёмся.</h2><p>Выберите вопрос или напишите свой. Прототип покажет пример ответа на основе текущих демо-данных.</p></div><div class="prompt-grid">${['Что происходит с моими продажами?', 'Какие товары пора пополнить?', 'Где рекламные расходы слишком высокие?', 'На какие товары обратить внимание?'].map((q) => `<button class="prompt" data-action="prompt" data-value="${esc(q)}">${icon('sparkle')}<span>${q}</span>${icon('arrow')}</button>`).join('')}</div><form id="ai-form"><div class="ai-input"><textarea name="question" placeholder="Например: почему снизилась маржа?" aria-label="Вопрос аналитику" required minlength="3" maxlength="1000"></textarea><button class="btn primary" type="submit">Разобрать ${icon('arrow')}</button></div></form><div id="ai-answer"></div><p class="muted section-gap" style="font-size:10px;text-align:center">Демо не использует языковую модель и никуда не отправляет введённый текст.</p></div>`,
  );
}
function tasks(c) {
  if (c.tab === 'alerts')
    return (
      attention(c) +
      `<div class="section-gap">${card('Доставка уведомлений', 'Отдельный Telegram-бот сайта', `<div class="card-body"><div class="setting-row"><div><strong>Ежедневная сводка</strong><p>Тестовый переключатель, реальные сообщения не отправляются.</p></div><button class="switch ${c.state.settings.digest ? 'on' : ''}" role="switch" aria-checked="${c.state.settings.digest}" aria-label="Ежедневная сводка" data-action="toggle-setting" data-value="digest"></button></div></div>`)}</div>`
    );
  return `<div class="kanban">${[
    ['open', 'Нужно сделать'],
    ['progress', 'В работе'],
    ['done', 'Готово'],
  ]
    .map(([status, label]) => {
      const rows = c.state.tasks.filter(
        (t) => t.status === status && (c.cabinet === 'all' || t.cabinet === c.cabinet),
      );
      return `<section class="kanban-column"><div class="kanban-title"><span>${label}</span>${badge(rows.length, 'gray')}</div>${rows.map((t) => `<article class="task-card">${badge(t.priority === 'high' ? 'Высокий приоритет' : 'Обычный', t.priority === 'high' ? 'orange' : 'gray')}<h3>${esc(t.title)}</h3><div class="task-meta"><span>${date(t.due)} · ${cabinetName(t.cabinet)}</span><span class="avatar" title="${esc(t.owner)}">${esc(t.owner.slice(0, 1))}</span></div>${button(status === 'open' ? 'Взять в работу' : status === 'progress' ? 'Завершить' : 'Вернуть в работу', 'task-next', 'check', 'small', `data-id="${t.id}"`)}</article>`).join('') || '<p class="muted" style="font-size:11px">Задач пока нет</p>'}</section>`;
    })
    .join('')}</div>`;
}
function team(c) {
  return (
    note(
      'Роли показаны для обсуждения. В локальном прототипе нет реального входа и проверки доступа; не вводите настоящие персональные данные.',
    ) +
    card(
      'Ваша команда',
      'Участники демонстрационного пространства',
      table(
        ['Участник', 'Роль', 'Кабинеты', 'Статус'],
        c.state.team.map((m) => [
          `<div class="product-name"><span class="avatar">${esc(m.initials)}</span><strong>${esc(m.name)}</strong></div>`,
          esc(m.role),
          'NORD, FORMA',
          badge('Демо-участник', 'gray'),
        ]),
      ),
      button('Добавить участника', 'add-member', 'plus', 'primary'),
    )
  );
}
function subscription(c) {
  return (
    note('Все цены условные, это макет тарифов. Выбор не создаёт оплату, подписку или обязательства.') +
    `<div class="triple-grid">${[
      ['Старт', 2990, ['1 кабинет', 'Основная аналитика', 'Товары и планирование']],
      ['Бизнес', 5990, ['До 3 кабинетов', 'Финансы: ДДС и ОПиУ', 'Склад и поставки', 'Командная работа']],
      ['Команда', 9990, ['До 10 кабинетов', 'Все аналитические модули', 'ИИ-помощник', 'Расширенные роли']],
    ]
      .map(
        ([name, price, features]) =>
          `<section class="card pricing ${name === 'Бизнес' ? 'featured' : ''}"><div class="mini-label">${name === 'Бизнес' ? 'БОЛЬШЕ ВОЗМОЖНОСТЕЙ' : 'АНАЛИТИЧЕСКИЙ САЙТ'}</div><h3>${name}</h3><div class="price">${money(price)} <small>/ мес.</small></div><span class="price-caption">Демонстрационная цена</span><ul>${features.map((f) => `<li>${icon('check')}${f}</li>`).join('')}</ul>${button(c.state.settings.plan === name ? 'Выбран в демо' : 'Выбрать в демо', 'choose-plan', '', name === 'Бизнес' ? 'primary' : '', `data-value="${name}"`)}</section>`,
      )
      .join(
        '',
      )}</div>${card('Независимые продукты', 'Подписка сайта не управляет вашей Google-таблицей', `<div class="card-body"><div class="setting-row"><div><strong>Автопродление сайта</strong><p>Демонстрационный переключатель. Банковских данных и списаний нет.</p></div><button class="switch ${c.state.settings.autoRenew ? 'on' : ''}" role="switch" aria-checked="${c.state.settings.autoRenew}" aria-label="Автопродление" data-action="toggle-setting" data-value="autoRenew"></button></div></div>`)}`
  );
}
function settings(c) {
  if (c.tab === 'sources')
    return card(
      'Источники и синхронизация',
      'Статусы для демонстрации. Нет подключения к API.',
      table(
        ['Источник', 'Кабинеты', 'Данные', 'Статус'],
        [
          ['Wildberries · воронка', 'NORD, FORMA', 'Заказы, конверсии', badge('Синтетические', 'gray')],
          ['Wildberries · реклама', 'NORD, FORMA', 'Кампании, расходы', badge('Синтетические', 'gray')],
          ['Реализация', 'NORD, FORMA', 'Финансовые начисления', badge('Пример', 'gray')],
          ['Google Sheets', 'Не подключена', 'Общая БД в будущем', badge('Нет подключения', 'orange')],
          ['GigaChat', 'Не подключён', 'Только сценарные ответы', badge('Не вызывается', 'gray')],
        ],
      ),
    );
  if (c.tab === 'preferences')
    return card(
      'Настройки демо',
      'Локально, без сохранения на сервере',
      `<div class="card-body">${[
        ['ai', 'Разрешение на ИИ-аналитику', 'В демо не приводит к отправке данных.'],
        ['digest', 'Ежедневные уведомления', 'В демо сообщения не отправляются.'],
      ]
        .map(
          ([key, label, text]) =>
            `<div class="setting-row"><div><strong>${label}</strong><p>${text}</p></div><button class="switch ${c.state.settings[key] ? 'on' : ''}" role="switch" aria-checked="${c.state.settings[key]}" aria-label="${label}" data-action="toggle-setting" data-value="${key}"></button></div>`,
        )
        .join(
          '',
        )}<div class="setting-row"><div><strong>Сбросить тестовые изменения</strong><p>Удалит только данные этого демо из браузера и восстановит исходные примеры.</p></div>${button('Сбросить демо', 'reset', 'refresh', 'danger')}</div></div>`,
    );
  return `<div class="equal-grid">${CABINETS.map((b, i) => card(b.name, 'Вымышленный кабинет · Wildberries', `<div class="card-body"><div class="setting-row"><span>Товаров</span><strong>6</strong></div><div class="setting-row"><span>История демо</span><strong>Август – сентябрь 2026</strong></div><div class="setting-row"><span>Ключ WB</span>${badge('Не используется', 'gray')}</div>${button('Открыть аналитику', 'select-cabinet', 'arrow', 'small section-gap', `data-value="${b.id}"`)}</div>`, badge('Демо'))).join('')}</div>`;
}
function help(c) {
  return `<div class="equal-grid">${card('Попробуйте за пять минут', 'Маршрут проверки задумки', `<div class="article"><h3>1. Изучите обзор</h3><p>Смените кабинет и период, откройте карточку товара по его названию.</p><h3>2. Измените себестоимость</h3><p>Товары → Себестоимость. После правки проверьте результат на обзоре.</p><h3>3. Соберите план</h3><p>Задайте объём месяца, поправьте один день и опубликуйте демо-план.</p><h3>4. Проверьте ДДС</h3><p>Добавьте операцию, проведите её, посмотрите денежный остаток.</p><h3>5. Поговорите с помощником</h3><p>Пример ответа основан на текущем выбранном кабинете и периоде.</p></div>`)}${card('Что важно знать', 'Честные границы прототипа', `<div class="article"><h3>Все данные вымышлены</h3><p>Это не Brandmart и не другие реальные клиенты. Реальные ключи, БД, WB, таблицы и GigaChat не подключены.</p><h3>Изменения локальные</h3><p>Они сохраняются в localStorage этого браузера. Сброс доступен в настройках.</p><h3>Это макет продукта, не backend</h3><p>Роли, оплата, синхронизация и закрытие периода здесь демонстрируют пользовательский путь, а не рабочую серверную реализацию.</p><h3>Никаких скрытых списаний</h3><p>Кнопки тарифов и ИИ не вызывают платные сервисы.</p>${link('Настройки демо', 'settings/preferences')}</div>`)}</div>`;
}

export const VIEW = {
  overview,
  analytics,
  products,
  marketing,
  stocks,
  planning,
  finance,
  ai,
  tasks,
  team,
  subscription,
  settings,
  help,
};
