"""
Legacy alias for fill_wb_data.py.

Kept only so old commands continue to work, but the implementation is now
DB-first and does not write raw WB sheets directly.
"""

from __future__ import annotations

import asyncio
import sys

sys.path.insert(0, ".")

from config import settings
from scripts.fill_wb_data import _DEFAULT_SPREADSHEET_ID, main


if __name__ == "__main__":
    sid = sys.argv[1] if len(sys.argv) > 1 else _DEFAULT_SPREADSHEET_ID
    api_key = sys.argv[2] if len(sys.argv) > 2 else settings.wb_test_api_key
    if not api_key:
        print("ERROR: set WB_TEST_API_KEY in .env or pass as second argument")
        sys.exit(1)
    asyncio.run(main(sid, api_key))
