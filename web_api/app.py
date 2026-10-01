from __future__ import annotations

import logging
import secrets
from contextlib import asynccontextmanager
from decimal import Decimal
from typing import Annotated

import asyncpg
from fastapi import Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.exceptions import HTTPException

from web_api.config import Settings
from web_api.errors import ApiError, error_response, unavailable
from web_api.metrics import DEFAULT_METRICS, DEFINITIONS, missing
from web_api.reports import ReportService
from web_api.repository import Repository, option_id, product_id, public_id
from web_api.schemas import (
    Cabinet, Envelope, ErrorEnvelope, FacetInput, Filters, Meta, MetricDefinition, Option, Page,
    Product, Report, ReportInput, ReportRow, ReportSummary, SeriesPoint,
)
from web_api.security import CursorCodec, Grant, RateLimiter, authenticate, check_organization

BASE = "/api/web/v1"
O = BASE + "/organizations/{organization_id}"
C = O + "/cabinets/{cabinet_id}"
logger = logging.getLogger("primeseller_web")
bearer = HTTPBearer(auto_error=False, description="Cabinet-scoped read-only pilot token; never a WB key. Explicit expires_at=null means no expiration, but access can be revoked.")


def create_app(settings: Settings | None = None, repository=None) -> FastAPI:
    settings = settings or Settings.from_env()
    repo = repository or Repository(settings.database_url)
    reports = ReportService(repo, settings)
    cursors = CursorCodec(settings.cursor_secret)
    limiter = RateLimiter()

    @asynccontextmanager
    async def lifespan(app):
        await repo.start()
        try:
            yield
        finally:
            await repo.close()

    app = FastAPI(
        title="Prime Seller Web: read-only pilot", version="0.1.0",
        description="Real DB observations only. No WB/Google calls and no business-data mutations. See GET /meta for unsupported features.",
        lifespan=lifespan, docs_url=BASE + "/docs", redoc_url=None, openapi_url=BASE + "/openapi.json",
        responses={status: {"model": ErrorEnvelope, "description": description} for status, description in {
            400: "Malformed JSON or invalid cursor", 401: "Pilot access missing or expired",
            404: "Resource not found in current scope", 410: "Report snapshot expired",
            413: "Request body too large", 415: "JSON content type required",
            422: "Invalid fields, filters, metrics or report size", 429: "Rate limit; observe Retry-After",
            500: "Unexpected error; retain request_id", 503: "Unavailable feature or service; inspect error.code",
        }.items()},
    )
    app.state.repository = repo
    app.state.reports = reports

    @app.middleware("http")
    async def safety(request: Request, call_next):
        request.state.request_id = "req_" + secrets.token_hex(12)
        try:
            limiter.check("ip:" + (request.client.host if request.client else "unknown"), 180)
            # Read incrementally, rejecting oversized chunked requests as well as Content-Length.
            if request.method in {"POST", "PUT", "PATCH"}:
                chunks, size = [], 0
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > settings.max_body_bytes:
                        raise ApiError(413, "PAYLOAD_TOO_LARGE", "Request body exceeds 128 KiB.")
                    chunks.append(chunk)
                request._body = b"".join(chunks)
                if size and request.headers.get("content-type", "").split(";")[0].lower() != "application/json":
                    raise ApiError(415, "UNSUPPORTED_MEDIA_TYPE", "Use application/json.")
            response = await call_next(request)
        except ApiError as error:
            response = error_response(request, error)
        except (asyncpg.PostgresError, TimeoutError):
            logger.warning("database_request_failed request_id=%s", request.state.request_id)
            response = error_response(request, ApiError(503, "SERVICE_UNAVAILABLE", "Database query temporarily unavailable.", retry_after=5))
        except Exception:
            # Never log SQL parameters, authorization headers or third-party secret-bearing errors.
            logger.error("request_failed request_id=%s", request.state.request_id)
            response = error_response(request, ApiError(500, "INTERNAL_ERROR", "Unexpected server error. Contact support with request_id."))
        response.headers["X-Request-ID"] = request.state.request_id
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    # Pilot Bearer auth is explicit and never sent by ambient browser cookies.
    app.add_middleware(CORSMiddleware, allow_origins=list(settings.cors_origins), allow_credentials=False,
                       allow_methods=["GET", "POST", "OPTIONS"],
                       allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-CSRF-Token"],
                       expose_headers=["X-Request-ID", "Retry-After", "Location"], max_age=600)

    @app.exception_handler(ApiError)
    async def api_error(request, error):
        return error_response(request, error)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, error):
        fields = [{"pointer": "/" + "/".join(str(p) for p in row["loc"] if p != "body"),
                   "code": row["type"], "message": row["msg"]} for row in error.errors()]
        # Do not include Pydantic's raw input; it can contain credentials or private data.
        code = "MALFORMED_JSON" if any(row["type"] == "json_invalid" for row in error.errors()) else "VALIDATION_ERROR"
        return error_response(request, ApiError(400 if code == "MALFORMED_JSON" else 422, code, "Check request fields.", fields))

    @app.exception_handler(HTTPException)
    async def http_error(request, error):
        return error_response(request, ApiError(error.status_code, "NOT_FOUND" if error.status_code == 404 else "INVALID_STATE", "Route not available."))

    def response(request, data):
        return {"data": data, "meta": Meta(request_id=request.state.request_id).model_dump()}

    def query_fields(request, allowed):
        if set(request.query_params) - set(allowed):
            raise ApiError(422, "UNSUPPORTED_FILTER", "Unknown query parameter; check OpenAPI.")

    async def current_grant(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> Grant:
        grant = authenticate(credentials.credentials if credentials and credentials.scheme.lower() == "bearer" else None, settings.grants_file)
        limiter.check("token:" + grant.token_sha256, 120)
        return grant

    async def organization_scope(organization_id: str, grant: Grant = Depends(current_grant)):
        check_organization(grant, organization_id)
        return grant

    async def scoped_cabinets(grant, requested=None):
        cabinets = await repo.cabinets(grant)
        if requested is not None:
            if len(set(requested)) != len(requested):
                raise ApiError(422, "VALIDATION_ERROR", "Cabinet IDs must be unique.")
            by_id = {public_id(c["id"]): c for c in cabinets}
            if any(value not in by_id for value in requested):
                raise ApiError(404, "NOT_FOUND", "Cabinet not found.")
            cabinets = [by_id[value] for value in requested]
        if not cabinets:
            raise ApiError(404, "NOT_FOUND", "No authorized cabinets.")
        return cabinets

    def cabinet_dto(row):
        return Cabinet(id=public_id(row["id"]), name=row["cabinet_name"] or public_id(row["id"]),
                       created_at=row["created_at"], updated_at=row["updated_at"],
                       seller_id=row["seller_sid"] or "", status="active" if row["is_active"] else "paused",
                       linked_sheet={"url": row["spreadsheet_url"], "status": "linked"} if row["spreadsheet_url"] else None)

    def product_dto(row):
        return Product(id=product_id(row["cabinet_id"], row["nm_id"]), cabinet_id=public_id(row["cabinet_id"]),
                       nm_id=str(row["nm_id"]), seller_article=row["vendor_code"], title=row["vendor_code"] or str(row["nm_id"]),
                       created_at=row["created_at"], updated_at=row["updated_at"],
                       brand=Option(id=option_id("brand", row["brand"]),label=row["brand"]) if row["brand"] else None,
                       category=Option(id=option_id("category", row["subject"]),label=row["subject"]) if row["subject"] else None,
                       current_unit_cost=missing("canonical_current_cost_not_ready"))

    def page(items, limit, offset, context, total=None):
        count = len(items) if total is None else total
        return {"items": items if total is not None else items[offset:offset + limit],
                "total": count, "next_cursor": cursors.encode(offset + limit, context) if offset + limit < count else None}

    @app.get(BASE + "/health", response_model=Envelope[dict], tags=["Service"])
    async def health(request: Request):
        await repo.health()
        return response(request, {"status": "ok", "mode": "read_only"})

    @app.get(BASE + "/meta", response_model=Envelope[dict], tags=["Service"])
    async def meta(request: Request):
        return response(request, {
            "auth_mode": "pilot_bearer", "cookies": False, "business_data_write_enabled": False,
            "telegram_login_enabled": False, "cors_origins": list(settings.cors_origins),
            "report_ttl_seconds": settings.report_ttl_seconds, "max_report_observations": settings.max_report_rows,
            "limitations": ["Observed funnel catalog, not the full WB card catalog", "No canonical current costs or groups",
                            "No finance/P&L/unit/planning mutations", "No comparison periods yet", "Snapshots are lost on process restart"],
        })

    @app.get(BASE + "/auth/me", response_model=Envelope[dict], tags=["Auth"])
    async def me(request: Request, grant: Grant = Depends(current_grant)):
        return response(request, {"user": {"id": grant.user_id, "display_name": grant.display_name,
                                           "telegram_id": str(grant.owner_telegram_id)},
                                  "organization_ids": [grant.organization_id], "expires_at": grant.expires_at})

    @app.get(BASE + "/organizations", response_model=Envelope[Page[dict]], tags=["Organizations"])
    async def organizations(request: Request, grant: Grant = Depends(current_grant)):
        return response(request, {"items": [{"id": grant.organization_id, "version": 1, "name": grant.organization_name,
                                           "timezone": "Europe/Moscow", "currency": "RUB"}], "next_cursor": None, "total": 1})

    @app.get(O, response_model=Envelope[dict], tags=["Organizations"])
    async def organization(request: Request, grant: Grant = Depends(organization_scope)):
        return response(request, {"id": grant.organization_id, "name": grant.organization_name,
                                  "version": 1, "timezone": "Europe/Moscow", "currency": "RUB"})

    @app.get(O + "/access", response_model=Envelope[dict], tags=["Organizations"])
    async def access(request: Request, grant: Grant = Depends(organization_scope)):
        cabinets = await scoped_cabinets(grant)
        available = [public_id(c["id"]) for c in cabinets]
        return response(request, {
            "grants": [{"action": action, "scope": "cabinets", "cabinet_ids": available} for action in ["analytics.read", "catalog.read", "marketing.read"]],
            "capabilities": [{"key": name, "state": "read_only" if name in {"reports", "catalog"} else "unavailable",
                              "reason": "Read-only pilot; no writes to shared data.", "write_source": "sheets"}
                             for name in ["reports", "catalog", "planning", "unit_economics", "finance", "period_close", "ai", "imports", "sync_request"]],
            "entitlements": [{"product": "web", "state": "trial", "valid_until": grant.expires_at}],
            "bot_url": None, "limits": {"batch_items": 0, "plan_cells": 0, "report_days": 366,
                                       "report_metrics": 128, "unit_warehouses": 0, "json_bytes": settings.max_body_bytes},
        })

    @app.get(O + "/cabinets", response_model=Envelope[Page[Cabinet]], tags=["Cabinets"])
    async def cabinet_list(request: Request, grant: Grant = Depends(organization_scope)):
        rows = [cabinet_dto(c) for c in await scoped_cabinets(grant)]
        return response(request, {"items": rows, "total": len(rows), "next_cursor": None})

    @app.get(C, response_model=Envelope[Cabinet], tags=["Cabinets"])
    async def cabinet_detail(request: Request, cabinet_id: str, grant: Grant = Depends(organization_scope)):
        return response(request, cabinet_dto((await scoped_cabinets(grant, [cabinet_id]))[0]))

    @app.get(C + "/sync-status", response_model=Envelope[dict], tags=["Cabinets"])
    async def sync_status(request: Request, cabinet_id: str, grant: Grant = Depends(organization_scope)):
        cabinets = await scoped_cabinets(grant, [cabinet_id])
        return response(request, {"cabinet_id": cabinet_id, "state": "unknown", "active_job_id": None,
                                  "next_allowed_at": None, "datasets": await repo.coverage(cabinets)})

    @app.get(C + "/products", response_model=Envelope[Page[Product]], tags=["Products"])
    async def products(request: Request, cabinet_id: str, grant: Grant = Depends(organization_scope),
                       limit: int = Query(50, ge=1, le=200), cursor: str | None = None,
                       search: str = Query("", max_length=200), sort: str = "seller_article", direction: str = "asc",
                       product_ids: Annotated[list[str] | None, Query(max_length=100)] = None,
                       brand_ids: Annotated[list[str] | None, Query(max_length=100)] = None,
                       category_ids: Annotated[list[str] | None, Query(max_length=100)] = None):
        query_fields(request, ["limit", "cursor", "search", "sort", "direction", "product_ids", "brand_ids", "category_ids"])
        filters = Filters(search=search, product_ids=product_ids or [], brand_ids=brand_ids or [], category_ids=category_ids or [])
        cabinets = await scoped_cabinets(grant, [cabinet_id])
        context = [grant.token_sha256, cabinet_id, filters.model_dump(), sort, direction, "catalog"]
        offset = cursors.decode(cursor, context)
        rows, total = await repo.catalog(cabinets, filters, limit, offset, sort, direction)
        return response(request, page([product_dto(r) for r in rows], limit, offset, context, total))

    @app.get(C + "/products/{product_id}", response_model=Envelope[Product], tags=["Products"])
    async def product_detail(request: Request, cabinet_id: str, product_id: str, grant: Grant = Depends(organization_scope)):
        cabinets = await scoped_cabinets(grant, [cabinet_id])
        rows, _ = await repo.catalog(cabinets, Filters(product_ids=[product_id]), 1, 0)
        if not rows:
            raise ApiError(404, "NOT_FOUND", "Product not found.")
        return response(request, product_dto(rows[0]))

    @app.post(O + "/filter-options", response_model=Envelope[Page[Option]], tags=["Products"])
    async def filter_options(request: Request, body: FacetInput, grant: Grant = Depends(organization_scope)):
        cabinets = await scoped_cabinets(grant, body.cabinet_ids)
        context = [grant.token_sha256, body.model_dump(exclude={"cursor", "limit"}), "facets"]
        offset = cursors.decode(body.cursor, context)
        rows, total = await repo.facets(cabinets, body.filters, body.facet, body.search, body.limit, offset)
        return response(request, page(rows, body.limit, offset, context, total))

    @app.get(O + "/metrics", response_model=Envelope[Page[MetricDefinition]], tags=["Reports"])
    async def metrics(request: Request, grant: Grant = Depends(organization_scope), limit: int = Query(50, ge=1, le=200),
                      cursor: str | None = None, report_kind: str | None = None):
        query_fields(request, ["limit", "cursor", "report_kind"])
        if report_kind and report_kind not in {"overview", "rnp", "prices", "marketing"}:
            raise unavailable()
        context = [grant.token_sha256, "metrics", report_kind]
        rows = sorted(DEFINITIONS.values(), key=lambda m: m.code)
        return response(request, page(rows, limit, cursors.decode(cursor, context), context))

    @app.get(O + "/report-definitions", response_model=Envelope[dict], tags=["Reports"])
    async def report_definitions(request: Request, grant: Grant = Depends(organization_scope)):
        return response(request, {"items": [{"kind": kind, "allowed_groupings": [["cabinet"], ["product"], ["date"]],
                                            "allowed_metrics": list(DEFINITIONS), "default_metrics": DEFAULT_METRICS,
                                            "supports_comparison": False, "available_granularities": ["day", "week", "month"],
                                            "classification_versions": [], "state": "ready", "reason": "Observed DB data; see coverage."}
                                           for kind in ["overview", "rnp", "prices", "marketing"]]})

    @app.post(O + "/reports", response_model=Envelope[Report], tags=["Reports"])
    async def create_report(request: Request, body: ReportInput, grant: Grant = Depends(organization_scope)):
        limiter.check("reports:" + grant.token_sha256, 10)
        cabinets = await scoped_cabinets(grant, body.cabinet_ids)
        return response(request, await reports.create(grant, cabinets, body))

    async def snapshot(grant, report_id):
        return reports.get(grant, report_id, await scoped_cabinets(grant))

    @app.get(O + "/reports/{report_id}", response_model=Envelope[Report], tags=["Reports"])
    async def report_detail(request: Request, report_id: str, grant: Grant = Depends(organization_scope)):
        return response(request, (await snapshot(grant, report_id)).report)

    @app.get(O + "/reports/{report_id}/summary", response_model=Envelope[ReportSummary], tags=["Reports"])
    async def report_summary(request: Request, report_id: str, grant: Grant = Depends(organization_scope)):
        return response(request, (await snapshot(grant, report_id)).summary)

    @app.get(O + "/reports/{report_id}/rows", response_model=Envelope[Page[ReportRow]], tags=["Reports"])
    async def report_rows(request: Request, report_id: str, grant: Grant = Depends(organization_scope),
                          limit: int = Query(50, ge=1, le=200), cursor: str | None = None,
                          sort: str = "label", direction: str = "asc",
                          metric_codes: Annotated[list[str] | None, Query(max_length=128)] = None):
        query_fields(request, ["limit", "cursor", "sort", "direction", "metric_codes"])
        data = await snapshot(grant, report_id)
        codes = metric_codes or data.report.input.metric_codes
        if not set(codes).issubset(data.report.input.metric_codes) or direction not in {"asc", "desc"}:
            raise ApiError(422, "UNSUPPORTED_METRIC", "Invalid requested metric subset or sort direction.")
        if sort != "label" and sort not in data.report.input.metric_codes:
            raise ApiError(422, "UNSUPPORTED_FILTER", "Sort must be label or a metric in this snapshot.")
        rows = list(data.rows)
        if sort == "label":
            rows.sort(key=lambda r: (r.dimensions[0].label, r.id), reverse=direction == "desc")
        else:
            present = [r for r in rows if r.cells[sort].value is not None]
            absent = [r for r in rows if r.cells[sort].value is None]
            present.sort(key=lambda r: (Decimal(str(r.cells[sort].value)), r.id), reverse=direction == "desc")
            rows = present + sorted(absent, key=lambda r: r.id)
        context = [grant.token_sha256, report_id, codes, sort, direction, "rows"]
        offset = cursors.decode(cursor, context)
        result = page(rows, limit, offset, context)
        result["items"] = [row.model_copy(update={"cells": {code: row.cells[code] for code in codes}}) for row in result["items"]]
        return response(request, result)

    @app.get(O + "/reports/{report_id}/series", response_model=Envelope[Page[SeriesPoint]], tags=["Reports"])
    async def report_series(request: Request, report_id: str, grant: Grant = Depends(organization_scope),
                            limit: int = Query(50, ge=1, le=200), cursor: str | None = None,
                            metric_codes: Annotated[list[str] | None, Query(max_length=128)] = None):
        query_fields(request, ["limit", "cursor", "metric_codes"])
        data = await snapshot(grant, report_id)
        codes = metric_codes or data.report.input.metric_codes
        if not set(codes).issubset(data.report.input.metric_codes):
            raise ApiError(422, "UNSUPPORTED_METRIC", "Metrics are not in this snapshot.")
        context = [grant.token_sha256, report_id, codes, "series"]
        result = page(data.series, limit, cursors.decode(cursor, context), context)
        result["items"] = [point.model_copy(update={"cells": {code: point.cells[code] for code in codes}}) for point in result["items"]]
        return response(request, result)

    @app.api_route(O + "/{unimplemented_path:path}", methods=["GET", "POST", "PATCH", "DELETE", "PUT"], include_in_schema=False)
    async def not_implemented(unimplemented_path: str, grant: Grant = Depends(organization_scope)):
        raise unavailable()

    return app
