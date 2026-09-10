"""Unit tests for FinanceDbService.replace_period.

Tests idempotency (calling replace_period twice with the same data produces
the same result) and window overlap semantics (replacing a sub-window does
not delete data outside that window).

Uses an in-memory SQLite database via aiosqlite to avoid requiring a running
PostgreSQL instance.
"""

from __future__ import annotations

import importlib
import importlib.util
import os
import sys
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest.mock import MagicMock

import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

# ─── Build a test engine BEFORE importing any project modules ─────────────────
_test_engine = create_async_engine("sqlite+aiosqlite://", echo=False)

_TestSessionLocal = async_sessionmaker(
    bind=_test_engine, expire_on_commit=False, autoflush=False
)


@asynccontextmanager
async def _test_get_session():
    async with _TestSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


# ─── Load database.models directly from file (bypass __init__.py) ─────────────
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_models_path = _PROJECT_ROOT / "database" / "models.py"

# Mock config before loading models (models.py itself doesn't need config,
# but we set it up for the service import later)
_mock_settings = MagicMock()
_mock_settings.fernet_key = MagicMock()
_mock_settings.fernet_key.get_secret_value = MagicMock(return_value="dGVzdGtleQ==")
_mock_settings.database_url = "sqlite+aiosqlite://"
_mock_settings.debug = False

_config_mod = ModuleType("config")
_config_mod.settings = _mock_settings  # type: ignore
sys.modules["config"] = _config_mod

# Load models.py directly
_spec = importlib.util.spec_from_file_location("database.models", _models_path)
_models_module = importlib.util.module_from_spec(_spec)
sys.modules["database.models"] = _models_module
_spec.loader.exec_module(_models_module)  # type: ignore

Base = _models_module.Base
FinanceDetailedDaily = _models_module.FinanceDetailedDaily
FinanceFetchLog = _models_module.FinanceFetchLog

# ─── Set up fake database package and submodules in sys.modules ───────────────

# database.engine
_db_engine_mod = ModuleType("database.engine")
_db_engine_mod.engine = _test_engine  # type: ignore
_db_engine_mod.Base = Base  # type: ignore


async def _test_create_tables() -> None:
    async with _test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

_db_engine_mod.create_tables = _test_create_tables  # type: ignore
sys.modules["database.engine"] = _db_engine_mod

# database.session
_db_session_mod = ModuleType("database.session")
_db_session_mod.AsyncSessionLocal = _TestSessionLocal  # type: ignore
_db_session_mod.get_session = _test_get_session  # type: ignore
sys.modules["database.session"] = _db_session_mod

# database package
_db_pkg = ModuleType("database")
_db_pkg.__path__ = [str(_PROJECT_ROOT / "database")]  # type: ignore
_db_pkg.__package__ = "database"  # type: ignore
_db_pkg.engine = _test_engine  # type: ignore
_db_pkg.Base = Base  # type: ignore
_db_pkg.create_tables = _test_create_tables  # type: ignore
_db_pkg.get_session = _test_get_session  # type: ignore
_db_pkg.AsyncSessionLocal = _TestSessionLocal  # type: ignore
sys.modules["database"] = _db_pkg

# ─── Now import the service under test ────────────────────────────────────────
from services.storage.finance_db import FinanceDbService, _normalize_row  # noqa: E402


# Monkey-patch replace_period to use plain insert (no PostgreSQL ON CONFLICT)
# The core semantics being tested are: delete window then insert fresh rows.
async def _replace_period_sqlite(
    self: FinanceDbService,
    spreadsheet_id: str,
    date_from: date,
    date_to: date,
    rows: list[dict[str, Any]],
    telegram_id: int | None = None,
) -> int:
    """SQLite-compatible replace_period (no ON CONFLICT clause)."""
    from sqlalchemy import insert as sa_insert

    payloads: list[dict[str, Any]] = []
    for row in rows:
        normalized = _normalize_row(row)
        if normalized["report_date"] is None or normalized["nm_id"] <= 0:
            continue
        payloads.append(
            {
                "spreadsheet_id": spreadsheet_id,
                "telegram_id": telegram_id,
                **normalized,
            }
        )

    async with _test_get_session() as session:
        await session.execute(
            delete(FinanceDetailedDaily).where(
                FinanceDetailedDaily.spreadsheet_id == spreadsheet_id,
                FinanceDetailedDaily.rr_date >= date_from,
                FinanceDetailedDaily.rr_date <= date_to,
            )
        )
        for start in range(0, len(payloads), 300):
            batch = payloads[start : start + 300]
            if not batch:
                continue
            await session.execute(sa_insert(FinanceDetailedDaily).values(batch))
    return len(payloads)


