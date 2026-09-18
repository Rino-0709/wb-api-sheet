import {
  STORAGE_KEY,
  TODAY,
  CABINETS,
  PERIODS,
  createDemo,
  restoreDemo,
  report,
  sumMetrics,
  productMetrics,
  getPlan,
  distributePlan,
  unitResult,
  csv,
  heatmapFilters,
  DEMO_START,
  PLAN_END,
  normalizePeriod,
  previousPeriod,
  monthPeriods,
  planKey,
  planForPeriod,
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
  heading,
  productArt,
  productName,
  table,
  chart,
  field,
  selectField,
  note,
} from './ui.js';
import { SECTIONS, VIEW, unitMarkup } from './views.js';
import { unitDefaults } from './unit.js';
import { rnpPanel } from './rnp.js';
import { openRangePicker } from './calendar.js';

let state;
try {
  state = restoreDemo(localStorage.getItem(STORAGE_KEY));
} catch {
  state = createDemo();
}
let cabinet = 'all',
  query = '',
  section = 'overview',
  tab = '',
  segment = '',
  sortDesc = true,
  chartMode = 'amount';
let heatFilters = {};
let focusRangeAfterNavigation = false;
let selectedRange = normalizePeriod(PERIODS.month);
const rangeMax = () => (section === 'planning' && tab === 'plans' ? PLAN_END : TODAY);
let toastTimer,
  drawerProduct,
  drawerTab = 'Динамика',
  returnFocus;
const app = document.querySelector('#app');
const dialog = document.querySelector('#dialog');
const uid = (prefix) => `${prefix}-${crypto.randomUUID()}`;
const cabinOptions = CABINETS.map((b) => [b.id, b.name]);

