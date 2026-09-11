"""Initialize the current schema only in an empty database, without deleting data."""
import asyncio
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect

from database.engine import engine
from database.models import Base


async def initialize():
    try:
        async with engine.begin() as connection:
            tables = await connection.run_sync(lambda conn: inspect(conn).get_table_names())
            if tables:
                raise RuntimeError("Database is not empty. No changes made; use reviewed migrations.")
            await connection.run_sync(Base.metadata.create_all)
    finally:
        await engine.dispose()


def main():
    asyncio.run(initialize())
    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "alembic"))
    command.stamp(config, "20260911_01")


if __name__ == "__main__":
    main()
