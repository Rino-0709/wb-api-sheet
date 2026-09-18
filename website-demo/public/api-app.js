import { ApiClient, ApiError, telegramLink } from './api-client.js';
import { SECTIONS } from './navigation.js';
import { esc, icon } from './ui.js';
import { calendarPeriod, shiftDate } from './dates.js';
import { openRangePicker } from './calendar.js';
import {
  REPORT_ROUTES,
  permitted,
  moduleAvailable,
  listData,
  reportData,
  reportMarkup,
} from './api-reports.js';

const api = new ApiClient();
const app = document.querySelector('#app');
const today = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'Europe/Moscow',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
}).format(new Date());
let period = calendarPeriod({ from: shiftDate(today, -29), to: today }, '2000-01-01', today);
let session,
  organizations = [],
  organization,
  cabinets = [],
  capabilities = [],
  entitlements;
let cabinet = '',
  definitions = [],
  block = 0,
  snapshot = null,
  nextCursor = null;
let active = new AbortController(),
  pollTimer,
  challenge,
  exchangeAction,
  logoutAction;
let retryAction = boot;
let screen = 'auth';

function operation() {
  active.abort();
  clearTimeout(pollTimer);
  active = new AbortController();
  return active.signal;
}
function live(signal) {
  if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
}
function clearPrivate() {
  session = organization = entitlements = null;
  organizations = [];
  cabinets = [];
  capabilities = [];
  definitions = [];
  cabinet = '';
  snapshot = nextCursor = null;
  block = 0;
  api.clear();
  document.querySelector('#range-dialog')?.close();
}
function button(label, action, primary = false) {
  return `<button class="btn ${primary ? 'primary' : ''}" data-api="${action}">${label}</button>`;
}
function auth(title, content) {
  screen = 'auth';
  app.innerHTML = `<main class="api-auth"><section class="api-intro"><a href="/" class="api-brand">${icon('grid')} Prime Seller</a><p class="api-eyebrow">Личный кабинет продавца</p><h1>Ваш бизнес.<br>Ваши данные.<br>Единая картина.</h1><p>Таблицы и сайт работают с общей базой. Доступ к сайту оформляется отдельно в Telegram-боте.</p><small>Здесь нет демо-цифр. Требуется подключённый API.</small></section><section class="api-login"><p class="api-eyebrow">Без пароля · Через Telegram</p><h2>${esc(title)}</h2>${content}<a class="api-demo-link" href="/">Посмотреть демо с вымышленными данными</a></section></main>`;
}
function login(message = '') {
  clearPrivate();
  challenge = exchangeAction = logoutAction = null;
  auth(
    'Войти в свой кабинет',
    `<p>${esc(message || 'Подтвердите вход в том Telegram-аккаунте, на который оформлен доступ к сайту.')}</p>${button('Войти через Telegram', 'start', true)}<p class="muted">Подписка на таблицы сама по себе не открывает доступ к сайту.</p>`,
  );
}
function errorMarkup(error) {
  const messages = {
    PERMISSION_DENIED: 'У вас нет прав на эти данные.',
    SUBSCRIPTION_REQUIRED: 'Для сайта нужен доступ, оформленный в Telegram-боте.',
    CSRF_FAILED: 'Защита сессии отклонила запрос. Повторите действие.',
    FEATURE_NOT_READY: 'Сервер ещё не поддерживает этот раздел.',
    HTTP_404: 'API не подключён или этот метод ещё не реализован.',
    HTTP_405: 'API не подключён или этот метод ещё не реализован.',
    TIMEOUT: 'Сервер не ответил вовремя. Изменения автоматически не повторяются.',
    NETWORK_ERROR: 'Нет связи с сервером. Проверьте подключение.',
    ETAG_MISMATCH: 'Данные изменились. Ваши правки нельзя перезаписывать без сверки.',
  };
  return `<div class="api-notice" role="alert"><h3>${esc(messages[error.code] || error.message || 'Не удалось выполнить запрос.')}</h3><p>Код: ${esc(error.code || 'INVALID_RESPONSE')}${error.requestId ? ' · Запрос: ' + esc(error.requestId) : ''}</p>${error.retryAfter ? `<p>Ограничение запросов. Retry-After: ${esc(error.retryAfter)}</p>` : ''}${(error.fieldErrors || []).map((f) => `<p>${esc(f.pointer)}: ${esc(f.message)}</p>`).join('')}</div>`;
}
function handle(error, signal, retry, target = null) {
  if (signal.aborted || error.name === 'AbortError') return;
  if (error.status === 401) {
    operation();
    login('Сессия завершилась. Войдите снова.');
    return;
  }
  retryAction = retry;
  const content = errorMarkup(error) + button('Повторить', 'retry');
  if (target?.isConnected) target.innerHTML = content;
  else auth('Не удалось продолжить', content);
}