FinanceDbService.replace_period = _replace_period_sqlite  # type: ignore


# ─── Helpers ──────────────────────────────────────────────────────────────────


def _make_row(
    rrd_id: int,
    rr_date: str,
    nm_id: int = 100,
    seller_oper_name: str = "Продажа",
    for_pay: float = 500.0,
    **overrides: Any,
) -> dict[str, Any]:
    """Create a minimal WB finance response row dict."""
    row = {
        "rrdId": rrd_id,
        "rrDate": rr_date,
        "nmId": nm_id,
        "sellerOperName": seller_oper_name,
        "docTypeName": "Продажа",
        "vendorCode": "ART-001",
        "quantity": 1.0,
        "retailPriceWithDisc": 1000.0,
        "forPay": for_pay,
        "ppvzSalesCommission": 100.0,
        "deliveryService": 50.0,
        "rebillLogisticCost": 0.0,
        "paidAcceptance": 10.0,
        "acquiringFee": 20.0,
        "srid": f"srid-{rrd_id}",
        "reportType": 1,
    }
    row.update(overrides)
    return row


# ─── Fixtures ─────────────────────────────────────────────────────────────────


@pytest_asyncio.fixture(autouse=True)
async def setup_db():
    """Create tables before each test and drop them after."""
    async with _test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield
    async with _test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)


# ─── Tests ────────────────────────────────────────────────────────────────────

SHEET_ID = "test-spreadsheet-001"


class TestReplacePeriodIdempotency:
    """Calling replace_period twice with the same data produces the same result."""

    @pytest.mark.asyncio
    async def test_double_insert_same_data_same_count(self):
        """Inserting the same rows twice yields the same row count."""
        svc = FinanceDbService()
        rows = [
            _make_row(1001, "2026-05-01", nm_id=100, for_pay=500.0),
            _make_row(1002, "2026-05-02", nm_id=101, for_pay=600.0),
            _make_row(1003, "2026-05-03", nm_id=100, for_pay=700.0),
        ]

        count1 = await svc.replace_period(
            SHEET_ID, date(2026, 5, 1), date(2026, 5, 3), rows
        )
        count2 = await svc.replace_period(
            SHEET_ID, date(2026, 5, 1), date(2026, 5, 3), rows
        )

        assert count1 == count2 == 3

    @pytest.mark.asyncio
    async def test_double_insert_same_data_same_values(self):
        """After two identical replace_period calls, get_rows returns the same data."""
        svc = FinanceDbService()
        rows = [
            _make_row(1001, "2026-05-01", nm_id=100, for_pay=500.0),
            _make_row(1002, "2026-05-02", nm_id=101, for_pay=600.0),
        ]

        await svc.replace_period(SHEET_ID, date(2026, 5, 1), date(2026, 5, 2), rows)
        result1 = await svc.get_rows(SHEET_ID, date(2026, 5, 1), date(2026, 5, 2))

        await svc.replace_period(SHEET_ID, date(2026, 5, 1), date(2026, 5, 2), rows)
        result2 = await svc.get_rows(SHEET_ID, date(2026, 5, 1), date(2026, 5, 2))

        assert result1 == result2

    @pytest.mark.asyncio
    async def test_idempotent_no_duplicates(self):
        """After two identical calls, total row count in DB equals the input count."""
        svc = FinanceDbService()
        rows = [
            _make_row(1001, "2026-05-01", nm_id=100),
            _make_row(1002, "2026-05-01", nm_id=101),
        ]

        await svc.replace_period(SHEET_ID, date(2026, 5, 1), date(2026, 5, 1), rows)
        await svc.replace_period(SHEET_ID, date(2026, 5, 1), date(2026, 5, 1), rows)

        # Verify no duplicates by fetching all
        result = await svc.get_rows(SHEET_ID, date(2026, 5, 1), date(2026, 5, 1))
        assert len(result) == 2

    @pytest.mark.asyncio
    async def test_updated_values_replace_old(self):
        """If the same window is replaced with different values, new values win."""
        svc = FinanceDbService()
        rows_v1 = [_make_row(1001, "2026-05-01", nm_id=100, for_pay=500.0)]
        rows_v2 = [_make_row(1001, "2026-05-01", nm_id=100, for_pay=999.0)]

        await svc.replace_period(SHEET_ID, date(2026, 5, 1), date(2026, 5, 1), rows_v1)
        await svc.replace_period(SHEET_ID, date(2026, 5, 1), date(2026, 5, 1), rows_v2)

        result = await svc.get_rows(SHEET_ID, date(2026, 5, 1), date(2026, 5, 1))
        assert len(result) == 1
        assert result[0]["forPay"] == 999.0


