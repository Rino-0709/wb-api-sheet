import pytest

from services.sheets.cluster_ad_costs import advertising_period_ratios


def test_ratios_use_totals_not_daily_averages():
    days = [dict(ad_spend=100, orders_rub=100, buyouts_rub=50,
                 ad_clicks=1, ad_views=10, ad_orders=1, orders_qty=2, buyouts_qty=1),
            dict(ad_spend=100, orders_rub=10000, buyouts_rub=5000,
                 ad_clicks=99, ad_views=9900, ad_orders=99, orders_qty=198, buyouts_qty=99)]
    result = advertising_period_ratios(days)
    assert result['drr_orders'] == pytest.approx(200 / 10100 * 100)
    assert result['drr_buyouts'] == pytest.approx(200 / 5050 * 100)
    assert result['ad_ctr'] == pytest.approx(100 / 9910 * 100)
    assert result['ad_cpc'] == 2
    assert result['cpo'] == 2
    assert result['cps'] == 4


def test_missing_sources_and_zero_denominators():
    assert set(advertising_period_ratios([]).values()) == {'-'}
    result = advertising_period_ratios([dict(ad_spend=0, ad_orders=0,
                                            ad_clicks=10, ad_views=100)])
    assert result['ad_cpc'] == 0
    assert result['ad_ctr'] == 10
    assert result['cpo'] == '-'
    assert result['drr_orders'] == 0
    assert advertising_period_ratios([{'ad_spend': 100}, {'ad_spend': '-'}])['drr_orders'] == '-'


def test_builder_writes_numeric_week_ratios_without_counting_week_columns():
    import ast
    from pathlib import Path
    from typing import Any
    from services.sheets.cluster_ad_costs import (
        SERVER_AD_KEYS, SERVER_DRR_KEYS, average_cost, numeric_sum, PERIOD_RATIO_KEYS,
    )
    path = Path(__file__).parents[1] / 'services/sheets/rnp_cluster_builder.py'
    tree = ast.parse(path.read_text(encoding='utf-8'))
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
              and n.name == '_build_cluster_week_formula_data')
    keys = (*SERVER_AD_KEYS, *SERVER_DRR_KEYS, 'cpo', 'cps')
    rows = {key: i + 6 for i, key in enumerate(keys)}
    summary = {key: [[1, 99999, 1]] for key in (*keys, 'orders_qty', 'orders_rub')}
    summary['ad_spend'] = [[100, 99999, 100]]
    summary['orders_rub'] = [[100, 99999, 10000]]
    scope = dict(Any=Any, SERVER_AD_KEYS=SERVER_AD_KEYS, SERVER_DRR_KEYS=SERVER_DRR_KEYS,
                 average_cost=average_cost, numeric_sum=numeric_sum,
                 advertising_period_ratios=advertising_period_ratios,
                 week_specs=[dict(col='G', start_date=1, end_date=2)],
                 column_specs=[dict(kind='day', date=1), dict(kind='week'), dict(kind='day', date=2)],
                 DATA_START_ROW=6, total_rows=6 + len(keys) - 1, selected_members=[1],
                 row_by_key=rows, summary_matrix_by_key=summary,
                 detail_matrix_by_key={'buyouts_qty': [[1, 99999, 1]],
                                       'buyouts_rub': [[50, 99999, 5000]]},
                 avg_like_keys=set(PERIOD_RATIO_KEYS), _cluster_week_formula=lambda *_: '=OLD()')
    exec(compile(ast.Module(body=[fn], type_ignores=[]), str(path), 'exec'), scope)
    values = scope['_build_cluster_week_formula_data']()[0]['values']
    assert values[rows['drr_orders'] - 6][0] == pytest.approx(200 / 10100 * 100)
    assert all(isinstance(values[rows[key] - 6][0], (int, float)) for key in PERIOD_RATIO_KEYS)
    scope['selected_members'] = []
    assert all(v == [''] for v in scope['_build_cluster_week_formula_data']()[0]['values'])
