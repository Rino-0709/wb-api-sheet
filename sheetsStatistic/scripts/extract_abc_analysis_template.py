from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts.extract_drr_dynamics_template import extract_template


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SOURCE_XLSX = PROJECT_ROOT / "local_artifacts" / "template_sources" / "abc_proto.xlsx"
DEFAULT_OUTPUT = PROJECT_ROOT / "sheetsStatistic" / "templates" / "abc_analysis_template.json.gz"
SOURCE_SHEET_INDEX = 9


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Extract 'ABC Анализ' into an internal template file")
    parser.add_argument("--source-xlsx", default=DEFAULT_SOURCE_XLSX)
    parser.add_argument("--output", default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    from scripts import extract_drr_dynamics_template as extractor

    extractor.SOURCE_SHEET_INDEX = SOURCE_SHEET_INDEX
    extract_template(args.source_xlsx, args.output)
