"""Provision through the same checked cabinet API as the bot."""
from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from api.endpoints.sheets import CreateSheetRequest, create_sheet
from utils.encryption import encrypt_key


async def main():
    parser = argparse.ArgumentParser(description="Create a named WB cabinet or replace its key.")
    parser.add_argument("--telegram-id", type=int, required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument("--cabinet-id", type=int)
    args = parser.parse_args()
    key = getpass.getpass("WB API key (hidden): ")
    result = await create_sheet(CreateSheetRequest(
        user_id=args.telegram_id, cabinet_name=args.title,
        cabinet_id=args.cabinet_id, wb_api_key_encrypted=encrypt_key(key),
    ))
    print(f"Cabinet ID: {result.cabinet_id}; link available at: {result.link_available_at}")
    print("Persistent worker must be running to continue background collection.")


if __name__ == "__main__":
    asyncio.run(main())
