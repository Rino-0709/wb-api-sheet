from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from web_api.errors import ApiError


class Grant(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    organization_id: str = Field(pattern=r"^org_[a-z0-9]+$")
    organization_name: str
    user_id: str
    display_name: str
    owner_telegram_id: int
    cabinet_ids: list[int] = Field(min_length=1, max_length=100)
    # Required field: explicit null permits non-expiring pilot access.
    expires_at: datetime | None


def authenticate(token: str | None, path: Path) -> Grant:
    if not token or len(token) > 256:
        raise ApiError(401, "AUTH_REQUIRED", "A pilot Bearer token is required.")
    digest = hashlib.sha256(token.encode()).hexdigest()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        grants = [Grant.model_validate(row) for row in data["grants"]]
        if any(g.expires_at is not None and g.expires_at.tzinfo is None for g in grants):
            raise ValueError("Grant expiry must include timezone")
    except (OSError, ValueError, KeyError, TypeError):
        raise ApiError(503, "SERVICE_UNAVAILABLE", "Access configuration is unavailable.") from None
    for grant in grants:
        if hmac.compare_digest(grant.token_sha256, digest):
            if grant.expires_at is not None and grant.expires_at <= datetime.now(timezone.utc):
                raise ApiError(401, "SESSION_EXPIRED", "The pilot access has expired.")
            return grant
    raise ApiError(401, "AUTH_REQUIRED", "Invalid pilot access token.")


def check_organization(grant: Grant, organization_id: str) -> None:
    if not hmac.compare_digest(grant.organization_id.encode(), organization_id.encode()):
        raise ApiError(404, "NOT_FOUND", "Organization not found.")


def fingerprint(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


class CursorCodec:
    def __init__(self, secret: str):
        self.secret = secret.encode()

    def encode(self, offset: int, context: object) -> str:
        payload = json.dumps({"offset": offset, "context": fingerprint(context)}, separators=(",", ":"))
        data = base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")
        signature = hmac.new(self.secret, data.encode(), hashlib.sha256).hexdigest()
        return f"{data}.{signature}"

    def decode(self, cursor: str | None, context: object) -> int:
        if cursor is None:
            return 0
        try:
            if len(cursor) > 1024:
                raise ValueError()
            data, signature = cursor.split(".")
            expected = hmac.new(self.secret, data.encode(), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(signature, expected):
                raise ValueError()
            payload = json.loads(base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)))
            offset = payload["offset"]
            if payload["context"] != fingerprint(context) or type(offset) is not int or not 0 <= offset <= 100000:
                raise ValueError()
            return offset
        except (ValueError, KeyError, TypeError):
            raise ApiError(400, "INVALID_CURSOR", "Cursor does not match this query.") from None


class RateLimiter:
    def __init__(self, capacity: int = 4096):
        self.capacity = capacity
        self.buckets: OrderedDict[str, tuple[float, int]] = OrderedDict()

    def check(self, key: str, limit: int, window: int = 60) -> None:
        now = time.monotonic()
        start, count = self.buckets.pop(key, (now, 0))
        if now - start >= window:
            start, count = now, 0
        self.buckets[key] = (start, count + 1)
        while len(self.buckets) > self.capacity:
            self.buckets.popitem(last=False)
        if count >= limit:
            raise ApiError(429, "RATE_LIMITED", "Please wait before retrying.",
                           retry_after=max(1, int(window - (now - start)) + 1))
