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
    "build_planning_sheet_snapshot_overlay",
    PROJECT / "scripts" / "build_planning_sheet.py",
)
assert spec is not None and spec.loader is not None
mod = importlib.util.module_from_spec(spec)
sys.modules["build_planning_sheet_snapshot_overlay"] = mod
spec.loader.exec_module(mod)  # type: ignore[union-attr]


def test_manual_values_override_existing_snapshot() -> None:
    settings, variants = mod._overlay_planning_manual_values(
        {"drr_mode": "fixed"},
        {
            "412499270|vendor:Альгитинн 3л|size:": {
                "month_plan_qty": 888,
                "day_01": 29,
                "day_02": 29,
                "avg_check": 1800,
            }
        },
        {"drr_mode": "percent"},
        {
            "412499270|vendor:Альгитинн 3л|size:": {
                "month_plan_qty": 902,
                "day_01": 30,
                "avg_check": 2000,
            }
        },
    )

    assert settings["drr_mode"] == "percent"
    assert variants["412499270|vendor:Альгитинн 3л|size:"] == {
        "month_plan_qty": 902,
        "day_01": 30,
        "day_02": 29,
        "avg_check": 2000,
    }


def test_manual_only_variant_is_added_to_snapshot() -> None:
    _, variants = mod._overlay_planning_manual_values(
        {},
        {},
        {},
        {"new-variant": {"month_plan_qty": 10}},
    )

    assert variants == {"new-variant": {"month_plan_qty": 10}}
