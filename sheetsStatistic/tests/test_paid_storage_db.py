from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from unittest.mock import patch


def _load_module():
    engine_mod = ModuleType("database.engine")

    async def _create_tables():
        return None

    engine_mod.create_tables = _create_tables  # type: ignore[attr-defined]

    models_mod = ModuleType("database.models")

    class _PaidStorageDaily:
        pass

    models_mod.PaidStorageDaily = _PaidStorageDaily  # type: ignore[attr-defined]

    session_mod = ModuleType("database.session")

    def _get_session():
        raise RuntimeError("database session is not used in this helper test")

    session_mod.get_session = _get_session  # type: ignore[attr-defined]

    module_path = (
        Path(__file__).resolve().parent.parent
        / "services"
        / "storage"
        / "paid_storage_db.py"
    )
    spec = importlib.util.spec_from_file_location("paid_storage_db_under_test", module_path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    with patch.dict(sys.modules, {
        "database.engine": engine_mod,
        "database.models": models_mod,
        "database.session": session_mod,
    }):
        spec.loader.exec_module(module)  # type: ignore[assignment]
    return module


def test_dedupe_payloads_keeps_latest_duplicate():
    module = _load_module()
    payload = {
        "spreadsheet_id": "sheet-1",
        "report_date": module.date(2026, 5, 12),
        "nm_id": 123,
        "office_id": 1,
        "gi_id": 2,
        "chrt_id": 3,
        "barcode": "abc",
        "original_date": module.date(2026, 5, 10),
        "warehouse_price": 10.0,
    }
    duplicate = dict(payload)
    duplicate["warehouse_price"] = 25.0

    result = module._dedupe_payloads([payload, duplicate])

    assert len(result) == 1
    assert result[0]["warehouse_price"] == 25.0


def test_dedupe_payloads_distinguishes_null_original_date():
    module = _load_module()
    with_original = {
        "spreadsheet_id": "sheet-1",
        "report_date": module.date(2026, 5, 12),
        "nm_id": 123,
        "office_id": 1,
        "gi_id": 2,
        "chrt_id": 3,
        "barcode": "abc",
        "original_date": module.date(2026, 5, 10),
        "warehouse_price": 10.0,
    }
    without_original = dict(with_original)
    without_original["original_date"] = None

    result = module._dedupe_payloads([with_original, without_original])

    assert len(result) == 2
