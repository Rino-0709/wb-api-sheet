"""Small, deterministic daily reports based only on cached WB funnel data."""
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from html import escape

MSK = timezone(timedelta(hours=3))


def reporting_day(now: datetime) -> date | None:
    local = now.astimezone(MSK)
    return local.date() - timedelta(days=1) if local.hour >= 10 else None


def render_digest(name: str, day: date, rows: list[dict]) -> str:
    current = [r for r in rows if r['report_date'] == day]
    title = f'<b>{escape(name[:100])}</b>\nСводка за {day:%d.%m.%Y}\n'
    if not current:
        return title + '\nДанные WB за вчера ещё не поступили. Это не означает отсутствие заказов. Проверьте таблицу позднее.'

    def total(items, field):
        return sum(float(r.get(field) or 0) for r in items)

    def number(value):
        return f'{value:,.0f}'.replace(',', ' ')

    orders = total(current, 'order_count')
    carts = total(current, 'cart_count')
    lines = [title,
             f'Заказы: <b>{number(orders)} шт.</b> на {number(total(current, "order_sum"))} ₽',
             f'Выкупы: {number(total(current, "buyout_count"))} шт. на {number(total(current, "buyout_sum"))} ₽',
             f'Конверсия корзина → заказ: {orders / carts * 100:.1f}%' if carts else 'Конверсия корзина → заказ: нет данных о корзинах']
    history = defaultdict(list)
    for row in rows:
        if day - timedelta(days=7) <= row['report_date'] < day:
            history[row['nm_id']].append(row)
    alerts = []
    for row in current:
        previous = history[row['nm_id']]
        # Require all seven days, not a misleading average over a partial load.
        if len({r['report_date'] for r in previous}) != 7:
            continue
        prior_orders = total(previous, 'order_count')
        prior_carts = total(previous, 'cart_count')
        qty = float(row.get('order_count') or 0)
        cart = float(row.get('cart_count') or 0)
        reason = None
        score = 0
        if cart >= 20 and prior_carts >= 140 and prior_orders >= 14:
            before = prior_orders / prior_carts * 100
            after = qty / cart * 100
            if before - after >= 2 and after <= before * .75:
                score = (before - after) / before
                reason = f'конверсия корзина → заказ {after:.1f}% против {before:.1f}% за предыдущие 7 дней. Проверьте цену и условия доставки.'
        average = prior_orders / 7
        if reason is None and average >= 5 and qty <= average * .5:
            score = (average - qty) / average
            reason = f'заказы {number(qty)} против {average:.1f} в день за предыдущие 7 дней. Проверьте остатки, трафик и рекламу.'
        if reason:
            vendor = escape(str(row.get('vendor_code') or row['nm_id'])[:60])
            nm_id = int(row['nm_id'])
            alerts.append((score, nm_id, f'• <a href="https://www.wildberries.ru/catalog/{nm_id}/detail.aspx">{vendor}</a> (WB {nm_id}): {reason}'))
    if alerts:
        lines += ['\n<b>Обратите внимание на:</b>']
        lines += [item[2] for item in sorted(alerts, key=lambda a: (-a[0], a[1]))[:3]]
    else:
        lines.append('\n<b>Обратите внимание на:</b> подтверждённых сигналов по заданным порогам нет либо недостаточно истории.')
    lines.append('\nДанные предварительные: WB может дополнить их. Выкупы по данным воронки могут уточняться позднее. Сравнение не учитывает сезонность; рекомендации не устанавливают причину падения.')
    return '\n'.join(lines)
