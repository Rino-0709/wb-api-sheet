import json
from contextlib import asynccontextmanager
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from tests.test_cluster_label_layout import layout
from tests.test_cluster_value_batches import FakeRequest, FakeSheets, no_external_io, run_sync
from tests.test_value_batches import written_cells
from services.sheets import rnp_cluster_builder as builder
from services.sheets.cluster_label_layout import TEMPLATE_ANCHORS
from services.sheets.value_batches import json_payload_bytes
from services.storage.rnp_cluster_metrics import ClusterDayMetrics, ClusterMemberMetrics


DELETED_ROWS = [(8, 37), (71, 100), (134, 163), (165, 194), (197, 226),
                (255, 284), (286, 315), (318, 338), (343, 344), (348, 377),
                (379, 408), (412, 441), (443, 472), (476, 505), (507, 536),
                (553, 582), (585, 614)]
LEGACY_SUMMARIES = {
    6: "orders_qty", 7: "artificial_qty", 38: "organic_qty", 69: "orders_rub",
    70: "artificial_rub", 101: "organic_rub", 132: "plan_section", 133: "plan_qty",
    164: "plan_rub", 195: "blank_before_carts", 196: "carts_qty", 227: "blank_after_carts",
    228: "conv_cart", 229: "conv_order", 230: "blank_before_price", 231: "avg_price_before",
    232: "spp_pct", 233: "avg_price_after", 234: "blank_before_rating", 235: "avg_rating",
    236: "blank_before_drr", 237: "drr_orders", 238: "drr_buyouts", 239: "blank_before_ads",
    240: "ad_spend", 241: "ad_bid", 242: "ad_views", 243: "ad_clicks", 244: "ad_ctr",
    245: "ad_cpc", 246: "ad_baskets", 247: "ad_orders", 248: "blank_before_cpo_2",
    249: "cpo", 250: "cps", 251: "blank_before_buyouts_1", 252: "blank_before_buyouts_2",
    253: "buyout_pct", 254: "buyouts_qty", 285: "buyouts_rub", 316: "fbs_stock",
    317: "wb_stock", 339: "blank_oos", 340: "moving_total", 341: "moving_to_customer",
    342: "moving_from_customer",
    347: "frozen_cost_stock", 378: "frozen_cost_transit",
    411: "frozen_revenue_stock", 442: "frozen_revenue_transit",
    475: "frozen_profit_stock", 506: "frozen_profit_transit",
    345: "blank_before_frozen_cost", 346: "frozen_cost", 409: "blank_before_frozen_revenue",
    410: "frozen_revenue", 473: "blank_before_frozen_profit", 474: "frozen_profit",
    537: "blank_before_external_marketing", 538: "external_marketing", 539: "blank_1",
    540: "total_marketing", 541: "blank_2", 542: "marketing_pct", 543: "should_spend",
    544: "marketing_diff", 545: "cost_sum", 546: "commission_avg", 547: "commission_pct",
    548: "commission_rub", 549: "logistics_to", 550: "logistics_back", 551: "logistics_total",
    552: "roi_day", 583: "avg_profit_per_sale", 584: "profit_day",
}


def test_every_retained_row_matches_exact_user_deletions():
    removed = {row for start, end in DELETED_ROWS for row in range(start, end + 1)}
    assert len(removed) == 473
    expected = dict(LEGACY_SUMMARIES)
    for key, start in [("organic_qty", 39), ("organic_rub", 102)]:
        expected.update({start + index - 1: f"{key}__detail_{index}" for index in range(1, 31)})
    assert set(expected) == set(range(6, 615)) - removed
    scope, _ = layout()
    for old_row, key in expected.items():
        new_row = old_row - sum(row < old_row for row in removed)
        assert scope["entries"][new_row - 6]["key"] == key
    assert scope["total_rows"] == 141


def days_header(start, end):
    weekdays = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
    result = []
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        result.append(weekdays[day.weekday()])
        if day.weekday() == 6:
            result.append("неделя")
    return result


