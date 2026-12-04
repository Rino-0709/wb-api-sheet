from contextlib import asynccontextmanager

import asyncpg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError
from starlette.exceptions import HTTPException
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.gzip import GZipMiddleware
from starlette.responses import JSONResponse

from presentation_api.config import Settings
from presentation_api.database import create_pool, migrate
from presentation_api.errors import PresentationError, invalid_document
from presentation_api.models import CommitRequest, strict_json_loads
from presentation_api.registry import StoreRegistry, store_not_found
from presentation_api.security import ALLOWED_ORIGINS, LocalRequestGuard
from presentation_api.store import PresentationStore


def create_app(settings: Settings | None = None):
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app):
        pool = await create_pool(settings.database_url)
        try:
            await migrate(pool)
            app.state.store = PresentationStore(pool, settings.workspace_id)
            app.state.registry = StoreRegistry(pool, settings.workspace_id)
            yield
        finally:
            await pool.close()

    app = FastAPI(
        title="Local presentation API", lifespan=lifespan,
        docs_url=None, redoc_url=None, openapi_url=None,
    )
    app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=5)
    app.add_middleware(
        CORSMiddleware, allow_origins=ALLOWED_ORIGINS,
        allow_methods=["GET", "POST"],
        allow_headers=["content-type", "x-presentation-key"], allow_credentials=False,
    )
    app.add_middleware(LocalRequestGuard, settings=settings)

    @app.exception_handler(PresentationError)
    async def presentation_error(_, error):
        return JSONResponse(error.body(), status_code=error.status)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_, __):
        error = invalid_document()
        return JSONResponse(error.body(), status_code=error.status)

    @app.exception_handler(HTTPException)
    async def http_error(_, error):
        return JSONResponse({"error": {"code": "http_error", "message": "Request could not be processed."}}, status_code=error.status_code)

    async def database_error(_, __):
        return JSONResponse({"error": {
            "code": "database_unavailable", "message": "Presentation database is unavailable; no changes were acknowledged.",
        }}, status_code=503)

    for exception in (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError):
        app.add_exception_handler(exception, database_error)

    @app.exception_handler(Exception)
    async def unexpected_error(_, __):
        return JSONResponse({"error": {
            "code": "internal_error", "message": "The presentation request could not be completed.",
        }}, status_code=500)

    @app.get("/health")
    @app.get("/api/presentation/v1/health")
    async def health():
        # Liveness only, deliberately independent of DB contents and credentials.
        return {"status": "ok"}

    @app.get("/api/presentation/v1/stores")
    async def stores(request: Request):
        return await request.app.state.registry.list_stores()

    async def selected_store(request: Request):
        selectors = request.query_params.getlist("store")
        if len(selectors) > 1:
            raise store_not_found()
        workspace = await request.app.state.registry.resolve(selectors[0] if selectors else None)
        root_store = request.app.state.store
        if workspace == root_store.workspace_id:
            return root_store
        return PresentationStore(root_store.pool, workspace)

    @app.get("/api/presentation/v1/bootstrap")
    async def bootstrap(request: Request):
        store = await selected_store(request)
        # These documents are JSON from PostgreSQL, not arbitrary Python objects.
        return JSONResponse(await store.bootstrap())

    @app.post("/api/presentation/v1/commit")
    async def commit(request: Request):
        if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
            raise PresentationError(415, "unsupported_media_type", "Expected application/json.")
        try:
            payload = CommitRequest.model_validate(strict_json_loads(await request.body()))
        except (ValueError, ValidationError, UnicodeError, RecursionError):
            raise invalid_document() from None
        store = await selected_store(request)
        return await store.commit(payload)

    return app