function toast(message) {
  const el = document.querySelector('#toast');
  el.textContent = message;
  el.classList.add('visible');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('visible'), 4500);
}
function save(message) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
    if (message) toast(message);
  } catch {
    toast('Изменения есть в этой вкладке, но браузер не разрешил их сохранить.');
  }
}
function context() {
  const dateRange = selectedRange;
  const comparison = previousPeriod(dateRange);
  const rows = report(state, cabinet, dateRange)
    .filter(
      (p) =>
        !query || `${p.name} ${p.sku} ${p.group} ${p.category}`.toLowerCase().includes(query.toLowerCase()),
    )
    .sort((a, b) => (sortDesc ? b.amount - a.amount : a.amount - b.amount));
  const ids = new Set(rows.map((p) => p.id));
  const comparisonAvailable = comparison.from >= DEMO_START;
  const previous = sumMetrics(
    comparisonAvailable ? report(state, cabinet, comparison).filter((p) => ids.has(p.id)) : [],
  );
  return {
    state,
    cabinet,
    period: dateRange,
    section,
    tab,
    segment,
    chartMode,
    heatFilters,
    rows,
    total: sumMetrics(rows),
    previous,
    comparisonAvailable,
  };
}
function hashURL(route) {
  const params = new URLSearchParams({ cabinet, from: selectedRange.from, to: selectedRange.to });
  if (query) params.set('q', query);
  if (route === 'analytics/heatmap') {
    const filters = heatmapFilters(state, cabinet, heatFilters);
    for (const key of ['brand', 'category', 'sku']) if (filters[key]) params.set(key, filters[key]);
  }
  return `#${route}?${params}`;
}
function navigate(route) {
  location.hash = hashURL(route);
}
function readRoute() {
  const [path = '', qs = ''] = location.hash.slice(1).split('?');
  const parts = path.split('/'),
    params = new URLSearchParams(qs);
  if (params.has('cabinet'))
    cabinet = ['all', ...CABINETS.map((b) => b.id)].includes(params.get('cabinet'))
      ? params.get('cabinet')
      : 'all';

  if (params.has('q')) query = params.get('q').slice(0, 100);
  section = SECTIONS.some((s) => s.id === parts[0]) ? parts[0] : 'overview';
  if (!['overview', 'analytics', 'products', 'marketing', 'stocks', 'planning', 'ai'].includes(section))
    query = '';
  const tabs = SECTIONS.find((s) => s.id === section).tabs;
  tab = tabs.some((t) => t[0] === parts[1]) ? parts[1] : tabs[0]?.[0] || '';
  const requested =
    params.has('from') || params.has('to')
      ? Object.fromEntries(params)
      : params.has('period')
        ? PERIODS[params.get('period')] || PERIODS.month
        : selectedRange;
  selectedRange = normalizePeriod(requested, rangeMax());
  if (section === 'analytics' && tab === 'heatmap') {
    query = '';
    heatFilters = heatmapFilters(state, cabinet, { ...Object.fromEntries(params), ...selectedRange });
  }
  history.replaceState(null, '', hashURL(section + (tab ? `/${tab}` : '')));
}
function navItem(s) {
  return `<a class="nav-item ${section === s.id ? 'active' : ''}" href="${hashURL(s.id)}" ${section === s.id ? 'aria-current="page"' : ''}>${icon(s.icon)}<span>${s.nav || s.title}</span>${s.id === 'ai' ? '<span class="nav-count">AI</span>' : ''}</a>`;
}
function render() {
  const c = context(),
    s = SECTIONS.find((s) => s.id === section);
  const globalControls = [
    'overview',
    'analytics',
    'products',
    'marketing',
    'stocks',
    'planning',
    'finance',
    'ai',
  ].includes(section);
  const isHeat = section === 'analytics' && tab === 'heatmap';
  document.title = `${s.title} · Prime Seller Demo`;
  const action =
    section === 'overview'
      ? button('Экспорт', 'export', 'download') +
        `<a class="btn primary" href="#ai/questions">${icon('sparkle')}Спросить ИИ</a>`
      : section === 'finance' && tab === 'operations'
        ? button('Добавить операцию', 'add-operation', 'plus', 'primary')
        : section === 'planning' && tab === 'plans'
          ? button('План-факт', 'go', 'chart', '', 'data-value="planning/plan-fact"')
          : '';
  app.innerHTML = `<aside class="sidebar" aria-label="Основная навигация"><button class="sidebar-close" data-action="menu-close" aria-label="Закрыть меню">${icon('close')}</button><a class="brand" href="#overview"><span class="brand-symbol">p</span><span class="brand-name">prime<span>seller</span></span></a><div class="workspace"><span class="avatar">NS</span><span><strong>North Studio</strong><small>Демо-организация</small></span>${icon('down')}</div><div class="nav-caption">УПРАВЛЕНИЕ БИЗНЕСОМ</div><nav class="nav-list">${SECTIONS.slice(0, 8).map(navItem).join('')}</nav><hr class="nav-separator"><nav class="nav-list">${SECTIONS.slice(8).map(navItem).join('')}</nav><div class="sidebar-bottom"><div class="demo-mini"><strong>${icon('info')} Пространство для экспериментов</strong><p>Все цифры вымышлены.<br>Рабочие кабинеты не подключены.</p></div><div class="sidebar-user"><span class="avatar">АС</span><span><strong>Алексей Смирнов</strong><small>Владелец · демо-профиль</small></span></div></div></aside><button class="nav-scrim" data-action="menu-close" aria-label="Закрыть навигацию"></button><div class="app-main"><header class="topbar"><button class="icon-btn mobile-menu" data-action="menu" aria-label="Открыть меню">${icon('menu')}</button><div class="breadcrumb"><span>Рабочее пространство</span><span>/</span><b>${s.nav || s.title}</b></div><div class="header-spacer"></div>${isHeat ? '' : `<label class="search">${icon('search')}<input id="global-search" placeholder="Найти товар…" aria-label="Найти товар" value="${esc(query)}" maxlength="100"><kbd>↵</kbd></label>`}<span class="demo-pill">Демо-режим</span>${button('Вход через Telegram', 'login-demo', 'users', 'small login-preview')}<span class="avatar">АС</span></header><main class="main-content" id="main" tabindex="-1">${heading(s.title, s.description, action)}${
    globalControls
      ? `<div class="filterbar"><label class="filter-control">${icon('warehouse')}<select id="cabinet-filter" aria-label="Кабинет"><option value="all">Все кабинеты · 2</option>${CABINETS.map((b) => `<option value="${b.id}" ${cabinet === b.id ? 'selected' : ''}>${b.name}</option>`).join('')}</select></label>${
          isHeat
            ? ''
            : button(
                selectedRange.label,
                'date-range',
                'calendar',
                'range-trigger',
                'id="period-filter" aria-haspopup="dialog"',
              )
        }${query ? button(`Поиск: ${query}`, 'clear-search', 'close', 'small') : ''}<span class="sync-status"><i class="dot"></i>Синтетические данные · без подключения к WB</span></div>`
      : ''
  }${s.tabs.length ? `<nav class="tabs" aria-label="Вкладки раздела">${s.tabs.map(([id, name]) => `<a href="${hashURL(`${section}/${id}`)}" ${tab === id ? 'aria-current="page"' : ''} class="${tab === id ? 'active' : ''}">${name}</a>`).join('')}</nav>` : ''}<div id="view" class="view-enter">${VIEW[section](c)}</div><footer class="bottom-note"><span>PRIME SELLER · КОНЦЕПТ 01 · СЕНТЯБРЬ 2026</span><span>Только тестовые данные. Изменения сохраняются в этом браузере.</span></footer></main></div>`;
  if (focusRangeAfterNavigation) {
    document.querySelector('[data-action="date-range"]')?.focus({ preventScroll: true });
    focusRangeAfterNavigation = false;
  }
}

