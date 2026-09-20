"""Run from the worker directory as root; dry-run unless --apply is supplied.

Change only the public URL and existing workbook URL cells. Never rotate keys.
The old IP virtual host must stay available while Apps Script caches expire.
"""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sys

from dotenv import dotenv_values, set_key
from sqlalchemy import select

sys.path.insert(0, str(Path.cwd()))
from database.models import UserSheet
from database.session import get_session
from database.engine import engine
from services.sheets.auth import get_sheets_service

OLD = "https://77.91.115.226/sheets-api"
NEW = "https://api.primeseller.ru/sheets-api"


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--backup", type=Path)
    args = parser.parse_args()
    if args.apply and not args.backup:
        parser.error("--apply requires a new --backup path")
    env = Path(".env")
    config = dotenv_values(env)
    if config.get("SHEETS_API_BASE_URL") not in (OLD, NEW):
        raise RuntimeError("Unexpected worker public URL; no changes made")
    async with get_session() as session:
        ids = (await session.scalars(select(UserSheet.spreadsheet_id).where(
            UserSheet.spreadsheet_id.is_not(None)
        ).order_by(UserSheet.id))).all()
    service = get_sheets_service()
    changes = []
    for sid in ids:
        rows = service.spreadsheets().values().get(
            spreadsheetId=sid, range="'__service_config'!A:B"
        ).execute().get("values", [])
        matches = [(i, row[1]) for i, row in enumerate(rows, 1)
                   if len(row) >= 2 and row[0] == "SHEETS_API_BASE_URL"]
        if len(matches) != 1 or matches[0][1] not in (OLD, NEW):
            raise RuntimeError("Unexpected workbook URL configuration; no changes made")
        row, value = matches[0]
        changes.append({"spreadsheet_id": sid, "range": f"'__service_config'!B{row}", "before": value})
    print(f"Validated {len(changes)} workbook URL cells; apply={args.apply}")
    if not args.apply:
        return
    # Exclusive, private backup; contains URL cells only, never workbook API keys.
    fd = os.open(args.backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as output:
        json.dump({"worker_before": config["SHEETS_API_BASE_URL"], "target": NEW, "cells": changes}, output)
    for item in changes:
        if item["before"] == NEW:
            continue
        # Refuse to overwrite an operator's intervening change.
        current = service.spreadsheets().values().get(
            spreadsheetId=item["spreadsheet_id"], range=item["range"]
        ).execute().get("values", [])
        if current != [[item["before"]]]:
            raise RuntimeError("Workbook URL changed since preflight; stopped")
        service.spreadsheets().values().update(
            spreadsheetId=item["spreadsheet_id"], range=item["range"],
            valueInputOption="RAW", body={"values": [[NEW]]},
        ).execute()
        actual = service.spreadsheets().values().get(
            spreadsheetId=item["spreadsheet_id"], range=item["range"]
        ).execute().get("values", [])
        if actual != [[NEW]]:
            raise RuntimeError("Workbook URL verification failed")
    metadata = env.stat()
    try:
        set_key(str(env), "SHEETS_API_BASE_URL", NEW)
    finally:
        os.chown(env, metadata.st_uid, metadata.st_gid)
        os.chmod(env, metadata.st_mode & 0o777)
    updated = dotenv_values(env)
    expected = dict(config, SHEETS_API_BASE_URL=NEW)
    if updated != expected:
        raise RuntimeError("Unexpected environment change; inspect backup before restarting")
    print("Workbook URLs verified; only SHEETS_API_BASE_URL changed. Restart worker.")


async def run():
    try:
        await main()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(run())
