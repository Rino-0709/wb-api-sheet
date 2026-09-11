"""Initialize only an empty worker database from current models and stamp HEAD.

Run from sheetsStatistic using its venv, before starting the worker.
Historical migrations are upgrades for legacy installations, not a fresh schema.
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))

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
                raise RuntimeError("Database is not empty; refusing initialization")
            await connection.run_sync(Base.metadata.create_all)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(initialize())
    command.stamp(Config("alembic.ini"), "head")
    print("Current model schema created; migration baseline stamped at HEAD")
