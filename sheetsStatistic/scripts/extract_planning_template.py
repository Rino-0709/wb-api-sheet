from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from extract_drr_dynamics_template import extract_template


DEFAULT_OUTPUT = str(Path(__file__).resolve().parents[1] / "templates" / "planning_template.json.gz")
SOURCE_SHEET_INDEX = 13


def _default_source_xlsx() -> str:
    downloads = Path.home() / "Downloads"
    matches = sorted(downloads.glob("ПРОТОТИП Авто-таблица (1).xlsx"))
    if matches:
        return str(matches[-1])
    return str(downloads / "ПРОТОТИП Авто-таблица (1).xlsx")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Extract 'Планирование' into an internal template file")
    parser.add_argument("--source-xlsx", default=_default_source_xlsx())
    parser.add_argument("--output", default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    import extract_drr_dynamics_template as generic

    previous_index = generic.SOURCE_SHEET_INDEX
    try:
        generic.SOURCE_SHEET_INDEX = SOURCE_SHEET_INDEX
        extract_template(args.source_xlsx, args.output)
    finally:
        generic.SOURCE_SHEET_INDEX = previous_index