async function boot() {
  const signal = operation();
  clearPrivate();
  auth('Проверяем сессию', '<p role="status">Подключаемся к серверу…</p>');
  try {
    const result = await api.request('/auth/me', { signal });
    live(signal);
    await signedIn(result.data, signal);
  } catch (error) {
    handle(error, signal, boot);
  }
}
async function startLogin() {
  const signal = operation();
  challenge = exchangeAction = null;
  auth('Создаём запрос на вход', '<p role="status">Подождите…</p>');
  // No automatic replay. A new click starts a new logical challenge.
  try {
    const result = await api.mutation('/auth/telegram/challenges', { return_path: '/api.html' })(signal);
    live(signal);
    challenge = result.data;
    showChallenge(signal);
  } catch (error) {
    handle(error, signal, startLogin);
  }
}
function showChallenge(signal) {
  live(signal);
  const url = telegramLink(challenge?.bot_url);
  if (
    !url ||
    !/^\d{6}$/.test(challenge?.comparison_code) ||
    !challenge?.id ||
    !Number.isFinite(Date.parse(challenge.expires_at))
  )
    throw new ApiError('INVALID_RESPONSE', 'Сервер вернул некорректный запрос входа.');
  if (
    Date.parse(challenge.expires_at) <= Date.now() ||
    ['expired', 'denied', 'consumed'].includes(challenge.status)
  ) {
    auth(
      'Запрос входа завершён',
      `<p>Он истёк, был отклонён или уже использован. Создайте новый запрос.</p>${button('Новый запрос', 'start', true)}`,
    );
    return;
  }
  if (challenge.status === 'approved') {
    if (!/^\d+$/.test(challenge.user?.telegram_id) || !challenge.user?.display_name)
      throw new ApiError('INVALID_RESPONSE', 'Не получен аккаунт Telegram.');
    auth(
      'Это ваш аккаунт?',
      `<p>В боте подтверждён аккаунт:</p><h3>${esc(challenge.user.display_name)}</h3><p>Telegram ID: ${esc(challenge.user.telegram_id)}</p><p>Продолжайте только если это вы.</p>${button('Да, войти в кабинет', 'exchange', true)}${button('Нет, отменить вход', 'cancel')}`,
    );
    return;
  }
  if (challenge.status !== 'pending') throw new ApiError('INVALID_RESPONSE', 'Неизвестный статус входа.');
  auth(
    'Подтвердите вход в Telegram',
    `<p>Сравните этот код с кодом в боте. Не подтверждайте чужие запросы.</p><strong class="api-code">${esc(challenge.comparison_code)}</strong><a class="btn primary" href="${esc(url)}" target="_blank" rel="noopener noreferrer">Открыть бота</a><p role="status">Ждём подтверждения. Не закрывайте эту вкладку.</p>${button('Отменить', 'cancel')}`,
  );
  pollTimer = setTimeout(() => poll(signal), 2500);
}
async function poll(signal) {
  if (signal.aborted) return;
  try {
    if (Date.parse(challenge.expires_at) <= Date.now()) {
      showChallenge(signal);
      return;
    }
    if (document.hidden) {
      pollTimer = setTimeout(() => poll(signal), 2500);
      return;
    }
    const { data } = await api.request(`/auth/telegram/challenges/${encodeURIComponent(challenge.id)}`, {
      signal,
    });
    live(signal);
    const previous = challenge;
    challenge = data;
    if (data.id !== previous.id) throw new ApiError('INVALID_RESPONSE', 'Запрос входа не совпал.');
    if (data.status === 'pending') pollTimer = setTimeout(() => poll(signal), 2500);
    else showChallenge(signal);
  } catch (error) {
    handle(error, signal, startLogin);
  }
}
async function exchange() {
  if (challenge?.status !== 'approved') return;
  const signal = operation();
  if (Date.parse(challenge.expires_at) <= Date.now()) {
    showChallenge(signal);
    return;
  }
  exchangeAction ||= api.mutation('/auth/telegram/exchange', {
    challenge_id: challenge.id,
    expected_telegram_id: challenge.user.telegram_id,
  });
  auth('Открываем кабинет', '<p role="status">Создаём защищённую сессию…</p>');
  try {
    const { data } = await exchangeAction(signal);
    live(signal);
    // Once exchanged, retry loading the session, not consuming the challenge again.
    challenge = exchangeAction = null;
    await signedIn(data, signal);
  } catch (error) {
    handle(error, signal, challenge ? exchange : boot);
  }
}
async function signedIn(data, signal) {
  if (!data?.user?.display_name || !Array.isArray(data.organization_ids))
    throw new ApiError('INVALID_RESPONSE', 'Некорректная сессия.');
  const result = await api.request('/organizations', { signal });
  live(signal);
  session = data;
  organizations = listData(result.data).filter((o) => data.organization_ids.includes(o.id));
  if (!organizations.length) {
    auth(
      'Нет доступных организаций',
      `<p>Вход выполнен. Попросите владельца пригласить вас или проверьте доступ в боте.</p>${button('Проверить доступ', 'boot')}${button('Выйти', 'logout')}`,
    );
    return;
  }
  await selectOrganization(organizations[0].id);
}
function route() {
  const [sectionId, tabId] = location.hash.slice(1).split('/');
  const section = SECTIONS.find((s) => s.id === sectionId) || SECTIONS[0];
  const tab = section.tabs.find(([id]) => id === tabId)?.[0] || section.tabs[0]?.[0] || '';
  return { section, tab, key: section.id + (tab ? '/' + tab : '') };
}
function shell() {
  screen = 'workspace';
  const { section, tab } = route();
  app.innerHTML = `<div class="api-shell"><aside class="api-nav"><a class="api-brand" href="#overview">${icon('grid')} Prime Seller</a><small>РАБОЧЕЕ ПРОСТРАНСТВО · API</small><nav aria-label="Разделы">${SECTIONS.map((s) => `<a href="#${s.id}" ${s.id === section.id ? 'aria-current="page"' : ''}>${icon(s.icon)}${esc(s.nav || s.title)}</a>`).join('')}</nav><p>Только серверные данные</p></aside><main class="api-main"><header class="api-top"><label>Организация<select id="api-organization">${organizations.map((o) => `<option value="${esc(o.id)}" ${o.id === organization?.id ? 'selected' : ''}>${esc(o.name)}</option>`).join('')}</select></label><div>${esc(session.user.display_name)} ${button('Выйти', 'logout')}</div></header><h1>${esc(section.title)}</h1><nav class="api-tabs" aria-label="Вкладки">${section.tabs.map(([id, title]) => `<a href="#${section.id}/${id}" ${id === tab ? 'aria-current="page"' : ''}>${esc(title)}</a>`).join('')}</nav><div id="api-controls"></div><section id="api-view" aria-live="polite"></section></main></div>`;
}
async function selectOrganization(id) {
  const selected = organizations.find((o) => o.id === id);
  if (!selected) return;
  const signal = operation();
  organization = selected;
  cabinets = [];
  capabilities = [];
  definitions = [];
  entitlements = null;
  cabinet = '';
  block = 0;
  snapshot = nextCursor = null;
  document.querySelector('#range-dialog')?.close();
  shell();
  const target = document.querySelector('#api-view');
  target.innerHTML = '<p role="status">Проверяем доступ к организации…</p>';
  try {
    const prefix = `/organizations/${encodeURIComponent(id)}`;
    const access = await api.request(prefix + '/entitlements', { signal });
    live(signal);
    if (!Array.isArray(access.data?.products) || !Array.isArray(access.data?.features))
      throw new ApiError('INVALID_RESPONSE', 'Некорректные права доступа.');
    if (
      !access.data.products.includes('web') ||
      !['trial', 'active', 'grace'].includes(access.data.web_state)
    ) {
      entitlements = access.data;
      await loadView();
      return;
    }
    const modules = await api.request(prefix + '/capabilities', { signal });
    const shops = await api.request(prefix + '/cabinets', { signal });
    live(signal);
    entitlements = access.data;
    capabilities = listData(modules.data);
    cabinets = listData(shops.data);
    cabinet = cabinets[0]?.id || '';
    await loadView();
  } catch (error) {
    handle(error, signal, () => selectOrganization(id), target);
  }
}

