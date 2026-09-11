from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

os.environ.setdefault("FERNET_KEY", "r5KjSphiT1ALFIXMemWmuTYdVDKgp3_-dw7UQaCP9Tc=")
os.environ.setdefault("BOT_TOKEN", "test")
os.environ["DEBUG"] = "false"

spec = importlib.util.spec_from_file_location(
    "build_planning_sheet",
    PROJECT / "scripts" / "build_planning_sheet.py",
)
assert spec is not None and spec.loader is not None
mod = importlib.util.module_from_spec(spec)
sys.modules["build_planning_sheet"] = mod
spec.loader.exec_module(mod)  # type: ignore[union-attr]


def test_legacy_expenses_are_ignored() -> None:
    from types import SimpleNamespace
    row = SimpleNamespace(entity_type="planning_expense", entity_key="old expense",
                          field_key="operation_expense", value_json="12345")
    settings, variants, expenses = mod._split_planning_manual_rows([row])
    assert (settings, variants, expenses) == ({}, {}, {})


def test_planning_ends_at_ba() -> None:
    assert mod.MAX_COLS == mod.ROI_COL == 53
    assert mod._col_letter(mod.MAX_COLS) == "BA"
