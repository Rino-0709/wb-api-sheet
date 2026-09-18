import { isDateKey, calendarPeriod, shiftDate } from './dates.js';
import { esc, icon } from './ui.js';

const label = (value) =>
  new Date(`${value}T12:00:00Z`).toLocaleDateString('ru-RU', {
    day: 'numeric',
    month: 'long',
    year: 'numeric',
    timeZone: 'UTC',
  });
const nextMonth = (month, delta) => {
  const [year, number] = month.split('-').map(Number);
  return new Date(Date.UTC(year, number - 1 + delta, 1, 12)).toISOString().slice(0, 7);
};

export function openRangePicker({ value, min, max, onApply, limitsLabel = 'Диапазон демо' }) {
  const normalizePeriod = (input) => calendarPeriod(input, min, max);
  const trigger = document.activeElement;
  const dialog = document.createElement('dialog');
  dialog.id = 'range-dialog';
  dialog.className = 'range-dialog';
  dialog.setAttribute('aria-labelledby', 'range-title');
  dialog.setAttribute('aria-describedby', 'range-hint');
  document.body.append(dialog);
  let chosen = normalizePeriod(value, max),
    anchor = null,
    hover = null;
  let month = chosen.from.slice(0, 7);
  const close = () => dialog.close();
  dialog.addEventListener('close', () => {
    dialog.remove();
    if (trigger?.isConnected) trigger.focus();
  });
  const preview = () => (anchor ? normalizePeriod({ from: anchor, to: hover || anchor }, max) : chosen);
  function highlight() {
    const range = preview();
    dialog.querySelectorAll('[data-date]').forEach((button) => {
      const d = button.dataset.date;
      const included = d >= range.from && d <= range.to;
      button.classList.toggle('in-range', included);
      button.classList.toggle('range-edge', d === range.from || d === range.to);
      button.classList.toggle('range-preview', !!anchor && included);
      button.setAttribute('aria-pressed', String(included));
    });
    dialog.querySelector('#range-summary').textContent =
      `${label(range.from)} — ${label(range.to)} · ${range.days} дн. включительно`;
    dialog.querySelector('#range-hint').textContent = anchor
      ? 'Теперь выберите вторую границу: раньше или позже первой. Для одного дня нажмите его ещё раз.'
      : 'Нажмите две даты в любом порядке. Выделенные дни войдут в отчёт.';
    dialog.querySelector('[data-range-action="apply"]').disabled = !!anchor;
  }
  function monthMarkup(key) {
    const start = `${key}-01`,
      after = `${nextMonth(key, 1)}-01`;
    const offset = (new Date(`${start}T12:00:00Z`).getUTCDay() + 6) % 7;
    const days = Number(shiftDate(after, -1).slice(-2));
    const title = new Date(`${start}T12:00:00Z`).toLocaleDateString('ru-RU', {
      month: 'long',
      year: 'numeric',
      timeZone: 'UTC',
    });
    return `<section class="calendar-month"><h3>${title}</h3><div class="calendar-grid">
      ${['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'].map((d) => `<span class="weekday">${d}</span>`).join('')}
      ${'<span></span>'.repeat(offset)}${Array.from({ length: days }, (_, i) => {
        const d = `${key}-${String(i + 1).padStart(2, '0')}`;
        return `<button type="button" data-date="${d}" aria-label="${label(d)}" ${d < min || d > max ? 'disabled' : ''}>${i + 1}</button>`;
      }).join('')}</div></section>`;
  }
  function render(focusDate) {
    const second = nextMonth(month, 1);
    dialog.innerHTML = `<div class="dialog-header"><h2 id="range-title">Выберите период</h2><button type="button" class="icon-btn" data-range-action="cancel" aria-label="Закрыть календарь">${icon('close')}</button></div>
      <p class="muted calendar-limits">${esc(limitsLabel)}: ${label(min)} — ${label(max)}. Дни вне этих границ недоступны.</p>
      <div class="calendar-toolbar"><button class="icon-btn" type="button" data-range-action="prev" aria-label="Предыдущий месяц" ${month <= min.slice(0, 7) ? 'disabled' : ''}>←</button>
      <label class="field">Месяц<select aria-label="Месяц календаря" id="calendar-month">${(() => {
        const options = [];
        for (let key = min.slice(0, 7); key <= max.slice(0, 7); key = nextMonth(key, 1))
          options.push(
            `<option value="${key}" ${key === month ? 'selected' : ''}>${label(key + '-01').replace(/^1 /, '')}</option>`,
          );
        return options.join('');
      })()}</select></label>
      <button class="icon-btn" type="button" data-range-action="next" aria-label="Следующий месяц" ${month >= max.slice(0, 7) ? 'disabled' : ''}>→</button></div>
      <p id="range-hint" class="calendar-hint"></p>
      <div class="calendar-months">${monthMarkup(month)}${second <= max.slice(0, 7) ? monthMarkup(second) : ''}</div>
      <form id="range-manual" class="calendar-manual"><label class="field">Первая дата<input name="first" type="date" min="${min}" max="${max}" value="${chosen.from}" required></label>
      <label class="field">Вторая дата<input name="second" type="date" min="${min}" max="${max}" value="${chosen.to}" required></label><button type="submit" class="btn small">Показать даты</button></form>
      <div class="calendar-footer"><p id="range-summary" role="status" aria-live="polite"></p><div class="form-actions"><button class="btn" type="button" data-range-action="cancel">Отмена</button><button class="btn primary" type="button" data-range-action="apply">Применить период</button></div></div>`;
    highlight();
    if (focusDate) dialog.querySelector(`[data-date="${esc(focusDate)}"]`)?.focus({ preventScroll: true });
  }
  dialog.addEventListener('click', (event) => {
    const b = event.target.closest('button');
    if (!b || b.disabled) return;
    if (b.dataset.date) {
      if (!anchor) {
        anchor = b.dataset.date;
        hover = anchor;
      } else {
        chosen = normalizePeriod({ from: anchor, to: b.dataset.date }, max);
        anchor = null;
        hover = null;
        dialog.querySelector('[name="first"]').value = chosen.from;
        dialog.querySelector('[name="second"]').value = chosen.to;
      }
      highlight();
      return;
    }
    const action = b.dataset.rangeAction;
    if (action === 'cancel') close();
    if (action === 'apply' && !anchor) {
      const result = { ...chosen };
      close();
      onApply(result);
    }
    if (action === 'prev' || action === 'next') {
      month = nextMonth(month, action === 'prev' ? -1 : 1);
      render();
      dialog.querySelector(`[data-range-action="${action}"]`)?.focus();
    }
  });
  dialog.addEventListener('change', (event) => {
    if (event.target.id === 'calendar-month') {
      month = event.target.value;
      render();
      dialog.querySelector('#calendar-month').focus();
    }
  });
  dialog.addEventListener('input', (event) => {
    if (!event.target.matches('#range-manual input')) return;
    const form = dialog.querySelector('#range-manual');
    const first = form.elements.first.value,
      second = form.elements.second.value;
    anchor = null;
    hover = null;
    if (!form.checkValidity() || !isDateKey(first) || !isDateKey(second)) {
      dialog.querySelector('[data-range-action="apply"]').disabled = true;
      dialog.querySelector('#range-hint').textContent = 'Заполните обе даты в пределах доступного диапазона.';
      return;
    }
    chosen = normalizePeriod({ from: first, to: second }, max);
    highlight();
  });
  for (const type of ['pointerover', 'focusin'])
    dialog.addEventListener(type, (event) => {
      const b = event.target.closest('[data-date]');
      if (anchor && b && !b.disabled) {
        hover = b.dataset.date;
        highlight();
      }
    });
  dialog.addEventListener('keydown', (event) => {
    const d = event.target.dataset.date;
    const delta = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 }[event.key];
    if (!d || !delta) return;
    event.preventDefault();
    const target = shiftDate(d, delta);
    if (target < min || target > max) return;
    if (!dialog.querySelector(`[data-date="${target}"]`)) {
      month = target.slice(0, 7);
      render(target);
    } else dialog.querySelector(`[data-date="${target}"]`).focus();
  });
  dialog.addEventListener('submit', (event) => {
    event.preventDefault();
    event.stopPropagation();
    const f = event.target;
    if (!f.reportValidity()) return;
    const data = new FormData(f),
      first = data.get('first'),
      second = data.get('second');
    if (!isDateKey(first) || !isDateKey(second)) return;
    chosen = normalizePeriod({ from: first, to: second }, max);
    anchor = null;
    hover = null;
    month = chosen.from.slice(0, 7);
    render(chosen.from);
  });
  dialog.addEventListener('click', (event) => {
    if (event.target !== dialog) return;
    const r = dialog.getBoundingClientRect();
    if (
      event.clientX < r.left ||
      event.clientX > r.right ||
      event.clientY < r.top ||
      event.clientY > r.bottom
    )
      close();
  });
  render();
  dialog.showModal();
}