async function loadView({ cursor = null, keepSnapshot = false } = {}) {
  if (!session || !organization || !entitlements) return;
  const signal = operation();
  if (!keepSnapshot) snapshot = null;
  nextCursor = null;
  shell();
  const target = document.querySelector('#api-view');
  const controls = document.querySelector('#api-controls');
  if (
    !entitlements.products.includes('web') ||
    !['trial', 'active', 'grace'].includes(entitlements.web_state)
  ) {
    target.innerHTML = `<div class="api-notice"><h2>Доступ к сайту не активен</h2><p>Оплатите или продлите подписку в отдельном Telegram-боте сайта. Подписка на таблицы не заменяет её.</p>${button('Проверить после оплаты', 'access')}</div>`;
    return;
  }
  if (entitlements.web_state === 'grace')
    controls.innerHTML =
      '<p class="api-notice">Льготный период доступа. Проверьте продление подписки в боте.</p>';
  const { key } = route();
  if (key === 'settings/cabinets') {
    target.innerHTML = `<div class="api-metrics">${cabinets.map((c) => `<article><h2>${esc(c.name)}</h2><p>Статус: ${esc(c.status)}</p><p>Связь с таблицей: ${c.spreadsheet_connected ? 'есть' : 'нет'}</p></article>`).join('') || '<p>Нет доступных кабинетов.</p>'}</div>`;
    return;
  }
  const adapter = REPORT_ROUTES[key];
  if (!adapter) {
    target.innerHTML =
      '<div class="api-notice"><h2>Раздел готовится к подключению</h2><p>Дизайн и интерактивные примеры доступны в демо. В API-режиме этот экран пока не загружает и не изменяет рабочие данные. Тестовые расчёты здесь не используются.</p></div>';
    return;
  }
  const allowedCabinets = cabinets.filter((c) => permitted(organization, adapter.permission, [c.id]));
  if (!allowedCabinets.some((c) => c.id === cabinet)) cabinet = allowedCabinets[0]?.id || '';
  controls.innerHTML += `<div class="api-filters"><label>Кабинет<select id="api-cabinet">${allowedCabinets.map((c) => `<option value="${esc(c.id)}" ${c.id === cabinet ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}</select></label>${button(esc(period.label), 'calendar')}${button('Обновить', 'refresh')}</div>`;
  if (!moduleAvailable(capabilities, entitlements, adapter.module)) {
    target.innerHTML =
      '<p class="api-notice">Этот модуль пока недоступен по возможностям сервера или вашему тарифу.</p>';
    return;
  }
  if (!cabinet) {
    target.innerHTML = '<p class="api-notice">Нет доступных кабинетов с правами на этот отчёт.</p>';
    return;
  }
  if (period.days > 366) {
    target.innerHTML = '<p class="api-notice">Выберите период не длиннее 366 дней.</p>';
    return;
  }
  target.innerHTML = '<p role="status">Загружаем серверный отчёт…</p>';
  try {
    const prefix = `/organizations/${encodeURIComponent(organization.id)}`;
    let metrics;
    if (adapter.endpoint === 'rnp') {
      if (!definitions.length) {
        const result = await api.request(prefix + '/metrics', { signal });
        live(signal);
        definitions = listData(result.data);
      }
      const available = definitions.filter((d) => permitted(organization, d.required_permission, [cabinet]));
      if (!available.length) {
        target.innerHTML = '<p class="api-notice">Нет доступных метрик.</p>';
        return;
      }
      const count = Math.ceil(available.length / 40);
      if (block >= count) block = 0;
      metrics = available.slice(block * 40, (block + 1) * 40).map((d) => d.code);
      controls.innerHTML += `<label>Показатели РНП (всего ${available.length})<select id="api-metric-block">${Array.from({ length: count }, (_, i) => `<option value="${i}" ${i === block ? 'selected' : ''}>${i * 40 + 1}–${Math.min((i + 1) * 40, available.length)}</option>`).join('')}</select></label>`;
    }
    const body = {
      cabinet_ids: [cabinet],
      date_from: period.from,
      date_to: period.to,
      granularity: 'day',
      group_by: adapter.group,
      limit: 50,
      ...(metrics ? { metrics } : {}),
      ...(cursor ? { cursor } : {}),
      ...(snapshot ? { data_version: snapshot } : {}),
    };
    const { data } = await api.request(prefix + '/reports/' + adapter.endpoint, {
      method: 'POST',
      body,
      signal,
    });
    live(signal);
    const report = reportData(data);
    if (snapshot && snapshot !== report.meta.data_version)
      throw new ApiError('SNAPSHOT_MISMATCH', 'Версия данных изменилась. Обновите отчёт целиком.');
    snapshot = report.meta.data_version;
    nextCursor = report.meta.next_cursor;
    target.innerHTML =
      reportMarkup(report, definitions) + (nextCursor ? button('Следующая страница', 'next') : '');
  } catch (error) {
    handle(error, signal, () => loadView({ cursor, keepSnapshot: true }), target);
  }
}

async function logout() {
  const signal = operation();
  logoutAction ||= api.mutation('/auth/logout');
  auth('Выход из кабинета', '<p role="status">Завершаем сессию на сервере…</p>');
  try {
    await logoutAction(signal);
    live(signal);
    login('Вы вышли из кабинета.');
  } catch (error) {
    handle(error, signal, logout);
  }
}
app.addEventListener('click', (event) => {
  const action = event.target.closest('[data-api]')?.dataset.api;
  const actions = {
    start: startLogin,
    exchange,
    logout,
    boot,
    retry: () => retryAction(),
    cancel: () => {
      operation();
      login();
    },
    access: () => selectOrganization(organization.id),
    refresh: () => loadView(),
    next: () => loadView({ cursor: nextCursor, keepSnapshot: true }),
    calendar: () =>
      openRangePicker({
        value: period,
        min: '2000-01-01',
        max: today,
        limitsLabel: 'Границы выбора; полноту данных сообщает сервер',
        onApply: (value) => {
          period = value;
          loadView();
        },
      }),
  };
  if (actions[action]) actions[action]();
});
app.addEventListener('change', (event) => {
  if (event.target.id === 'api-organization') selectOrganization(event.target.value);
  if (event.target.id === 'api-cabinet') {
    cabinet = event.target.value;
    block = 0;
    loadView();
  }
  if (event.target.id === 'api-metric-block') {
    block = Number(event.target.value);
    loadView({ keepSnapshot: true });
  }
});
window.addEventListener('hashchange', () => {
  if (screen === 'workspace') {
    block = 0;
    loadView();
  }
});
window.addEventListener('pagehide', () => {
  operation();
  clearPrivate();
  app.replaceChildren();
});
window.addEventListener('pageshow', (event) => {
  if (event.persisted) boot();
});
boot();