class CompactSheets(FakeSheets):
    def __init__(self):
        super().__init__()
        self.group = "A"
        self.count = 2
        self.header = []
        self.date_header = []
        self.columns = 5
        self.structure_writes = []
        self.cells = {}
        self.old_template = False

    def products(self):
        result = []
        for index in range(1, self.count + 1):
            row = [""] * 16
            row[1], row[4], row[7], row[12] = str(index), "A", index, f"vendor{index}"
            row[14], row[15] = (10 if index == 1 else 0), True
            result.append(row)
        row = list(result[0])
        row[1], row[4], row[7], row[12], row[14] = "100", "B", 100, "other", 5
        return result + [row]

    def batch_get(self, **kwargs):
        labels = [[TEMPLATE_ANCHORS.get(row, "")] for row in range(6, 142)]
        data = [[[self.group]], [row[1:] for row in self.products()], [self.header],
                self.products(), [] if self.old_template else labels, [self.date_header]]
        return FakeRequest({"valueRanges": [{"values": values} for values in data]})

    def get(self, **kwargs):
        return FakeRequest({"sheets": [{"properties": {
            "sheetId": 42, "gridProperties": {"rowCount": 141, "columnCount": self.columns},
        }}]})

    def batchUpdate(self, **kwargs):
        self.structure_writes.extend(kwargs["body"]["requests"])
        for request in kwargs["body"]["requests"]:
            props = request.get("updateSheetProperties", {}).get("properties", {})
            self.columns = props.get("gridProperties", {}).get("columnCount", self.columns)
            cells = request.get("updateCells", {})
            if cells.get("range", {}).get("startRowIndex") == 3 and len(cells.get("rows", [])) == 2:
                self.date_header, self.header = [
                    [cell["userEnteredValue"]["stringValue"] for cell in row["values"]]
                    for row in cells["rows"]
                ]
        return FakeRequest()

    def apply_writes(self):
        for sheet, row, col, value in written_cells([item for body in self.writes for item in body["data"]]):
            if sheet == "'РНП по склейке'!" and value is not None:
                self.cells[row, col] = value


@pytest.fixture
def data_sources(monkeypatch):
    @asynccontextmanager
    async def session():
        async def execute(*args):
            manual = {"left": ["", "2026-07-08", "2026-07-08", "", False, "", 30, "vendor1", ""],
                      "right": ["2026-07-08", "vendor1", 2]}
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: [json.dumps(manual)]))
        yield SimpleNamespace(execute=execute)

    async def metrics(self, spreadsheet_id, nm_ids, date_from, date_to):
        result = {}
        for offset in range((date_to - date_from).days + 1):
            members = {nm: ClusterMemberMetrics(
                nm_id=nm, order_count=10, order_sum=1000, cart_count=20, open_count=100,
                buyout_count=4, buyout_sum=320, avg_price_before=100, avg_price_after=80,
                ad_spend=10, has_ad_data=True, warehouse_total_qty=5, fbs_qty=2,
                warehouse_to_customer_qty=1, warehouse_return_qty=1,
            ) for nm in nm_ids}
            count = len(nm_ids)
            result[(date_from + timedelta(days=offset)).isoformat()] = ClusterDayMetrics(
                members=members, order_count=count * 10, order_sum=count * 1000,
                cart_count=count * 20, open_count=count * 100, buyout_count=count * 4,
                buyout_sum=count * 320, ad_spend=count * 10, has_ad_data=True,
                avg_price_before=100, avg_price_after=80, buyout_pct=40, spp_pct=20,
                warehouse_total_qty=count * 5,
                warehouse_named_qty={"Казань": count * 3, "Новый склад WB": count * 2},
                fbs_qty=count * 2,
                warehouse_to_customer_qty=count, warehouse_return_qty=count,
            )
        return result

    async def finance(self, spreadsheet_id, nm_ids, date_from, date_to):
        return [{"rrDate": (date_from + timedelta(days=offset)).isoformat(), "nmId": nm,
                 "sellerOperName": "Продажа", "docTypeName": "Продажа",
                 "retailPriceWithDisc": 100, "retailAmount": 400, "ppvzReward": 0,
                 "vw": 5, "vwNds": 0, "acquiringFee": 1, "deliveryService": 3,
                 "deliveryAmount": 1, "paidStorage": 2, "paidAcceptance": 1, "quantity": 4}
                for nm in nm_ids for offset in range((date_to - date_from).days + 1)]

    async def planning(*args):
        return {}, {f"{nm}|barcode:{nm}": {"day_08": 3, "avg_check": 80, "buyout_pct": .4}
                    for nm in range(1, 101)}

    monkeypatch.setattr(builder, "get_session", session)
    monkeypatch.setattr(builder.RnpClusterMetricsService, "build_metrics", metrics)
    monkeypatch.setattr(builder.FinanceDbService, "get_rows_for_nms", finance)
    monkeypatch.setattr("scripts.build_planning_sheet.load_or_build_planning_snapshot", planning)


