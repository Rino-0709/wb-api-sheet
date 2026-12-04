import hashlib
from pathlib import Path
from urllib.parse import unquote, urlsplit

import asyncpg

from presentation_api.config import validate_database_url

MIGRATIONS = Path(__file__).with_name("migrations")
MIGRATION_LOCK = 734613812461


async def create_pool(database_url: str):
    validate_database_url(database_url)
    parsed = urlsplit(database_url)
    # Explicit connection arguments avoid PGHOST/PGDATABASE and DSN option overrides.
    return await asyncpg.create_pool(
        host="127.0.0.1" if parsed.hostname == "localhost" else parsed.hostname,
        port=parsed.port or 5432,
        database=unquote(parsed.path[1:]),
        user=unquote(parsed.username) if parsed.username else None,
        password=unquote(parsed.password) if parsed.password else None,
        min_size=1, max_size=8, timeout=10, command_timeout=20,
        server_settings={
            "search_path": "public", "application_name": "presentation_api",
            "statement_timeout": "15000", "lock_timeout": "10000",
        },
    )


async def migrate(pool):
    files = sorted(MIGRATIONS.glob("[0-9]*.sql"))
    migrations = {
        int(path.name.split("_", 1)[0]): path.read_bytes().replace(b"\r\n", b"\n")
        for path in files
    }
    async with pool.acquire() as connection:
        async with connection.transaction():
            await connection.execute("SELECT pg_advisory_xact_lock($1)", MIGRATION_LOCK)
            await connection.execute("""
                CREATE TABLE IF NOT EXISTS public.presentation_schema_versions (
                    version integer PRIMARY KEY,
                    checksum text NOT NULL,
                    applied_at timestamptz NOT NULL DEFAULT clock_timestamp()
                )
            """)
            applied = {row["version"]: row["checksum"] for row in await connection.fetch(
                "SELECT version, checksum FROM public.presentation_schema_versions"
            )}
            if set(applied) - set(migrations):
                raise RuntimeError("Database has an unsupported presentation migration version")
            for version, sql in migrations.items():
                checksum = hashlib.sha256(sql).hexdigest()
                if version in applied:
                    if applied[version] != checksum:
                        raise RuntimeError("Presentation migration checksum mismatch")
                    continue
                await connection.execute(sql.decode("utf-8"))
                await connection.execute(
                    "INSERT INTO public.presentation_schema_versions(version, checksum) VALUES ($1, $2)",
                    version, checksum,
                )
