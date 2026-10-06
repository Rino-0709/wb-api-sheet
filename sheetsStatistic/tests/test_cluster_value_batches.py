import asyncio
from collections import OrderedDict
from datetime import date
from types import SimpleNamespace

import pytest
from googleapiclient.model import JsonModel

from services.sheets import cluster_formula_cache, rnp_cluster_builder
from services.sheets.cluster_label_layout import TEMPLATE_ANCHORS
from services.sheets.value_batches import MAX_VALUE_PAYLOAD_BYTES, build_value_batches


class FakeRequest:
    def __init__(self, result=None, on_execute=None):
        self.result = result or {}
        self.on_execute = on_execute

    def execute(self):
        if self.on_execute:
            self.on_execute()
        return self.result


class FakeSheets:
    def __init__(self, fail_write=None):
        self.writes = []
        self.fail_write = fail_write

    def spreadsheets(self):
        return self

    def values(self):
        return SimpleNamespace(batchGet=self.batch_get, batchUpdate=self.update_values, clear=lambda **kw: FakeRequest())

    def get(self, **kwargs):
        return FakeRequest({"sheets": [{"properties": {
            "sheetId": 42, "gridProperties": {"rowCount": 1000, "columnCount": 1000},
        }}]})

    def batchUpdate(self, **kwargs):
        return FakeRequest()

    def batch_get(self, **kwargs):
        labels = [[TEMPLATE_ANCHORS.get(row, "")] for row in range(6, 138)]
        return FakeRequest({"valueRanges": [
            {"values": labels if item.endswith("!A6:A137") else []} for item in kwargs["ranges"]
        ]})

    def update_values(self, **kwargs):
        def execute():
            if len(self.writes) + 1 == self.fail_write:
                raise OSError("Simulated write timeout")
            self.writes.append(kwargs["body"])
        return FakeRequest(on_execute=execute)


async def run_sync(func):
    return func()


@pytest.fixture
def no_external_io(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("No network or database allowed in the cluster batch regression")
    with asyncio.Runner() as runner:
        # Windows creates its internal socket pair when the loop starts.
        runner.get_loop()
        monkeypatch.setattr("socket.socket.connect", forbidden)
        monkeypatch.setattr(rnp_cluster_builder, "get_session", forbidden)
        monkeypatch.setattr(cluster_formula_cache, "_layouts", OrderedDict())
        yield runner


@pytest.mark.parametrize("fast", [False, True])
def test_real_90_day_matrix_stays_bounded_and_unchanged(monkeypatch, no_external_io, fast):
    plans = []

    def capture_plan(data, **kwargs):
        batches = build_value_batches(data, **kwargs)
        plans.append((data, batches))
        return batches

    monkeypatch.setattr(rnp_cluster_builder, "build_value_batches", capture_plan)
    service = FakeSheets()
    no_external_io.run(rnp_cluster_builder.create_rnp_cluster_sheet(
        SimpleNamespace(_svc=service, _run_sync=run_sync), "batch-regression", 42,
        date(2026, 7, 8), date(2026, 10, 5), fast_values_only=fast, skip_formatting=True,
    ))
    matrix_data, matrix_batches = plans[0]
    # Removed detail rows are no longer generated or sent to Google.
    assert sum(len(row) for item in matrix_data for row in item["values"]) == 13_596
    assert len(matrix_batches) < 24
    for original, batches in plans:
        assert [cell for item in original for row in item["values"] for cell in row] == [
            cell for body in batches for item in body["data"] for row in item["values"] for cell in row
        ]
    assert service.writes == [body for _, batches in plans for body in batches]
    assert all(len(JsonModel().serialize(body).encode("utf-8")) <= MAX_VALUE_PAYLOAD_BYTES
               for body in service.writes)
    assert cluster_formula_cache.take("batch-regression") is not None


def test_failed_chunk_does_not_mark_matrix_reusable(no_external_io):
    service = FakeSheets(fail_write=2)
    with pytest.raises(OSError, match="Simulated write timeout"):
        no_external_io.run(rnp_cluster_builder.create_rnp_cluster_sheet(
            SimpleNamespace(_svc=service, _run_sync=run_sync), "batch-failure", 42,
            date(2026, 7, 8), date(2026, 10, 5), fast_values_only=True, skip_formatting=True,
        ))
    assert len(service.writes) == 1
    assert cluster_formula_cache.take("batch-failure") is None
