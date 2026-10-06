from contextlib import asynccontextmanager
from datetime import date
import json
from types import SimpleNamespace

import pytest

from services.external_marketing import (
    external_marketing_formula,
    external_target_matches,
)
from services.sheets.rnp_sku_builder import HeaderColumn, RnpSkuBuilder
from services.storage import rnp_sku_metrics
from services.storage.rnp_sku_metrics import RnpSkuDayMetrics


@pytest.mark.parametrize("value,target,expected", [
    ("Альгитин_1л", "1", False),
    ("Альгитин_1л", "Альгитин", False),
    ("Альгитин_1л", "Альгитин_1л", True),
    (" АЛЬГИТИН_1Л\xa0", "альгитин_1л", True),
    ("Group  A", "Group A", True),
    (1, "1", True),
    (1.0, "1", True),
    (97789817, "97789817", True),
    ("sku*", "sku*", True),
    ("sku123", "sku*", False),
    ("sku?", "sku?", True),
    ("sku(1)+", "sku(1)+", True),
    ("", "", False),
    (None, "", False),
    ("", "sku", False),
    ("sku1, sku2", "sku1", False),
])
def test_targets_are_complete_dropdown_values(value, target, expected):
    assert external_target_matches(value, target) is expected


def test_cluster_uses_one_budget_sum_and_union_not_sum_of_member_budgets():
    targets = ["$A$1", "'_Технический'!B4", "'_Технический'!B5"]
    formula = external_marketing_formula("CX$4", targets + [targets[0]])
    assert formula.count("SUMPRODUCT(") == 1
    assert formula.count("$G$5:$G$1000/") == 1
    assert "SEARCH(" not in formula and "MATCH(" not in formula
    assert formula.count('$A$1&""') == 1
    assert 'CHAR(160)' in formula and 'LOWER(TRIM(' in formula
    assert ')>0)*' in formula
    assert "CX$4" in formula


def test_brandmart_placement_matches_member_but_not_numeric_group():
    placement = "Альгитин_1л"
    targets = ["1", "Лонгафор_50таблеток", "Альгитин_1л"]
    # The old substring matching produced two matches and doubled 44,444 RUB.
    assert sum(target.lower() in placement.lower() for target in targets) == 2
    assert sum(external_target_matches(placement, target) for target in targets) == 1
    assert external_marketing_formula("E$4", []) == "=0"


@pytest.mark.asyncio
@pytest.mark.parametrize("vendor,expected", [
    ("Альгитин_1л", 44444 / 3), ("1", 0), ("Альгитин", 0),
    ("Лонгафор_50таблеток", 0), (" альгитин_1л ", 44444 / 3),
])
async def test_db_loader_uses_same_exact_target_rule(monkeypatch, vendor, expected):
    payloads = [
        {"left": ["", "2026-10-02", "2026-10-04", "", False, False, 44444, "Альгитин_1л"]},
        {"left": ["", "2026-10-02", "2026-10-04", "", False, False, 999, ""]},
        {"left": ["", "2026-10-04", "2026-10-02", "", False, False, 999, "Альгитин_1л"]},
        {"left": ["", "", "2026-10-04", "", False, False, 999, "Альгитин_1л"]},
    ]

    @asynccontextmanager
    async def session():
        async def execute(*args):
            return SimpleNamespace(scalars=lambda: SimpleNamespace(
                all=lambda: [json.dumps(p) for p in payloads] + ["null", "bad json"],
            ))
        yield SimpleNamespace(execute=execute)

    monkeypatch.setattr(rnp_sku_metrics, "get_session", session)
    result = await rnp_sku_metrics._load_external_ads_by_day(
        spreadsheet_id="test", vendor_code=vendor,
        date_from=date(2026, 10, 1), date_to=date(2026, 10, 5),
    )
    assert result == {
        "2026-10-01": 0, "2026-10-02": round(expected, 2),
        "2026-10-03": round(expected, 2), "2026-10-04": round(expected, 2),
        "2026-10-05": 0,
    }


@pytest.mark.parametrize("cached_spend", [0, 999])
def test_sku_expenses_follow_live_sheet_not_stale_db(cached_spend):
    builder = RnpSkuBuilder()
    columns = [
        HeaderColumn("E", "04.10.2026", "воскресенье", False, date(2026, 10, 4)),
        HeaderColumn("F", "04.10-04.10", "неделя", True, None),
    ]
    matrix = [["", ""] for _ in range(121)]
    metric = RnpSkuDayMetrics(external_ad_spend_rub=cached_spend)
    builder._fill_daily_column(matrix, 0, columns, metric, [])
    assert matrix[110 - 6][0] == external_marketing_formula("E$4", ["$B$1"])
    assert "E110" in matrix[112 - 6][0]
    builder._fill_weekly_column(matrix, 1, columns, 0, {"2026-10-04": metric})
    assert matrix[110 - 6][1] == '=IFERROR(SUM(E110:E110);"")'
    _, c, d = builder._summary_celldata_for_row(
        r=110, last_col_letter="F", columns=columns, row_values=matrix[110 - 6],
    )
    assert "E110:F110" in c["userEnteredValue"]["formulaValue"]
    assert 'E$5:F$5<>"неделя"' in d["userEnteredValue"]["formulaValue"]
