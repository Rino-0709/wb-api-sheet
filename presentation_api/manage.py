"""Local CLI for migrations, store registration, seeds and read-model refreshes."""

import argparse
import asyncio
from dataclasses import replace
import json
from pathlib import Path
import sys

import asyncpg

from presentation_api.config import Settings
from presentation_api.database import create_pool, migrate
from presentation_api.errors import PresentationError
from presentation_api.models import SeedDocument, strict_json_loads
from presentation_api.registry import StoreRegistry
from presentation_api.store import PresentationStore

MAX_SEED_FILE_BYTES = 32 * 1024 * 1024


async def run(
    command, settings, file=None, *, expected_revision=None, backup_file=None,
    root=None, store_id=None, workspace=None, name=None,
):
    document = None
    if command in {"seed", "refresh-read-models", "refresh-workspace"}:
        with Path(file).open("rb") as source:
            raw = source.read(MAX_SEED_FILE_BYTES + 1)
        if len(raw) > MAX_SEED_FILE_BYTES:
            raise ValueError("Seed exceeds the CLI file size limit")
        document = SeedDocument.model_validate(strict_json_loads(raw))
    pool = await create_pool(settings.database_url)
    try:
        await migrate(pool)
        if command == "migrate":
            return {"status": "migrated"}
        if command == "register-store":
            return await StoreRegistry(pool, root).register(store_id, workspace, name)
        if command in {"refresh-read-models", "refresh-workspace"}:
            return await PresentationStore(pool, settings.workspace_id).refresh_read_models(
                document, expected_revision, backup_file,
                apply_modules=command == "refresh-workspace",
            )
        return await PresentationStore(pool, settings.workspace_id).seed(document)
    finally:
        await pool.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate")
    register = commands.add_parser("register-store", help="Bind a public store ID within an existing root workspace")
    register.add_argument("--root", required=True, help="Existing root workspace")
    register.add_argument("--store", dest="store_id", required=True, help="Public store identifier")
    register.add_argument("--workspace", required=True, help="Existing target workspace")
    register.add_argument("--name", required=True, help="Display name (1 to 200 characters)")
    seed = commands.add_parser("seed")
    seed.add_argument("file", help="External JSON with modules and optional read_models")
    seed.add_argument("--workspace", help="Default: PRESENTATION_WORKSPACE_ID or default")
    refresh = commands.add_parser("refresh-read-models", help="Replace only read models in an existing workspace")
    refresh.add_argument("file", help="Seed-format JSON; modules are validated but never applied")
    refresh.add_argument("--workspace", required=True, help="Existing workspace to refresh")
    refresh.add_argument("--expected-revision", required=True, type=int)
    refresh.add_argument("--backup-file", required=True, help="New bootstrap JSON path outside the repository")
    enrich = commands.add_parser("refresh-workspace", help="Explicitly apply an enriched full workspace atomically with a backup")
    enrich.add_argument("file", help="Validated full seed derived from the latest bootstrap, preserving saved inputs")
    enrich.add_argument("--workspace", required=True)
    enrich.add_argument("--expected-revision", required=True, type=int)
    enrich.add_argument("--backup-file", required=True, help="New bootstrap JSON path outside the repository")
    args = parser.parse_args(argv)
    try:
        settings = Settings.from_env()
        if args.command != "register-store" and getattr(args, "workspace", None):
            settings = replace(settings, workspace_id=args.workspace)
        result = asyncio.run(run(
            args.command, settings, getattr(args, "file", None),
            expected_revision=getattr(args, "expected_revision", None),
            backup_file=getattr(args, "backup_file", None),
            root=getattr(args, "root", None), store_id=getattr(args, "store_id", None),
            workspace=getattr(args, "workspace", None), name=getattr(args, "name", None),
        ))
    except (ValueError, OSError, RuntimeError, asyncpg.PostgresError, asyncpg.InterfaceError, PresentationError):
        # Never print DSNs, payloads, credentials, or driver exception details.
        print(json.dumps({"error": {"code": "management_failed", "message": "Check local configuration, database availability, migrations and seed format."}}), file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