function modal(title, body, { drawer = false, wide = false } = {}) {
  if (!dialog.open) returnFocus = document.activeElement;
  dialog.className = drawer ? 'drawer' : wide ? 'wide' : '';
  dialog.innerHTML = `<div class="dialog-header"><h2 id="dialog-title">${title}</h2><button class="icon-btn" data-action="close" aria-label="Закрыть окно">${icon('close')}</button></div>${body}`;
  if (!dialog.open) dialog.showModal();
}
function closeModal() {
  dialog.close();
  if (returnFocus?.isConnected) returnFocus.focus();
}
dialog.addEventListener('click', (e) => {
  if (e.target === dialog) {
    const r = dialog.getBoundingClientRect();
    if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) closeModal();
  }
});
function form(title, kind, body, id = '') {
  modal(
    title,
    `<form data-form="${kind}" data-id="${esc(id)}"><div class="form-grid">${body}</div><p class="form-error" role="alert"></p><div class="form-actions">${button('Отмена', 'close')}<button type="submit" class="btn primary">Сохранить в демо ${icon('check')}</button></div></form>`,
  );
}
function confirmation(title, text, action, id = '') {
  modal(
    title,
    `<p class="muted" style="font-size:12px;line-height:1.8">${text}</p><div class="form-actions">${button('Отмена', 'close')}${button('Подтвердить', 'confirmed', '', 'primary', `data-confirm="${action}" data-id="${esc(id)}"`)}</div>`,
  );
}

function loginDemo(step = 'start') {
  const screens = {
    start: `<h3>Один аккаунт для бота и сайта</h3><p>Покупаете доступ в отдельном Telegram-боте сайта. Нажимаете там «Открыть кабинет» или заходите на сайт сами.</p><ol><li>На сайте выбираете «Войти через Telegram».</li><li>В боте подтверждаете свой аккаунт и код входа.</li><li>Возвращаетесь на сайт. Он проверяет доступ вашей команды.</li></ol>${button('Попробовать вход · демо', 'login-step', 'arrow', 'primary', 'data-value="bot"')}`,
    bot: `<h3>Подтвердите вход в боте</h3><p>Сверьте код на сайте и в Telegram. Запрос действует 5 минут и связан с этим браузером.</p><div class="login-code">482 913<small>Пример кода, не настоящий запрос</small></div><div class="login-bot"><strong>Бот сайта · пример сообщения</strong><p>Запрошен вход в Prime Seller. Код: 482 913. Если это не вы, отклоните запрос.</p>${button('Подтвердить в макете бота', 'login-step', 'check', 'primary', 'data-value="identity"')}</div>${button('Отклонить / вернуться', 'login-step', '', 'small', 'data-value="start"')}`,
    identity: `<h3>Проверьте аккаунт</h3><p>Алексей Смирнов · вымышленный Telegram-профиль</p><p>Организация: North Studio. В реальном сайте личность приходит от проверенного события Telegram, а не из ссылки.</p>${button('Это мой аккаунт · открыть демо', 'login-step', 'arrow', 'primary', 'data-value="success"')} ${button('Не мой аккаунт', 'login-step', '', 'small', 'data-value="start"')}`,
    success: `<h3>Доступ к кабинету подтверждён</h3><p>В рабочей версии сервер создаст защищённую сессию. При следующем открытии из бота вы сразу попадёте в кабинет, пока сессия действительна.</p>${button('Перейти к обзору', 'go', 'arrow', 'primary', 'data-value="overview"')} ${button('Посмотреть: доступ истёк', 'login-step', '', 'small', 'data-value="expired"')}`,
    expired: `<h3>Доступ к сайту закончился</h3><p>Вы вошли в свой аккаунт, но подписку сайта нужно продлить в боте. Оплаченная Google-таблица продолжает работать независимо.</p>${button('Как продлить в боте · демо', 'login-step', 'arrow', 'primary', 'data-value="renew"')}`,
    renew: `<h3>Оплата остаётся в Telegram</h3><p>В боте: «Доступ к сайту» → «Продлить». После подтверждения платежа сервером возвращаетесь в кабинет.</p><p>Здесь нет платежей или настоящего бота. Нажатие не активирует реальную подписку.</p>${button('Вернуться к примеру входа', 'login-step', 'arrow', 'primary', 'data-value="start"')}`,
  };
  modal(
    'Вход через Telegram',
    `<div class="login-flow">${note('Интерактивный макет. Telegram, авторизация и платежи не подключены.')}<p><a class="btn" href="/api.html">Открыть вход с подключением к API</a></p>${screens[step] || screens.start}</div>`,
  );
}