def build(runner, service, *, fast, start=date(2026, 7, 8), end=date(2026, 7, 8)):
    service.writes = []
    service.structure_writes = []
    runner.run(builder.create_rnp_cluster_sheet(
        SimpleNamespace(_svc=service, _run_sync=run_sync), "compact-test", 42,
        start, end, fast_values_only=fast, skip_formatting=True,
    ))
    service.apply_writes()


def test_fast_totals_survive_removing_their_detail_rows(no_external_io, data_sources):
    service = CompactSheets()
    build(no_external_io, service, fast=True)
    expected = {6: 20, 7: 2, 8: 18, 39: 2000, 40: 200, 41: 1800,
                73: 6, 74: 480, 76: 40, 90: 20, 103: 40, 104: 8, 105: 640,
                106: 4, 107: 10, 110: 2, 111: 2, 113: 90, 114: 70, 115: 20,
                117: 1800, 118: 1400, 119: 400, 122: 1330, 123: 380,
                132: 10, 133: 10, 134: 2, 135: 12, 136: 6, 137: 0, 138: 6,
                139: 570, 141: 526}
    for row, value in expected.items():
        assert service.cells[row, 5] == pytest.approx(value), row
    assert service.cells[121, 5] == '=IF($A$1="";"";IF(OR(E117="-";E113="-");"-";N(E117)-N(E113)))'
    assert service.cells[140, 5] == '=IF($A$1="";"";IF(AND(ISNUMBER(E141);ISNUMBER(E104);E104>0);E141/E104;"-"))'
    assert service.cells[9, 1] == "vendor1" and service.cells[42, 1] == "vendor1"
    assert service.cells[10, 1] == "vendor2" and service.cells[43, 1] == "vendor2"
    assert service.cells[108, 5] == ""
    assert not any(item['range'] == "'_Технический'!D4"
                   for body in service.writes for item in body['data'])


@pytest.mark.parametrize("fast", [False, True])
def test_wb_stock_includes_unlisted_warehouses_but_not_fbs(no_external_io, data_sources, fast):
    service = CompactSheets()
    build(no_external_io, service, fast=fast)
    assert service.cells[107, 5] == 10  # Six in Kazan, four in a new warehouse.
    assert service.cells[106, 5] == 4   # FBS is a separate metric.
    service.group = "B"
    build(no_external_io, service, fast=fast)
    assert service.cells[107, 5] == 5


