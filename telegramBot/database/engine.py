"""
Async SQLAlchemy engine and table creation helper.
"""

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from config import settings
from database.models import Base

engine: AsyncEngine = create_async_engine(
    settings.database_url,
    echo=settings.debug,          # SQL query logging in debug mode
    pool_size=10,
    max_overflow=20,
    pool_pre_ping=True,           # drops stale connections automatically
    connect_args={"ssl": settings.database_ssl},
)


async def create_tables() -> None:
    """Create all tables that don't yet exist (idempotent)."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
