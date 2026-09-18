export const esc = (value) =>
  String(value ?? '').replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
  );
export const num = (n, digits = 0) =>
  new Intl.NumberFormat('ru-RU', { maximumFractionDigits: digits }).format(Number(n) || 0);
export const money = (n, digits = 0) => `${num(n, digits)} ₽`;
export const pct = (n) =>
  `${new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 1 }).format((Number(n) || 0) * 100)}%`;
export const short = (n) =>
  Math.abs(n) >= 1e6
    ? `${(n / 1e6).toFixed(2).replace('.', ',')} млн`
    : Math.abs(n) >= 1000
      ? `${Math.round(n / 1000)} тыс.`
      : num(n);
export const date = (value) =>
  new Date(`${value}T12:00:00Z`).toLocaleDateString('ru-RU', { day: 'numeric', month: 'short' });
const paths = {
  grid: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
  chart: '<path d="M4 3v17h17M8 15l4-5 4 2 5-7"/>',
  box: '<path d="m3 7 9-4 9 4v10l-9 4-9-4V7Zm0 0 9 4 9-4M12 11v10M7 5l10 5"/>',
  megaphone: '<path d="M3 10v5h4l12 5V4L7 10H3Zm4 5 2 6h4l-2-5M22 9v6"/>',
  warehouse: '<path d="M3 21V8l9-5 9 5v13H3Zm4 0V11h10v10M7 15h10M7 18h10"/>',
  calendar:
    '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v4M17 3v4M3 10h18M7 14h2M13 14h2M7 18h2"/>',
  wallet: '<path d="M20 8V5H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h15V8H5a1 1 0 0 1 0-3M20 11h-6v6h6M16 14h1"/>',
  sparkle: '<path d="m12 3 2.8 6.2L21 12l-6.2 2.8L12 21l-2.8-6.2L3 12l6.2-2.8L12 3ZM20 2v4M18 4h4"/>',
  check: '<path d="m5 12 4 4L19 6"/>',
  tasks: '<rect x="4" y="4" width="16" height="17" rx="2"/><path d="M8 3h8v4H8zM8 12l2 2 5-5M8 18h8"/>',
  users:
    '<circle cx="9" cy="8" r="3"/><path d="M3 21v-3a6 6 0 0 1 12 0v3M16 5a3 3 0 0 1 0 6M18 15a5 5 0 0 1 3 6"/>',
  settings:
    '<path d="m9 3-1 3-3 1-2 4 2 2v4l3 1 2 3 4-1 2-3 3-1 2-4-2-2V7l-3-1-2-3H9Z"/><circle cx="12" cy="12" r="3"/>',
  help: '<circle cx="12" cy="12" r="9"/><path d="M9 9a3 3 0 1 1 5 2c-2 1-2 1-2 3M12 17h.01"/>',
  crown: '<path d="m3 6 4 5 5-7 5 7 4-5-2 13H5L3 6ZM5 22h14"/>',
  search: '<circle cx="10" cy="10" r="6"/><path d="m15 15 6 6"/>',
  down: '<path d="m6 9 6 6 6-6"/>',
  arrow: '<path d="M4 12h15m-5-5 5 5-5 5"/>',
  up: '<path d="m6 16 10-10M6 6h10v10"/>',
  bell: '<path d="M18 8a6 6 0 0 0-12 0c0 8-3 8-3 10h18c0-2-3-2-3-10M9 21h6"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>',
  download: '<path d="M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5"/>',
  filter: '<path d="M3 6h18M6 12h12M9 18h6"/><circle cx="8" cy="6" r="2"/><circle cx="16" cy="12" r="2"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2"/>',
  link: '<path d="m10 14 4-4M8 16l-2 2a4 4 0 0 1-6-6l4-4a4 4 0 0 1 6 0M14 8l2-2a4 4 0 0 1 6 6l-4 4a4 4 0 0 1-6 0" transform="translate(1 -1)"/>',
  menu: '<path d="M4 6h16M4 12h16M4 18h16"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7h.01"/>',
  edit: '<path d="m15 4 5 5M4 20l5-1L21 7a2 2 0 0 0-5-5L4 14v6Z"/>',
  refresh: '<path d="M20 8a8 8 0 1 0 0 8M20 3v5h-5"/>',
};
export const icon = (name, cls = '') =>
  `<svg class="icon ${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[name] || paths.grid}</svg>`;