@pytest.mark.parametrize("fast", [False, True])
@pytest.mark.parametrize("start,end", [
    (date(2026, 7, 6), date(2026, 7, 12)),  # Full week.
    (date(2026, 7, 8), date(2026, 7, 12)),  # First partial week.
    (date(2026, 7, 12), date(2026, 7, 12)),  # A Sunday-only week.
    (date(2026, 7, 8), date(2026, 7, 19)),  # Adjacent weeks must not overlap.
])
def test_weekly_logistics_sums_components_instead_of_averaging(
    no_external_io, data_sources, monkeypatch, fast, start, end,
):
    amounts = {0: (12.5, 2.5), 1: (30, 0), 2: (0, 4),
               3: None, 4: (14, 6), 5: (0, 0), 6: (21, 7)}

    async def finance(self, spreadsheet_id, nm_ids, date_from, date_to):
        rows = []
        for offset in range((date_to - date_from).days + 1):
            day = date_from + timedelta(days=offset)
            if amounts[day.weekday()] is None:
                continue
            forward, backward = amounts[day.weekday()]
            for nm in nm_ids:
                rows += [
                    {"rrDate": day.isoformat(), "nmId": nm, "deliveryService": forward,
                     "deliveryAmount": 1, "returnAmount": 0},
                    {"rrDate": day.isoformat(), "nmId": nm, "deliveryService": backward,
                     "deliveryAmount": 0, "returnAmount": 1},
                ]
        return rows

    monkeypatch.setattr(builder.FinanceDbService, "get_rows_for_nms", finance)
    service = CompactSheets()
    for group, count, refresh_fast in [("A", 2, fast), ("B", 1, True)]:
        service.group = group
        build(no_external_io, service, fast=refresh_fast, start=start, end=end)
        week_start = 5
        day = start
        expected_week = [0.0, 0.0]
        for col, weekday in enumerate(service.header, 5):
            if weekday != "неделя":
                forward, backward = amounts[day.weekday()] or (0, 0)
                expected_week[0] += forward * count
                expected_week[1] += backward * count
                day += timedelta(days=1)
                continue
            totals = []
            for row in (136, 137, 138):
                # These short fixtures stay within A:Z; single-day ranges have no colon.
                first, last = chr(64 + week_start), chr(64 + col - 1)
                span = f"{first}{row}:{last}{row}" if first != last else f"{first}{row}"
                expected_formula = f'=ЕСЛИ($A$1="";"";ЕСЛИ(СЧЁТ({span})>0;СУММ({span});"-"))'
                assert service.cells[row, col] == expected_formula
                numbers = [service.cells[row, daily_col] for daily_col in range(week_start, col)
                           if isinstance(service.cells[row, daily_col], (int, float))]
                totals.append(sum(numbers))
            assert totals[:2] == pytest.approx(expected_week)
            assert totals[2] == pytest.approx(sum(totals[:2]))
            week_start, expected_week = col + 1, [0.0, 0.0]
        for row in (136, 137, 138):
            assert "SUM(FILTER(" in service.cells[row, 3]
            assert "AVERAGE(FILTER(" in service.cells[row, 4]


def test_full_build_keeps_manual_formulas_without_deleted_cell_references(no_external_io, data_sources):
    service = CompactSheets()
    service.count = 30
    build(no_external_io, service, fast=False)
    assert service.cells[7, 5].startswith("=SUM(")
    assert service.cells[40, 5].startswith("=SUM(")
    assert "Внешняя реклама и самовыкупы" in service.cells[42, 5]
    assert "E71" not in service.cells[42, 5]  # Former artificial_rub detail row.
    assert service.cells[104, 5] == 120 and service.cells[105, 5] == 9600
    assert service.cells[113, 5] == 90 and service.cells[117, 5] == 27000
    for (_, _), value in service.cells.items():
        if isinstance(value, str) and value.startswith("="):
            assert "#REF!" not in value
            assert len(value) < 50_000
    assert all(row <= 141 for row, _ in service.cells)


@pytest.mark.parametrize("fast", [False, True])
def test_external_ad_rows_are_matched_once_in_both_refresh_modes(no_external_io, data_sources, fast):
    from services.external_marketing import external_marketing_formula

    service = CompactSheets()
    build(no_external_io, service, fast=fast)
    targets = ["$A$1"] + [
        f'IFERROR(INDEX(\'_Технический\'!$B$4:$B$33;{index});"")'
        for index in range(1, 31)
    ]
    expected = '=IF($A$1="";"";' + external_marketing_formula("E$4", targets)[1:] + ')'
    assert service.cells[125, 5] == expected
    assert expected.count("SUMPRODUCT(") == 1
    assert "SEARCH(" not in expected
    assert len(expected) < 10_000
    service.group = "B"
    build(no_external_io, service, fast=True)
    assert service.cells[125, 5] == expected
    assert not any(item['range'] == "'РНП по склейке'!E6:E141"
                   for body in service.writes for item in body['data'])


def test_switch_and_deselect_clear_old_details_without_rebuilding_layout(no_external_io, data_sources):
    service = CompactSheets()
    build(no_external_io, service, fast=True)
    service.group = "B"
    build(no_external_io, service, fast=True)
    assert service.cells[9, 1] == service.cells[42, 1] == "other"
    assert service.cells[10, 1] == service.cells[43, 1] == ""
    assert service.cells[104, 5] == 4 and service.cells[113, 5] == 45
    service.group = ""
    build(no_external_io, service, fast=True)
    assert not service.structure_writes
    for row in [6, 7, 8, 9, 38, 39, 40, 41, 42, 71, 73, 74, 90, 104, 105, 113, 114, 115, 117, 118, 119, 122, 123, 139, 141]:
        assert service.cells[row, 5] == "", row


