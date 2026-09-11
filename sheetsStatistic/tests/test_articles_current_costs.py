from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from services.sheets import articles_builder as module


def existing_row(barcode, cost):
    row = [""] * 16
    row[1], row[7], row[12], row[13], row[14], row[15] = barcode, 1, "SKU", barcode, cost, True
    return row


@pytest.mark.asyncio
async def test_rebuild_preserves_each_size_cost_and_leaves_new_sizes_blank(monkeypatch):
    rows = [existing_row("a", 0), existing_row("b", 200), existing_row("c", "")]
    variants = [SimpleNamespace(
        nm_id=1, barcode=barcode, vendor_code="SKU", sa="", tech_size=barcode,
        size=barcode, brand="", subject_name="",
    ) for barcode in ("a", "b", "c", "new")]
    result = Mock()
    result.scalars.return_value.all.return_value = variants
    empty = Mock()
    empty.scalars.return_value.all.return_value = []
    empty.all.return_value = []
    session = SimpleNamespace(execute=AsyncMock(side_effect=[result, empty, empty]))

    @asynccontextmanager
    async def get_session():
        yield session

    monkeypatch.setattr(module, "get_session", get_session)
    monkeypatch.setattr(module, "settings", SimpleNamespace(reduced_service_mode=True))
    monkeypatch.setattr(module.FunnelDbService, "get_rows_upto", AsyncMock(return_value=[]))
    service = Mock()
    service.spreadsheets.return_value.get.return_value.execute.return_value = {"sheets": []}
    values = service.spreadsheets.return_value.values.return_value
    values.get.return_value.execute.return_value = {"values": rows}

    async def run_sync(func):
        return func()

    builder = SimpleNamespace(
        _svc=service, _run_sync=run_sync,
        _get_unique_articles_from_funnel=AsyncMock(return_value=[{"nmId": 1, "vendorCode": "SKU"}]),
    )
    await module.create_articles_sheet(builder, "sheet", 1)
    written = values.batchUpdate.call_args.kwargs["body"]["data"][0]["values"]
    assert {row[1]: row[14] for row in written} == {"a": 0, "b": 200, "c": "", "new": ""}
    assert all(len(row) == 16 for row in written)
    assert values.get.call_args.kwargs["range"] == "'Мои товары'!A4:P"
    values.clear.assert_not_called()
    requests = service.spreadsheets.return_value.batchUpdate.call_args.kwargs["body"]["requests"]
    rules = [request["setDataValidation"] for request in requests]
    cost_rule = next(rule for rule in rules if rule["range"]["startColumnIndex"] == 14)
    assert cost_rule["rule"]["condition"]["type"] == "NUMBER_GREATER_THAN_EQ"


@pytest.mark.asyncio
async def test_failed_read_must_not_erase_manual_costs():
    service = Mock()
    service.spreadsheets.return_value.get.return_value.execute.return_value = {"sheets": []}
    values = service.spreadsheets.return_value.values.return_value
    values.get.return_value.execute.side_effect = RuntimeError("Read failed")

    async def run_sync(func):
        return func()

    builder = SimpleNamespace(_svc=service, _run_sync=run_sync)
    with pytest.raises(RuntimeError, match="Read failed"):
        await module.create_articles_sheet(builder, "sheet", 1)
    values.clear.assert_not_called()
    values.batchUpdate.assert_not_called()