export const badge = (text, tone = 'green') => `<span class="badge ${tone}">${esc(text)}</span>`;
export const button = (label, action, glyph = '', cls = '', extra = '') =>
  `<button type="button" class="btn ${cls}" data-action="${action}" ${extra}>${glyph ? icon(glyph) : ''}${esc(label)}</button>`;
export const empty = (
  title = 'Здесь пока нет записей',
  description = 'Измените фильтр или добавьте первую запись.',
) => `<div class="empty">${icon('box')}<h3>${esc(title)}</h3><p>${esc(description)}</p></div>`;
export function heading(title, subtitle, actions = '') {
  return `<div class="page-heading"><div><div class="eyebrow">РАБОЧЕЕ ПРОСТРАНСТВО / ДЕМО</div><h1>${title}</h1><p>${subtitle}</p></div><div class="heading-actions">${actions}</div></div>`;
}
export function card(title, subtitle, body, action = '', cls = '') {
  return `<section class="card ${cls}"><div class="card-heading"><div><h2>${title}</h2>${subtitle ? `<p>${subtitle}</p>` : ''}</div>${action}</div>${body}</section>`;
}
export function stat(label, value, change, glyph = 'chart', tone = '', note = 'к предыдущему периоду') {
  return `<article class="stat ${tone}"><div class="stat-top"><span>${label}</span>${icon(glyph)}</div><strong>${value}</strong><div class="stat-bottom">${change == null ? '' : `<span class="delta ${change < 0 ? 'negative' : ''}">${change >= 0 ? '+' : ''}${pct(change)}</span>`}<span>${note}</span></div></article>`;
}
export function productArt(p) {
  const shapes = {
    hoodie:
      '<path d="m31 27-15 9 8 17 9-6-3 29h40l-3-29 9 6 8-17-15-9-9-6H40Z"/><path d="M40 21q10-14 20 0l-3 12H43ZM39 58h22v12H39z" fill="none" stroke="rgba(0,0,0,.2)"/>',
    shirt: '<path d="m32 25-17 12 9 16 12-6v29h28V47l12 6 9-16-17-12-8-3q-10 11-20 0Z"/>',
    pants:
      '<path d="M31 22h38l-3 59H52l-2-36-2 36H33Z"/><path d="M31 29h38M50 23v14" fill="none" stroke="rgba(0,0,0,.2)"/>',
    vest: '<path d="M35 24q15 12 30 0l6 17-7 7v30H36V48l-7-7Z"/><path d="M50 32v43M37 48h26M37 60h26" stroke="rgba(0,0,0,.2)"/>',
    cup: '<path d="M25 30h42v33q0 15-21 15T25 63Z"/><path d="M67 36h6q20 1 9 19-4 7-15 6" fill="none" stroke="currentColor" stroke-width="7"/><ellipse cx="46" cy="30" rx="21" ry="5" fill="rgba(0,0,0,.15)"/>',
    vase: '<path d="M40 20h20l-4 22q24 23 9 38H35q-15-15 9-38Z"/><path d="M40 57v16M50 50v27M60 57v16" stroke="rgba(255,255,255,.35)" stroke-width="3"/>',
    blanket:
      '<path d="M25 23h47l4 53H29Z"/><path d="M25 35h48M27 49h47M28 63h47M38 23l4 53M53 23l4 53" fill="none" stroke="rgba(255,255,255,.45)" stroke-width="3"/>',
    candle:
      '<rect x="29" y="36" width="42" height="43" rx="6"/><ellipse cx="50" cy="36" rx="21" ry="7" fill="rgba(255,255,255,.6)"/><path d="M50 35v-8q-9-5 0-14 10 10 0 14" fill="#b98245"/>',
    plate:
      '<ellipse cx="50" cy="66" rx="33" ry="13"/><ellipse cx="50" cy="54" rx="30" ry="13"/><ellipse cx="50" cy="43" rx="28" ry="18"/><ellipse cx="50" cy="43" rx="19" ry="11" fill="none" stroke="rgba(255,255,255,.65)" stroke-width="3"/>',
    pillow:
      '<path d="M25 25q25 5 50 0-5 25 0 50-25-5-50 0 5-25 0-50Z"/><path d="M31 31q19 5 38 0-5 19 0 38-19-5-38 0 5-19 0-38Z" fill="none" stroke="rgba(255,255,255,.4)"/>',
  };
  return `<svg class="product-art" viewBox="0 0 100 100" style="color:${esc(p.color)}" aria-hidden="true"><ellipse cx="51" cy="84" rx="29" ry="4" fill="#000" opacity=".06"/><g fill="currentColor">${shapes[p.shape] || shapes.shirt}</g></svg>`;
}
export function productName(p) {
  return `<button class="product-name" data-action="product" data-id="${esc(p.id)}"><span class="thumb">${productArt(p)}</span><span><strong>${esc(p.name)}</strong><small>${esc(p.sku)}</small></span></button>`;
}
export function table(headers, rows, cls = '') {
  return `<div class="table-wrap ${cls}"><table><thead><tr>${headers.map((h) => `<th>${h}</th>`).join('')}</tr></thead><tbody>${rows.map((row) => `<tr>${row.map((c) => `<td>${c}</td>`).join('')}</tr>`).join('')}</tbody></table>${!rows.length ? empty() : ''}</div>`;
}
export function progress(value, cls = '') {
  return `<span class="progress ${cls}"><span style="width:${Math.max(0, Math.min(100, value))}%"></span></span>`;
}
let chartId = 0;
export function chart(series, labels = [], options = {}) {
  if (!series.length) return empty();
  const values = series.map((n) => Number(n) || 0);
  const max = Math.max(...values, 1) * 1.18;
  const width = 720,
    height = 234,
    top = 16,
    bottom = 32,
    left = 48;
  const x = (i) => left + (i * (width - left - 14)) / Math.max(values.length - 1, 1);
  const y = (value) => height - bottom - (value / max) * (height - top - bottom);
  const coords = values.map((v, i) => `${x(i)},${y(v)}`).join(' ');
  const id = `gradient-${++chartId}`;
  const grid = [0, 0.25, 0.5, 0.75, 1]
    .map(
      (part) =>
        `<line x1="${left}" x2="${width}" y1="${y(max * part)}" y2="${y(max * part)}" stroke="#e8ece7" stroke-dasharray="3 4"/><text x="0" y="${y(max * part) + 4}" fill="#939b94" font-size="10">${short(max * part)}</text>`,
    )
    .join('');
  const prior = values.map((v, i) => `${x(i)},${y(v * (0.7 + Math.sin(i) * 0.07))}`).join(' ');
  return `<svg class="chart" viewBox="0 0 ${width} ${height}" role="img" aria-label="${esc(options.title || 'Динамика показателя, демонстрационные значения')}"><defs><linearGradient id="${id}" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#86b597" stop-opacity=".23"/><stop offset="1" stop-color="#86b597" stop-opacity="0"/></linearGradient></defs>${grid}<polygon points="${left},${height - bottom} ${coords} ${x(values.length - 1)},${height - bottom}" fill="url(#${id})"/>${options.comparison ? `<polyline points="${prior}" fill="none" stroke="#bec6b7" stroke-width="2" stroke-dasharray="5 5"/>` : ''}<polyline points="${coords}" fill="none" stroke="#37765a" stroke-width="2.6" stroke-linejoin="round"/>${values.map((v, i) => `<circle cx="${x(i)}" cy="${y(v)}" r="4" fill="#fff" stroke="#37765a" stroke-width="2"><title>${esc(labels[i] || i + 1)}: ${num(v)}${options.unit === 'count' ? ' шт.' : ' ₽'}</title></circle>`).join('')}${labels.map((label, i) => (i % Math.max(1, Math.ceil(values.length / 7)) === 0 ? `<text x="${x(i)}" y="${height - 6}" text-anchor="middle" fill="#8a948d" font-size="10">${esc(label)}</text>` : '')).join('')}</svg>`;
}
export const field = (name, label, value = '', type = 'text', attrs = '') =>
  `<label class="field">${label}<input name="${name}" type="${type}" value="${esc(value)}" ${attrs}></label>`;
export const selectField = (name, label, options, value = '') =>
  `<label class="field">${label}<select name="${name}">${options.map(([id, text]) => `<option value="${esc(id)}" ${String(value) === String(id) ? 'selected' : ''}>${esc(text)}</option>`).join('')}</select></label>`;
export const note = (text, tone = '') =>
  `<div class="notice ${tone}">${icon('info')}<span>${text}</span></div>`;
