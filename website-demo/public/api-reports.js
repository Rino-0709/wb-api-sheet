import { ApiError } from './api-client.js';
import { esc } from './ui.js';

export const REPORT_ROUTES = {
  overview: { endpoint: 'overview', module: 'analytics', permission: 'analytics.read', group: 'none' },
  'analytics/cabinet': {
    endpoint: 'rnp',
    module: 'analytics',
    permission: 'analytics.read',
    group: 'cabinet',
  },
  'analytics/products': {
    endpoint: 'rnp',
    module: 'analytics',
    permission: 'analytics.read',
    group: 'product',
  },
  'analytics/groups': { endpoint: 'rnp', module: 'analytics', permission: 'analytics.read', group: 'group' },
  'analytics/prices': {
    endpoint: 'prices',
    module: 'analytics',
    permission: 'analytics.read',
    group: 'product',
  },
  'marketing/expenses': {
    endpoint: 'marketing',
    module: 'marketing',
    permission: 'marketing.read',
    group: 'campaign',
  },
  'marketing/drr': {
    endpoint: 'marketing',
    module: 'marketing',
    permission: 'marketing.read',
    group: 'campaign',
  },
  'planning/plan-fact': {
    endpoint: 'plan-fact',
    module: 'planning',
    permission: 'plans.read',
    group: 'product',
  },
};

export function permitted(organization, code, cabinetIds = []) {
  const grants = organization?.permissions?.filter((p) => p.code === code) || [];
  return cabinetIds.length
    ? cabinetIds.every((id) => grants.some((p) => p.cabinet_ids.includes(id)))
    : grants.length > 0;
}

export function moduleAvailable(capabilities, entitlements, module) {
  return capabilities.some(
    (c) =>
      c.module === module &&
      ['available', 'pilot'].includes(c.status) &&
      (!c.required_feature || entitlements.features.includes(c.required_feature)),
  );
}

export function listData(data) {
  if (!data || !Array.isArray(data.items)) throw new ApiError('INVALID_RESPONSE', 'Ожидался список API.');
  return data.items;
}

export function reportData(data) {
  if (
    !data ||
    !Array.isArray(data.rows) ||
    !Array.isArray(data.totals) ||
    !data.meta?.data_version ||
    !Array.isArray(data.meta.coverage) ||
    !Array.isArray(data.meta.warnings) ||
    data.rows.length > 200 ||
    data.rows.some((r) => !Array.isArray(r.metrics))
  )
    throw new ApiError('INVALID_RESPONSE', 'Некорректный отчёт API.');
  return data;
}

// Keep decimal strings exact. No accounting arithmetic in the browser.
export function metricValue(metric) {
  if (!metric || metric.value === null || ['missing', 'undefined', 'restricted'].includes(metric.status))
    return 'Нет значения';
  if (typeof metric.value !== 'string' || !/^-?\d+(\.\d{1,6})?$/.test(metric.value))
    return 'Некорректное значение';
  let value = metric.value;
  if (metric.unit === 'ratio') {
    const negative = value.startsWith('-');
    const [whole, frac = ''] = value.replace(/^-/, '').split('.');
    const padded = frac.padEnd(2, '0');
    value = `${negative ? '-' : ''}${(whole + padded.slice(0, 2)).replace(/^0+(?=\d)/, '')}${padded.length > 2 ? '.' + padded.slice(2) : ''}`;
  }
  const [whole, fraction] = value.split('.');
  const suffix = { rub: ' ₽', ratio: '%', days: ' дн.', liters: ' л' }[metric.unit] || '';
  return (
    whole.replace(/\B(?=(\d{3})+(?!\d))/g, ' ') +
    (fraction?.replace(/0+$/, '') ? ',' + fraction.replace(/0+$/, '') : '') +
    suffix
  );
}

const statuses = {
  ok: 'Полные данные',
  partial: 'Неполные данные',
  missing: 'Нет источника',
  undefined: 'Не определено',
  restricted: 'Нет доступа',
};
export function reportMarkup(report, definitions = []) {
  const names = new Map(definitions.map((d) => [d.code, d.name]));
  const cell = (m) =>
    `<span>${esc(metricValue(m))}</span><small>${esc(statuses[m.status] || m.status)}</small>`;
  const rows = report.rows.flatMap((row) =>
    row.metrics.map(
      (metric) =>
        `<tr><td>${esc(row.label)}</td><td>${esc(row.date || 'За период')}</td><td>${esc(names.get(metric.code) || metric.code)}</td><td>${cell(metric)}</td></tr>`,
    ),
  );
  return `<div class="api-provenance"><p>Срез: ${esc(report.meta.data_version)} · На ${esc(report.meta.as_of)}</p>
    <p>Версия расчёта: ${esc(report.meta.calculation_version)}</p>
    ${report.meta.warnings.map((w) => `<p role="status">${esc(w)}</p>`).join('')}
    <details><summary>Полнота источников (${report.meta.coverage.length})</summary><pre>${esc(JSON.stringify(report.meta.coverage, null, 2))}</pre></details></div>
    <div class="api-metrics">${report.totals.map((m) => `<article><p>${esc(names.get(m.code) || m.code)}</p><strong>${cell(m)}</strong></article>`).join('')}</div>
    ${rows.length ? `<div class="api-table"><table><thead><tr><th>Объект</th><th>Дата</th><th>Показатель</th><th>Значение</th></tr></thead><tbody>${rows.join('')}</tbody></table></div>` : '<p class="api-notice">За выбранный период нет строк. Отсутствие данных не означает нулевой результат.</p>'}`;
}
