"""
One-time script: creates the master Google Sheets template.

Run once before first deployment:
    python -m scripts.create_master_template

After running, copy the printed spreadsheet_id into your .env:
    MASTER_TEMPLATE_SPREADSHEET_ID=<id>

The template is a shared Google Sheet owned by the service account.
Each new user gets a copy made via drive.files.copy.
"""

from __future__ import annotations

import asyncio
import sys

# Ensure project root is in path
sys.path.insert(0, ".")

from loguru import logger
from services.sheets.template_builder import TemplateBuilder


async def main() -> None:
    logger.info("Creating master WB Statistic Google Sheets template…")
    logger.info("This may take 2–5 minutes due to API rate limits.")

    builder = TemplateBuilder()
    spreadsheet_id = await builder.create("WB Statistic — Master Template v1")

    print("\n" + "=" * 60)
    print("✅ Master template created successfully!")
    print(f"   Spreadsheet ID: {spreadsheet_id}")
    print(f"   URL: https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit")
    print("\nAdd this to your .env file:")
    print(f"   MASTER_TEMPLATE_SPREADSHEET_ID={spreadsheet_id}")
    print("=" * 60 + "\n")


if __name__ == "__main__":
    asyncio.run(main())
