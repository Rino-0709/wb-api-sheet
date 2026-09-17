from datetime import date, datetime, timedelta, timezone

from services.daily_digest import render_digest, reporting_day

DAY = date(2026, 9, 16)


def rows(orders=4, carts=100, previous_orders=20, nm=1, vendor='SKU'):
    return [dict(report_date=DAY - timedelta(days=i), nm_id=nm, vendor_code=vendor,
                 order_count=orders if i == 0 else previous_orders, cart_count=carts,
                 order_sum=1000, buyout_count=2, buyout_sum=500) for i in range(8)]


def test_moscow_ten_and_midnight():
    assert reporting_day(datetime(2026, 9, 17, 6, 59, tzinfo=timezone.utc)) is None
    assert reporting_day(datetime(2026, 9, 17, 7, tzinfo=timezone.utc)) == DAY
    assert reporting_day(datetime(2026, 9, 17, 20, 59, tzinfo=timezone.utc)) == DAY
    assert reporting_day(datetime(2026, 9, 17, 21, tzinfo=timezone.utc)) is None


def test_empty_is_not_zero_sales():
    message = render_digest('Shop', DAY, [])
    assert 'ещё не поступили' in message
    assert '0 шт.' not in message


def test_html_and_conversion_signal():
    message = render_digest('<shop>', DAY, rows(vendor='<sku>&'))
    assert '&lt;shop&gt;' in message
    assert '&lt;sku&gt;&amp;' in message
    assert '4.0% против 20.0%' in message
    assert 'WB 1' in message


def test_partial_history_no_signal():
    message = render_digest('Shop', DAY, rows()[:-1])
    assert 'Проверьте' not in message
    assert 'Обратите внимание на:' not in message


def test_stable_metrics_hide_empty_attention_section():
    message = render_digest('Shop', DAY, rows(orders=20, previous_orders=20))
    assert 'Обратите внимание на:' not in message


def test_compact_report_without_buyouts_or_disclaimer():
    message = render_digest('Shop', DAY, rows())
    assert 'Заказы:' in message
    assert 'Конверсия' in message
    assert 'Обратите внимание на:' in message
    assert 'Выкупы' not in message
    assert 'Данные предварительные' not in message
    assert 'Сравнение не учитывает сезонность' not in message


def test_small_samples_no_signal():
    assert 'Проверьте' not in render_digest('Shop', DAY, rows(0, 4, 1))


def test_zero_carts():
    assert 'нет данных о корзинах' in render_digest('Shop', DAY, rows(0, 0, 0))


def test_three_alerts_max_and_length():
    data = sum([rows(nm=i, vendor='<' * 100) for i in range(1, 20)], [])
    message = render_digest('<' * 100, DAY, data)
    assert message.count('href=') == 3
    assert len(message) < 4096


def test_order_decline_without_conversion_decline():
    data = rows(orders=2, carts=10, previous_orders=10)
    assert 'заказы 2 против 10.0' in render_digest('Shop', DAY, data)


def test_weighted_conversion_not_mean_of_percentages():
    data = rows(orders=10, carts=100)[:1] + rows(orders=9, carts=10, nm=2)[:1]
    assert '17.3%' in render_digest('Shop', DAY, data)


def test_no_comparison_to_other_cabinet_or_other_sku():
    data = rows(nm=2)[1:] + rows(nm=1)[:1]
    assert 'Проверьте' not in render_digest('Shop', DAY, data)
