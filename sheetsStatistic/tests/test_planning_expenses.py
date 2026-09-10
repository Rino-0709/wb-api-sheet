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


def test_planning_expense_value_prefers_manual_value() -> None:
    value = mod._planning_expense_value(
        "Затраты на персонал (ФОТ)",
        {"Затраты на персонал (ФОТ)": 12345},
    )
    assert value == 12345


def test_planning_expense_value_returns_blank_without_manual_value() -> None:
    value = mod._planning_expense_value(
        "Затраты на персонал (ФОТ)",
        {},
    )
    assert value == ""
