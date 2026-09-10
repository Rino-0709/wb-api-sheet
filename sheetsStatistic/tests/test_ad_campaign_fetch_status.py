from __future__ import annotations

import os
import sys
from datetime import date
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

os.environ.setdefault("FERNET_KEY", "r5KjSphiT1ALFIXMemWmuTYdVDKgp3_-dw7UQaCP9Tc=")
os.environ.setdefault("BOT_TOKEN", "test")
os.environ["DEBUG"] = "false"

from services.storage.ad_campaigns_db import _successful_fetch_day_payloads  # noqa: E402
from services.wildberries.ad_campaigns import AdCampaignsService  # noqa: E402


class _NoWaitLimiter:
    async def acquire(self) -> None:
        return None


class _FakeClient:
    def __init__(self, response=None, error: Exception | None = None) -> None:
        self.response = response
        self.error = error

    async def get(self, _path: str):
        if self.error is not None:
            raise self.error
        return self.response


def test_successful_empty_period_marks_every_requested_day() -> None:
    payloads = _successful_fetch_day_payloads(
        "sheet-1",
        date(2026, 6, 1),
        date(2026, 6, 3),
        42,
    )

    assert [item["report_date"] for item in payloads] == [
        date(2026, 6, 1),
        date(2026, 6, 2),
        date(2026, 6, 3),
    ]
    assert all(item["spreadsheet_id"] == "sheet-1" for item in payloads)
    assert all(item["telegram_id"] == 42 for item in payloads)


@pytest.mark.asyncio
async def test_count_response_without_campaigns_is_successful_empty_data() -> None:
    service = AdCampaignsService("test")

    result = await service._fetch_all_ids(
        _FakeClient({"adverts": [], "all": 0}),
        _NoWaitLimiter(),
    )

    assert result == []


@pytest.mark.asyncio
async def test_failed_count_request_is_not_treated_as_empty_data() -> None:
    service = AdCampaignsService("test")

    with pytest.raises(RuntimeError, match="/count request failed"):
        await service._fetch_all_ids(
            _FakeClient(error=OSError("network unavailable")),
            _NoWaitLimiter(),
        )