@pytest.mark.parametrize("first_fast", [False, True])
def test_marketing_plan_changes_do_not_rewrite_shared_formulas(no_external_io, data_sources, monkeypatch, first_fast):
    other_budget = 62

    async def planning(*args):
        return {}, {f"{nm}|barcode:{nm}": {
            "day_08": 2, "avg_check": 100, "buyout_pct": .5,
            "internal_ads": other_budget if nm == 100 else 31,
        } for nm in (1, 2, 100)}

    monkeypatch.setattr("scripts.build_planning_sheet.load_or_build_planning_snapshot", planning)
    service = CompactSheets()
    build(no_external_io, service, fast=first_fast)
    assert service.cells[129, 5] == 1 and service.cells[130, 5] == 2
    service.group = "B"
    for budget in (62, 93):
        other_budget = budget
        build(no_external_io, service, fast=True)
        assert service.cells[129, 5] == budget / 31
        assert service.cells[130, 5] == budget / 31
        assert not any(item['range'] == "'РНП по склейке'!E6:E141"
                       for body in service.writes for item in body['data'])
    # An explicit full refresh must still reinstall the matrix.
    build(no_external_io, service, fast=False)
    assert service.cells[129, 5] == 3 and service.cells[130, 5] == 3
    assert any(item['range'] == "'РНП по склейке'!E6:E141"
               for body in service.writes for item in body['data'])


@pytest.mark.parametrize("fast", [False, True])
def test_expansion_and_period_shift_keep_formulas_inside_compact_layout(no_external_io, data_sources, fast):
    service = CompactSheets()
    build(no_external_io, service, fast=fast)
    build(no_external_io, service, fast=fast, end=date(2026, 10, 5))
    assert service.columns == 107  # E:DC, including weekly columns.
    assert service.header == days_header(date(2026, 7, 8), date(2026, 10, 5))
    assert service.date_header[0] == "08.07.2026" and service.date_header[-1] == "05.10.2026"
    assert service.cells[121, 107].startswith('=IF($A$1="";"";IF(OR(DC117')
    assert "DC141" in service.cells[140, 107]
    assert "DC$5" in service.cells[140, 4]
    assert "DC140" in service.cells[140, 2]
    assert "СУММ(E73:I73)" in service.cells[73, 10]  # Sunday weekly total.
    for row in (136, 137, 138):
        assert f"СУММ(E{row}:I{row})" in service.cells[row, 10]
    assert all(row <= 141 for row, _ in service.cells)
    for request in service.structure_writes:
        cell_range = request.get("repeatCell", {}).get("range", {})
        assert cell_range.get("endRowIndex", 0) <= 141
        assert "deleteDimension" not in request and "insertDimension" not in request
    assert all(json_payload_bytes(body) <= 1_800_000 for body in service.writes)
    # Same width, but a different weekday/week layout must replace former week cells.
    build(no_external_io, service, fast=True, start=date(2026, 7, 9), end=date(2026, 10, 6))
    assert "СУММ(E73:H73)" in service.cells[73, 9]
    for row in (136, 137, 138):
        assert f"СУММ(E{row}:H{row})" in service.cells[row, 9]
    assert service.cells[73, 10] == 0  # Monday, not the former weekly total.
    build(no_external_io, service, fast=True, start=date(2026, 7, 9), end=date(2026, 7, 10))
    assert any(req.get("updateCells", {}).get("range", {}).get("startColumnIndex") == 6
               for req in service.structure_writes)
    assert "F$5" in service.cells[140, 4]
    # A whole-week date shift has identical weekday headers and column count.
    build(no_external_io, service, fast=True, start=date(2026, 7, 16), end=date(2026, 7, 17))
    assert service.date_header == ["16.07.2026", "17.07.2026"]
    assert service.cells[73, 5] == 0


def test_unknown_template_is_rejected_before_any_writes(no_external_io, data_sources):
    service = CompactSheets()
    service.old_template = True
    with pytest.raises(ValueError, match="141-row layout"):
        build(no_external_io, service, fast=True)
    assert service.writes == [] and service.structure_writes == []
