"""Seed local presentation accounts from an external JSON file, never default credentials."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import sys

import asyncpg

from presentation_api.auth import AccountSeed, PresentationAuth
from presentation_api.config import validate_database_url
from presentation_api.database import create_pool, migrate
from presentation_api.models import strict_json_loads

MAX_ACCOUNT_FILE_BYTES = 1024 * 1024


async def seed_users(file, root, database_url):
    validate_database_url(database_url)
    with Path(file).open("rb") as source:
        raw = source.read(MAX_ACCOUNT_FILE_BYTES + 1)
    if len(raw) > MAX_ACCOUNT_FILE_BYTES:
        raise ValueError("Account file exceeds the size limit")
    document = AccountSeed.model_validate(strict_json_loads(raw))
    pool = await create_pool(database_url)
    try:
        await migrate(pool)
        return await PresentationAuth(pool, root).seed_users(document)
    finally:
        await pool.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    seed = commands.add_parser("seed-users")
    seed.add_argument("file", help="External JSON: {accounts: [{login, display_name, role, password}]}")
    seed.add_argument("--root", required=True, help="Existing root workspace; independent of store/account IDs")
    args = parser.parse_args(argv)
    try:
        result = asyncio.run(seed_users(args.file, args.root, os.environ.get("PRESENTATION_DATABASE_URL", "")))
    except (ValueError, OSError, RuntimeError, RecursionError, asyncpg.PostgresError, asyncpg.InterfaceError):
        # Never echo credential-file contents, DSNs or exception details.
        print(json.dumps({"error": {
            "code": "auth_seed_failed",
            "message": "Check local database configuration, existing root workspace and account file format.",
        }}), file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
