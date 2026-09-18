from datetime import date
from unittest.mock import AsyncMock, MagicMock

import pytest

from api.endpoints import sheets


@pytest.mark.asyncio
@pytest.mark.parametrize('start,end', [
    (date(2026, 8, 12), date(2026, 9, 17)),
    (date(2026, 9, 1), date(2026, 9, 17)),
    (date(2026, 9, 17), date(2026, 9, 17)),
])
async def test_global_date_refresh_shares_resolved_period(monkeypatch, start, end):
    builder = MagicMock()
    builder._read_date_config = AsyncMock(return_value=(start, end))
    monkeypatch.setattr(sheets, 'MasterSheetBuilder', lambda: builder)
    monkeypatch.setattr(sheets, '_load_sheet_ids', AsyncMock(return_value={}))
    monkeypatch.setattr(sheets, '_load_filtered_warehouse_names', AsyncMock(return_value=[]))
    store = AsyncMock()
    sku = AsyncMock()
    cluster = MagicMock()
    monkeypatch.setattr(sheets, 'refresh_rnp_store_sheet_for_spreadsheet', store)
    monkeypatch.setattr(sheets, 'refresh_rnp_sku_sheet_for_spreadsheet', sku)
    monkeypatch.setattr(sheets, 'start_rnp_cluster_refresh_task', cluster)

    await sheets.refresh_date_dependent_sheets_for_spreadsheet('test-sheet')

    builder._read_date_config.assert_awaited_once_with('test-sheet')
    for call in (store.await_args, sku.await_args, cluster.call_args):
        assert call.args == ('test-sheet',)
        assert call.kwargs['date_from'] == start
        assert call.kwargs['date_to'] == end
    store.assert_awaited_once()
    sku.assert_awaited_once()
    cluster.assert_called_once()