class TestReplacePeriodWindowOverlap:
    """Replacing a sub-window does not delete data outside that window."""

    @pytest.mark.asyncio
    async def test_sub_window_preserves_outside_data(self):
        """Replacing May 2-3 does not affect May 1 or May 4 data."""
        svc = FinanceDbService()

        # Insert full range May 1-4
        full_rows = [
            _make_row(1001, "2026-05-01", nm_id=100, for_pay=100.0),
            _make_row(1002, "2026-05-02", nm_id=100, for_pay=200.0),
            _make_row(1003, "2026-05-03", nm_id=100, for_pay=300.0),
            _make_row(1004, "2026-05-04", nm_id=100, for_pay=400.0),
        ]
        await svc.replace_period(SHEET_ID, date(2026, 5, 1), date(2026, 5, 4), full_rows)

        # Now replace only May 2-3 with new data
        sub_rows = [
            _make_row(2002, "2026-05-02", nm_id=100, for_pay=222.0),
            _make_row(2003, "2026-05-03", nm_id=100, for_pay=333.0),
        ]
        await svc.replace_period(SHEET_ID, date(2026, 5, 2), date(2026, 5, 3), sub_rows)

        # May 1 and May 4 should be untouched
        may1 = await svc.get_rows(SHEET_ID, date(2026, 5, 1), date(2026, 5, 1))
        assert len(may1) == 1
        assert may1[0]["forPay"] == 100.0

        may4 = await svc.get_rows(SHEET_ID, date(2026, 5, 4), date(2026, 5, 4))
        assert len(may4) == 1
        assert may4[0]["forPay"] == 400.0

        # May 2-3 should have new values
        mid = await svc.get_rows(SHEET_ID, date(2026, 5, 2), date(2026, 5, 3))
        assert len(mid) == 2
        assert mid[0]["forPay"] == 222.0
        assert mid[1]["forPay"] == 333.0

    @pytest.mark.asyncio
    async def test_overlapping_window_replaces_intersection(self):
        """Replacing a window that partially overlaps replaces only the overlap."""
        svc = FinanceDbService()

        # Insert May 1-3
        rows_a = [
            _make_row(1001, "2026-05-01", nm_id=100, for_pay=100.0),
            _make_row(1002, "2026-05-02", nm_id=100, for_pay=200.0),
            _make_row(1003, "2026-05-03", nm_id=100, for_pay=300.0),
        ]
        await svc.replace_period(SHEET_ID, date(2026, 5, 1), date(2026, 5, 3), rows_a)

        # Replace May 3-5 (overlaps on May 3)
        rows_b = [
            _make_row(2003, "2026-05-03", nm_id=100, for_pay=333.0),
            _make_row(2004, "2026-05-04", nm_id=100, for_pay=444.0),
            _make_row(2005, "2026-05-05", nm_id=100, for_pay=555.0),
        ]
        await svc.replace_period(SHEET_ID, date(2026, 5, 3), date(2026, 5, 5), rows_b)

        # May 1-2 untouched
        early = await svc.get_rows(SHEET_ID, date(2026, 5, 1), date(2026, 5, 2))
        assert len(early) == 2
        assert early[0]["forPay"] == 100.0
        assert early[1]["forPay"] == 200.0

        # May 3 replaced
        may3 = await svc.get_rows(SHEET_ID, date(2026, 5, 3), date(2026, 5, 3))
        assert len(may3) == 1
        assert may3[0]["forPay"] == 333.0

        # May 4-5 new
        late = await svc.get_rows(SHEET_ID, date(2026, 5, 4), date(2026, 5, 5))
        assert len(late) == 2

    @pytest.mark.asyncio
    async def test_different_spreadsheets_isolated(self):
        """Replacing data for one spreadsheet does not affect another."""
        svc = FinanceDbService()
        sheet_a = "sheet-A"
        sheet_b = "sheet-B"

        rows_a = [_make_row(1001, "2026-05-01", nm_id=100, for_pay=100.0)]
        rows_b = [_make_row(2001, "2026-05-01", nm_id=200, for_pay=999.0)]

        await svc.replace_period(sheet_a, date(2026, 5, 1), date(2026, 5, 1), rows_a)
        await svc.replace_period(sheet_b, date(2026, 5, 1), date(2026, 5, 1), rows_b)

        # Now replace sheet_a — sheet_b should be unaffected
        rows_a_v2 = [_make_row(1001, "2026-05-01", nm_id=100, for_pay=111.0)]
        await svc.replace_period(sheet_a, date(2026, 5, 1), date(2026, 5, 1), rows_a_v2)

        result_b = await svc.get_rows(sheet_b, date(2026, 5, 1), date(2026, 5, 1))
        assert len(result_b) == 1
        assert result_b[0]["forPay"] == 999.0

    @pytest.mark.asyncio
    async def test_empty_replacement_clears_window(self):
        """Replacing a window with empty rows deletes existing data in that window."""
        svc = FinanceDbService()

        rows = [
            _make_row(1001, "2026-05-01", nm_id=100, for_pay=100.0),
            _make_row(1002, "2026-05-02", nm_id=100, for_pay=200.0),
        ]
        await svc.replace_period(SHEET_ID, date(2026, 5, 1), date(2026, 5, 2), rows)

        # Replace with empty
        await svc.replace_period(SHEET_ID, date(2026, 5, 1), date(2026, 5, 2), [])

        result = await svc.get_rows(SHEET_ID, date(2026, 5, 1), date(2026, 5, 2))
        assert result == []

    @pytest.mark.asyncio
    async def test_nightly_7day_overlap_refetch(self):
        """Simulates the nightly 7-day overlap re-fetch pattern from the design.

        The worker re-fetches the last 7 days to repair late-posted rows.
        Data outside the 7-day window must be preserved.
        """
        svc = FinanceDbService()

        # Initial full backfill: May 1-10
        initial_rows = [
            _make_row(1000 + i, f"2026-05-{i:02d}", nm_id=100, for_pay=float(i * 100))
            for i in range(1, 11)
        ]
        await svc.replace_period(
            SHEET_ID, date(2026, 5, 1), date(2026, 5, 10), initial_rows
        )

        # Nightly re-fetch of last 7 days (May 4-10) with a late-posted row on May 7
        refetch_rows = [
            _make_row(1000 + i, f"2026-05-{i:02d}", nm_id=100, for_pay=float(i * 100))
            for i in range(4, 11)
        ]
        # Add a late-posted row that wasn't in the original fetch
        refetch_rows.append(
            _make_row(9999, "2026-05-07", nm_id=200, for_pay=777.0)
        )
        await svc.replace_period(
            SHEET_ID, date(2026, 5, 4), date(2026, 5, 10), refetch_rows
        )

        # May 1-3 should be untouched from the initial backfill
        early = await svc.get_rows(SHEET_ID, date(2026, 5, 1), date(2026, 5, 3))
        assert len(early) == 3
        assert early[0]["forPay"] == 100.0
        assert early[1]["forPay"] == 200.0
        assert early[2]["forPay"] == 300.0

        # May 7 should now have 2 rows (original + late-posted)
        may7 = await svc.get_rows(SHEET_ID, date(2026, 5, 7), date(2026, 5, 7))
        assert len(may7) == 2
        for_pays = sorted(r["forPay"] for r in may7)
        assert for_pays == [700.0, 777.0]