function openProduct(id, active = 'Динамика') {
  const source = state.products.find((p) => p.id === id);
  if (!source) return;
  drawerProduct = id;
  drawerTab = active;
  const p = productMetrics(source, selectedRange);
  let body = '';
  if (active === 'Динамика')
    body =
      chart(
        p.days.map((d) => d.amount),
        p.days.map((d) => date(d.date)),
      ) + note('Демонстрационная динамика заказов. На карточке сохраняется общий период сайта.');
  if (active === 'Реклама')
    body = table(
      ['Показатель', 'Значение'],
      [
        ['Расходы на рекламу', money(p.ads)],
        ['ДРР от заказов', pct(p.drr)],
        ['CPO, все заказы', money(p.ads / p.orders)],
      ],
    );
  if (active === 'Остатки')
    body =
      table(
        ['Место', 'Количество'],
        [
          ['Склады WB', `${p.stock} шт.`],
          ['Свой склад / ФФ', `${p.own} шт.`],
          ['Покрытие WB', `${p.cover} дней`],
        ],
      ) + button('Создать поставку', 'add-supply', 'plus', 'primary section-gap', `data-id="${p.id}"`);
  if (active === 'Экономика')
    body =
      table(
        ['Показатель', 'Значение'],
        [
          ['Текущая себестоимость', money(p.cost)],
          ['Выкупы', money(p.revenue)],
          ['Комиссия и эквайринг', money(p.fees)],
          ['Логистика', money(p.logistics)],
          ['Хранение', money(p.storage)],
          ['Платная приёмка', money(p.acceptance)],
          ['Внешний маркетинг', money(p.externalAds)],
          ['Маржинальный результат', money(p.profit)],
        ],
      ) + button('Изменить параметры', 'edit-product', 'edit', 'section-gap', `data-id="${p.id}"`);
  if (active === 'План')
    body =
      table(
        ['Выбранный период', 'Значение'],
        [
          ['План за выбранные дни', `${planForPeriod(state, p, selectedRange)} шт.`],
          [
            'Месяцы',
            monthPeriods(selectedRange)
              .map(
                (m) =>
                  `${m.label}: ${getPlan(state, p, m.month).status === 'published' ? 'опубликован' : 'черновик'}`,
              )
              .join('; '),
          ],
        ],
      ) + button('Перейти к плану', 'go', 'arrow', 'section-gap', 'data-value="planning/plans"');
  if (active === 'События')
    body = `${note('Изменения и заметки этого тестового товара.')}<div class="article">${
      state.notes
        .filter((n) => n.product === id)
        .map((n) => `<p><small>${esc(n.date)}</small><br>${esc(n.text)}</p>`)
        .join('') || '<p>Заметок пока нет.</p>'
    }</div><form data-form="note" data-id="${id}"><label class="field">Новая заметка<textarea name="text" maxlength="1000" required placeholder="Например: проверить фотографии карточки"></textarea></label><div class="form-actions"><button class="btn primary" type="submit">Добавить заметку</button></div></form>`;
  if (active === 'Все метрики') body = rnpPanel([p], state, selectedRange);
  modal(
    'Карточка товара',
    `<div class="hero-product">${productArt(p)}<div>${badge(CABINETS.find((b) => b.id === p.cabinet).short, 'gray')}<h2>${esc(p.name)}</h2><p>${esc(p.sku)} · ${esc(p.category)}</p><p class="section-gap">${money(p.price)} · цена продавца</p></div></div><div class="drawer-metrics"><div><small>Заказы</small><strong>${num(p.orders)} шт.</strong></div><div><small>Выкупы</small><strong>${short(p.revenue)} ₽</strong></div><div><small>Маржа</small><strong>${pct(p.margin)}</strong></div></div><div class="tabs">${['Динамика', 'Реклама', 'Остатки', 'Экономика', 'Все метрики', 'План', 'События'].map((t) => `<button class="btn ghost small ${active === t ? 'positive' : ''}" data-action="drawer-tab" data-value="${t}">${t}</button>`).join('')}</div>${body}`,
    { drawer: true },
  );
}
function addSupply(id, qty) {
  const c = context(),
    products = c.rows.length ? c.rows : state.products;
  const p = state.products.find((p) => p.id === id) || products[0];
  form(
    'Новая поставка · демо',
    'supply',
    selectField(
      'product',
      'Товар',
      products.map((p) => [p.id, p.name]),
      p.id,
    ) +
      field('qty', 'Количество, шт.', qty || 100, 'number', 'min="1" max="1000000" step="1" required') +
      field('date', 'Дата отгрузки', '2026-09-22', 'date', 'min="2026-09-18" required') +
      selectField('warehouse', 'Склад назначения', [
        ['Коледино', 'Коледино'],
        ['Казань', 'Казань'],
        ['Электросталь', 'Электросталь'],
      ]),
  );
}
function aiAnswer(question) {
  const c = context(),
    leaders = [...c.rows].sort((a, b) => b.profit - a.profit).slice(0, 2),
    low = c.rows.filter((p) => p.cover < 10),
    high = c.rows.filter((p) => p.drr > 0.15);
  if (!c.rows.length) {
    toast('Нет товаров для разбора. Сбросьте поисковый фильтр.');
    return;
  }
  const contextText = `${cabinet === 'all' ? 'Все кабинеты' : CABINETS.find((b) => b.id === cabinet).name} · ${c.period.label}`;
  const markup = `<div class="ai-answer">${badge('Сценарный ответ · не GigaChat', 'orange')}<h3>${esc(question)}</h3><p class="answer-context">${esc(contextText)}</p><h3>Что видно в демо-данных</h3><ul><li>Сумма заказов: <strong>${money(c.total.amount)}</strong>. Выкупы: ${money(c.total.revenue)}. Это разные показатели.</li><li>ДРР от заказов: <strong>${pct(c.total.ads / c.total.amount)}</strong>. ${high.length ? `Выше условных 15%: ${high.map((p) => esc(p.name)).join(', ')}.` : 'Товаров выше условного ориентира 15% нет.'}</li><li>${low.length ? `Остаток менее 10 дней у ${low.map((p) => esc(p.name)).join(', ')}.` : 'По этому выбору запас всех товаров не менее 10 дней.'}</li><li>Наибольший вклад в маржинальный результат: ${leaders.map((p) => `${esc(p.name)} (${money(p.profit)})`).join(', ')}.</li></ul><h3>Что проверить дальше</h3><p>Сопоставьте запас со сроком поставки, а рекламный расход с маржой. Высокий ДРР сам по себе не доказывает неэффективность: нужна атрибуция и контекст.</p><p class="muted section-gap">Ограничения: цифры синтетические; ответ собран по шаблону, а не языковой моделью. Специфический вопрос не меняет метод анализа.</p><div class="form-actions">${button('Открыть товары', 'go', 'arrow', 'small', 'data-value="analytics/products"')}</div></div>`;
  document.querySelector('#ai-answer').innerHTML = markup;
  state.aiHistory.unshift({ question, context: contextText });
  state.aiHistory = state.aiHistory.slice(0, 30);
  save();
  document.querySelector('#ai-answer').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

document.addEventListener('click', (event) => {
  const anchor = event.target.closest('a[href^="#"]');
  if (anchor && anchor.getAttribute('href') !== '#main') {
    if (dialog.open) closeModal();
    const target = anchor.getAttribute('href').slice(1);
    if (!target.includes('?')) {
      event.preventDefault();
      navigate(target);
    }
    return;
  }
  const b = event.target.closest('[data-action]');
  if (!b) return;
  const { action, id, value } = b.dataset;
  if (action === 'date-range') {
    const heatForm = document.querySelector('#heat-filters');
    const pending = heatForm ? Object.fromEntries(new FormData(heatForm)) : heatFilters;
    openRangePicker({
      value: selectedRange,
      min: DEMO_START,
      max: rangeMax(),
      onApply: (range) => {
        focusRangeAfterNavigation = true;
        selectedRange = range;
        if (section === 'analytics' && tab === 'heatmap')
          heatFilters = heatmapFilters(state, cabinet, { ...pending, ...range });
        const url = hashURL(section + (tab ? '/' + tab : ''));
        if (location.hash === url) render();
        else location.hash = url;
      },
    });
    return;
  }
  if (action === 'login-demo' || action === 'login-step') {
    loginDemo(action === 'login-demo' ? 'start' : value);
    return;
  }
  if (action === 'heat-reset') {
    heatFilters = {};
    selectedRange = normalizePeriod(PERIODS.month);
    query = '';
    navigate('analytics/heatmap');
    render();
    return;
  }
  if (action === 'close') {
    closeModal();
    return;
  }
  if (action === 'menu') {
    document.querySelector('.sidebar').classList.add('open');
    return;
  }
  if (action === 'menu-close') {
    document.querySelector('.sidebar').classList.remove('open');
    return;
  }
  if (action === 'go') {
    if (dialog.open) closeModal();
    navigate(value);
    return;
  }
  if (action === 'chart-mode') {
    chartMode = value;
    render();
    return;
  }
  if (action === 'sort') {
    sortDesc = !sortDesc;
    render();
    return;
  }
  if (action === 'segment') {
    segment = value;
    render();
    return;
  }
  if (action === 'heat') {
    toast(value);
    return;
  }
  if (action === 'clear-search') {
    query = '';
    navigate(`${section}/${tab}`);
    return;
  }
  if (action === 'select-cabinet') {
    cabinet = value;
    query = '';
    navigate('overview');
    return;
  }
  if (action === 'product') {
    openProduct(id);
    return;
  }
  if (action === 'drawer-tab') {
    openProduct(drawerProduct, value);
    return;
  }
  if (action === 'group') {
    const rows = context().rows.filter((p) => p.group === value);
    modal(
      esc(value),
      table(
        ['Товар', 'Заказы', 'Выкупы', 'Маржа'],
        rows.map((p) => [productName(p), money(p.amount), money(p.revenue), pct(p.margin)]),
      ),
      { wide: true },
    );
    return;
  }
  if (action === 'edit-product') {
    const p = state.products.find((p) => p.id === id);
    if (!p) return;
    form(
      'Параметры товара',
      'product',
      field('name', 'Название', p.name, 'text', 'maxlength="100" required') +
        field('cost', 'Себестоимость, ₽', p.cost, 'number', 'min="0" max="10000000" step="0.01" required') +
        field('group', 'Группа', p.group, 'text', 'maxlength="70" required') +
        field('lead', 'Срок пополнения, дней', p.lead, 'number', 'min="0" max="365" step="1" required') +
        field('box', 'Единиц в коробе', p.box, 'number', 'min="1" max="10000" step="1" required') +
        selectField(
          'active',
          'Статус',
          [
            ['true', 'Активен'],
            ['false', 'В архиве'],
          ],
          String(p.active),
        ),
      id,
    );
    return;
  }
  if (action === 'add-operation') {
    form(
      'Новая операция · демо',
      'operation',
      selectField('cabinet', 'Кабинет', cabinOptions, cabinet === 'all' ? 'nord' : cabinet) +
        field(
          'date',
          'Дата платежа',
          selectedRange.to,
          'date',
          'min="2026-08-01" max="2026-09-18" required',
        ) +
        selectField('type', 'Направление', [
          ['out', 'Расход'],
          ['in', 'Приход'],
        ]) +
        field('amount', 'Сумма, ₽', 10000, 'number', 'min="0.01" max="100000000" step="0.01" required') +
        selectField('category', 'Статья', [
          ['Закупка товара', 'Закупка товара'],
          ['Выплата WB', 'Выплата WB'],
          ['Реклама', 'Реклама'],
          ['Аренда', 'Аренда'],
          ['Прочее', 'Прочее'],
        ]) +
        field('note', 'Назначение', 'Тестовая операция', 'text', 'maxlength="200" required'),
    );
    return;
  }
  if (action === 'post-operation' || action === 'reverse-operation') {
    confirmation(
      action === 'post-operation' ? 'Провести тестовую операцию?' : 'Сторнировать тестовую операцию?',
      action === 'post-operation'
        ? 'Операция попадёт в демонстрационный ДДС. Реальных банковских переводов не будет.'
        : 'Операция останется видимой в журнале, но её влияние на демо-ДДС будет отменено.',
      action,
      id,
    );
    return;
  }
  if (action === 'add-supply') {
    addSupply(id, Number(b.dataset.qty));
    return;
  }
  if (action === 'confirm-supply') {
    confirmation(
      'Подтвердить план поставки?',
      'Изменится только статус локального черновика. Бронь в WB и движение остатков не создаются.',
      'confirm-supply',
      id,
    );
    return;
  }
  if (action === 'publish-plan') {
    confirmation(
      'Опубликовать демо-план?',
      `Месяц ${b.dataset.month}: планы товаров текущего фильтра будут отмечены опубликованными. В Google-таблицу ничего не отправляется.`,
      'publish-plan',
      b.dataset.month,
    );
    return;
  }

  if (action === 'add-placement') {
    form(
      'Новое размещение',
      'placement',
      field('name', 'Название', '', 'text', 'maxlength="100" required') +
        selectField('cabinet', 'Кабинет', cabinOptions, cabinet === 'all' ? 'nord' : cabinet) +
        selectField('channel', 'Площадка', [
          ['Telegram', 'Telegram'],
          ['VK', 'VK'],
          ['YouTube', 'YouTube'],
        ]) +
        field('amount', 'Бюджет, ₽', 15000, 'number', 'min="0" max="10000000" step="0.01" required'),
    );
    return;
  }
  if (action === 'add-member') {
    form(
      'Демо-участник',
      'member',
      field('name', 'Вымышленное имя', '', 'text', 'maxlength="100" required') +
        selectField('role', 'Роль', [
          ['Аналитик', 'Аналитик'],
          ['Финансист', 'Финансист'],
          ['Наблюдатель', 'Наблюдатель'],
        ]),
    );
    return;
  }
  if (action === 'prompt') {
    const input = document.querySelector('#ai-form textarea');
    input.value = value;
    aiAnswer(value);
    return;
  }
  if (action === 'toggle-setting') {
    if (['ai'].includes(value)) {
      state.settings[value] = !state.settings[value];
      save('Тестовая настройка сохранена. Внешние сервисы не вызываются.');
      render();
    }
    return;
  }
  if (action === 'close-period') {
    confirmation(
      state.settings.closedMonths[b.dataset.month] ? 'Переоткрыть демо-период?' : 'Закрыть демо-период?',
      `Демонстрация статуса месяца ${b.dataset.month}. Реальные финансовые данные не используются и не проверяются.`,
      'close-period',
      b.dataset.month,
    );
    return;
  }
  if (action === 'reset') {
    confirmation(
      'Сбросить тестовые изменения?',
      'Будут восстановлены исходные вымышленные товары, операции и планы. Рабочие данные не затрагиваются.',
      'reset',
    );
    return;
  }
  if (action === 'export') {
    let rows;
    const t = document.querySelector('#view table');
    if (t)
      rows = [...t.rows].map((row) =>
        [...row.cells].map((cell) => cell.querySelector('input')?.value ?? cell.textContent.trim()),
      );
    else
      rows = [
        ['ДЕМО · вымышленные данные', selectedRange.label],
        ['Товар', 'Заказы, ₽', 'Выкупы, ₽', 'Маржинальный результат, ₽'],
        ...context().rows.map((p) => [p.name, p.amount, p.revenue, p.profit]),
      ];
    const url = URL.createObjectURL(new Blob([csv(rows)], { type: 'text/csv;charset=utf-8' }));
    const a = document.createElement('a');
    a.href = url;
    a.download = `prime-seller-demo-${section}-${tab || 'overview'}.csv`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    toast('CSV с демонстрационными данными выгружен');
    return;
  }
  if (action === 'confirmed') {
    const kind = b.dataset.confirm;
    if (kind === 'reset') {
      state = createDemo();
      query = '';
      cabinet = 'all';
      selectedRange = normalizePeriod(PERIODS.month);
      heatFilters = {};
    }
    if (kind === 'post-operation' || kind === 'reverse-operation') {
      const o = state.operations.find((o) => o.id === id);
      if (o && state.settings.closedMonths[o.date.slice(0, 7)]) {
        toast('Месяц операции закрыт в демо. Сначала переоткройте его в сверке.');
        closeModal();
        return;
      }
      if (o) o.status = kind === 'post-operation' ? 'posted' : 'reversed';
    }
    if (kind === 'confirm-supply') {
      const s = state.supplies.find((s) => s.id === id);
      if (s) s.status = 'confirmed';
    }
    if (kind === 'publish-plan' && monthPeriods(selectedRange).some((m) => m.month === id))
      for (const p of context().rows)
        state.plans[planKey(p.id, id)] = { ...getPlan(state, p, id), status: 'published' };
    if (kind === 'close-period' && /^2026-08$/.test(id))
      state.settings.closedMonths[id] = !state.settings.closedMonths[id];
    save('Изменения сохранены только в демо');
    closeModal();
    render();

    if (kind === 'reset') navigate('overview');
  }
});

function updatePlanCells(product, month, redistribute) {
  const plan = getPlan(state, product, month);
  document.querySelectorAll(`.plan-grid [data-month="${month}"]`).forEach((node) => {
    if (node.dataset.planTotal === product.id && node.value !== String(plan.total)) node.value = plan.total;
    if (redistribute && node.dataset.planDay === product.id) {
      if (node.value !== String(plan.days[Number(node.dataset.day)]))
        node.value = plan.days[Number(node.dataset.day)];
      node.removeAttribute('aria-invalid');
    }
    if (node.dataset.planStatus === product.id) node.innerHTML = badge('Черновик', 'orange');
    if (node.dataset.planRange === product.id) {
      const range = monthPeriods(selectedRange).find((m) => m.month === month);
      node.textContent = num(planForPeriod(state, product, range));
    }
  });
}

function recalculateUnit(f) {
  try {
    const result = unitResult(Object.fromEntries(new FormData(f)));
    document.querySelector('#unit-result').innerHTML = unitMarkup(result);
    f.querySelector('.form-error').textContent = '';
  } catch (error) {
    f.querySelector('.form-error').textContent = error.message;
    document.querySelector('#unit-result').innerHTML =
      '<p class="muted">Расчёт недоступен. Исправьте параметры слева.</p>';
  }
}
document.addEventListener('change', (event) => {
  const unitForm = event.target.closest('#unit-form');
  if (unitForm) {
    if (event.target.name === 'product') {
      const product = context().rows.find((p) => p.id === event.target.value);
      if (product) {
        const defaults = unitDefaults(product);
        for (const key of ['category', 'price', 'cost', 'width', 'length', 'height'])
          unitForm.elements.namedItem(key).value = defaults[key];
      }
    }
    recalculateUnit(unitForm);
    return;
  }
  const el = event.target;
  if (el.closest('#heat-filters')) {
    if (['brand', 'category'].includes(el.name)) {
      const form = el.closest('form');
      const filters = heatmapFilters(state, cabinet, Object.fromEntries(new FormData(form)));
      form.elements.sku.innerHTML =
        '<option value="">Все артикулы</option>' +
        filters.products
          .map(
            (p) =>
              `<option value="${p.id}" ${p.id === filters.sku ? 'selected' : ''}>${esc(p.sku)} · ${esc(p.name)}</option>`,
          )
          .join('');
    }
    return;
  }
  if (el.id === 'cabinet-filter') {
    cabinet = el.value;
    segment = '';
    navigate(`${section}/${tab}`);
    return;
  }
  if (el.id === 'global-search') {
    query = el.value.trim();
    navigate(
      ['overview', 'analytics', 'products', 'marketing', 'stocks', 'planning'].includes(section)
        ? `${section}/${tab}`
        : 'products/catalog',
    );
    return;
  }
  if (el.dataset.planTotal || el.dataset.planDay) {
    const id = el.dataset.planTotal || el.dataset.planDay,
      month = el.dataset.month;
    const p = state.products.find((p) => p.id === id);
    if (!p) return;
    const plan = structuredClone(getPlan(state, p, month));
    const n = Number(el.value);
    if (!el.value.trim() || !el.checkValidity() || !Number.isSafeInteger(n) || n < 0) {
      el.setAttribute('aria-invalid', 'true');
      toast('Не сохранено: введите допустимое целое неотрицательное число.');
      return;
    }
    if (el.dataset.planTotal) {
      plan.total = n;
      plan.days = distributePlan(n, plan.days.length);
    } else {
      plan.days[Number(el.dataset.day)] = n;
      plan.total = plan.days.reduce((sum, v) => sum + v, 0);
      if (plan.total > 10000000) {
        el.setAttribute('aria-invalid', 'true');
        toast('Не сохранено: месячный план не более 10 000 000.');
        return;
      }
    }
    plan.status = 'draft';
    state.plans[planKey(id, month)] = plan;
    el.removeAttribute('aria-invalid');
    save('План сохранён в демо');
    updatePlanCells(p, month, !!el.dataset.planTotal);
    return;
  }
  if (el.dataset.cost || el.dataset.stock) {
    const n = Number(el.value);
    if (!el.value.trim() || !el.checkValidity() || !Number.isFinite(n) || n < 0) {
      toast('Введите допустимое неотрицательное число');
      render();
      return;
    }
    const id = el.dataset.cost || el.dataset.stock || el.dataset.planTotal || el.dataset.planDay;
    const p = state.products.find((p) => p.id === id);
    if (!p) return;
    if (el.dataset.cost) {
      p.cost = n;
      state.notes.unshift({ product: id, date: TODAY, text: `Себестоимость изменена в демо на ${money(n)}` });
    }
    if (el.dataset.stock) p.own = n;
    const scroll = document.querySelector('.table-wrap')?.scrollLeft || 0;
    save('Тестовые данные сохранены');
    render();
    const t = document.querySelector('.table-wrap');
    if (t) t.scrollLeft = scroll;
  }
});
document.addEventListener('keydown', (event) => {
  if (event.key === 'Enter' && (event.target.dataset.planTotal || event.target.dataset.planDay)) {
    event.preventDefault();
    event.target.dispatchEvent(new Event('change', { bubbles: true }));
    return;
  }
  if (event.key === 'Enter' && event.target.id === 'global-search') {
    event.preventDefault();
    query = event.target.value.trim();
    navigate('products/catalog');
  }
  if (event.key === 'Escape') document.querySelector('.sidebar')?.classList.remove('open');
});
document.addEventListener('submit', (event) => {
  const f = event.target;
  if (!f.matches('form')) return;
  event.preventDefault();
  if (!f.reportValidity()) return;
  const data = Object.fromEntries(new FormData(f));
  if (f.id === 'heat-filters') {
    heatFilters = heatmapFilters(state, cabinet, { ...data, ...selectedRange });
    navigate('analytics/heatmap');
    render();
    return;
  }
  if (f.id === 'ai-form') {
    aiAnswer(data.question.trim());
    return;
  }
  if (f.id === 'unit-form') {
    recalculateUnit(f);
    return;
  }
  const kind = f.dataset.form,
    id = f.dataset.id;
  if (kind === 'product') {
    const p = state.products.find((p) => p.id === id);
    if (!p) return;
    Object.assign(p, {
      name: data.name.trim(),
      cost: Number(data.cost),
      group: data.group.trim(),
      lead: Number(data.lead),
      box: Number(data.box),
      active: data.active === 'true',
    });
    state.notes.unshift({ product: id, date: TODAY, text: 'Параметры товара изменены в демо.' });
  }
  if (kind === 'operation')
    state.operations.unshift({ ...data, id: uid('op'), amount: Number(data.amount), status: 'draft' });
  if (kind === 'supply') {
    const p = state.products.find((p) => p.id === data.product);
    state.supplies.unshift({
      ...data,
      id: uid('supply'),
      cabinet: p.cabinet,
      qty: Number(data.qty),
      status: 'draft',
    });
  }
  if (kind === 'placement')
    state.placements.unshift({
      ...data,
      id: uid('placement'),
      amount: Number(data.amount),
      status: 'Запланировано',
    });
  if (kind === 'member')
    state.team.push({
      ...data,
      name: data.name.trim(),
      initials: data.name
        .trim()
        .split(/\s+/)
        .map((n) => n[0])
        .join('')
        .slice(0, 2),
    });
  if (kind === 'note') {
    state.notes.unshift({ product: id, date: TODAY, text: data.text.trim() });
    save('Заметка добавлена');
    openProduct(id, 'События');
    return;
  }
  save('Сохранено в этом браузере. Сервер не используется.');
  closeModal();
  render();
  if (kind === 'supply') navigate('stocks/supplies');
});
window.addEventListener('hashchange', () => {
  readRoute();
  render();
  window.scrollTo(0, 0);
});
readRoute();
render();
