from unittest.mock import Mock

import pytest

from config import settings
from services import backfill_coordinator as coordinator
from services.storage import feedbacks_sync


@pytest.mark.parametrize("reduced", [True, False])
@pytest.mark.parametrize("enabled", [True, False])
def test_feedbacks_flag_controls_scheduling_and_completion(monkeypatch, reduced, enabled):
    monkeypatch.setattr(settings, "reduced_service_mode", reduced)
    monkeypatch.setattr(settings, "enable_feedbacks_sync", enabled)
    assert (coordinator.STREAM_FEEDBACKS in coordinator._required_streams()) is enabled
    assert (coordinator.STREAM_FEEDBACKS in {s.key for s in coordinator._stream_specs()}) is enabled


@pytest.mark.asyncio
async def test_disabled_entrypoints_do_not_touch_api_or_stored_data(monkeypatch):
    monkeypatch.setattr(settings, "enable_feedbacks_sync", False)
    api = Mock(side_effect=AssertionError("WB must not be called"))
    db = Mock(side_effect=AssertionError("Stored reviews must remain untouched"))
    monkeypatch.setattr(feedbacks_sync, "FeedbacksService", api)
    monkeypatch.setattr(feedbacks_sync, "FeedbacksDbService", db)
    monkeypatch.setattr(feedbacks_sync, "FunnelDbService", db)
    args = dict(spreadsheet_id="sheet", wb_api_key="dummy")
    await feedbacks_sync.sync_feedbacks_to_db(**args)
    assert (await feedbacks_sync.sync_feedbacks_chunk_to_db(**args))["rows"] == 0
    assert (await feedbacks_sync.sync_feedbacks_status_to_db(
        **args, offset=0, is_answered=False))["rows"] == 0
    api.assert_not_called()
    db.assert_not_called()
