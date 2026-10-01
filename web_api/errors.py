from __future__ import annotations

from dataclasses import dataclass, field

from fastapi import Request
from fastapi.responses import JSONResponse


@dataclass
class ApiError(Exception):
    status: int
    code: str
    message: str
    field_errors: list[dict] = field(default_factory=list)
    retry_after: int | None = None


def error_response(request: Request, error: ApiError) -> JSONResponse:
    body = {
        "code": error.code,
        "message": error.message,
        "request_id": getattr(request.state, "request_id", "unknown"),
        "retryable": error.status in {429, 503, 504} and error.code != "FEATURE_NOT_READY",
        "field_errors": error.field_errors,
    }
    headers = {"Cache-Control": "no-store"}
    if error.retry_after is not None:
        headers["Retry-After"] = str(error.retry_after)
        body["retry_after_seconds"] = error.retry_after
    if error.status == 401:
        headers["WWW-Authenticate"] = "Bearer"
    return JSONResponse({"error": body}, status_code=error.status, headers=headers)


def unavailable(message: str = "This feature is not enabled in the read-only pilot.") -> ApiError:
    return ApiError(503, "FEATURE_NOT_READY", message)
