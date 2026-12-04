import os
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio

from presentation_api.app import create_app
from presentation_api.config import Settings, validate_database_url
from presentation_api.database import create_pool, migrate
from presentation_api.store import PresentationStore


@pytest_asyncio.fixture
async def database():
    url = os.environ.get("PRESENTATION_TEST_DATABASE_URL")
    if not url:
        pytest.skip("PRESENTATION_TEST_DATABASE_URL is required for real PostgreSQL tests")
    validate_database_url(url, test_only=True)
    pool = await create_pool(url)
    await migrate(pool)
    workspace = "test_" + uuid4().hex
    try:
        yield pool, workspace
    finally:
        async with pool.acquire() as connection:
            await connection.execute(
                "DELETE FROM public.presentation_workspaces WHERE workspace_id=$1", workspace
            )
        await pool.close()


@pytest_asyncio.fixture
async def store(database):
    pool, workspace = database
    return PresentationStore(pool, workspace)


@pytest_asyncio.fixture
async def api(database):
    _, workspace = database
    app = create_app(Settings(
        database_url=os.environ["PRESENTATION_TEST_DATABASE_URL"],
        api_key="synthetic-local-test-key", workspace_id=workspace,
    ))
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://testserver",
            headers={"x-presentation-key": "synthetic-local-test-key"},
        ) as client:
            yield client
