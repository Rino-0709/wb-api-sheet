"""Fail closed before any database connection; do not discover legacy config."""

from dataclasses import dataclass, field
from ipaddress import ip_address
import os
import re
from urllib.parse import unquote, urlsplit


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


def validate_database_url(url: str, *, test_only: bool = False) -> str:
    message = "Database URL must name a dedicated local presentation database, without URL options"
    try:
        parsed = urlsplit(url)
        names = {"primeseller_presentation_test"}
        if not test_only:
            names.add("primeseller_presentation")
        if (
            parsed.scheme not in {"postgres", "postgresql"}
            or not parsed.hostname or not is_loopback(parsed.hostname)
            or unquote(parsed.path) not in {"/" + name for name in names}
            or parsed.query or parsed.fragment
            or "?" in url or "#" in url
            or parsed.port == 0 or any(char.isspace() for char in url)
        ):
            raise ValueError(message)
    except (TypeError, ValueError):
        raise ValueError(message) from None
    return url


@dataclass(frozen=True)
class Settings:
    database_url: str = field(repr=False)
    api_key: str = field(repr=False)
    workspace_id: str = "default"
    max_body_bytes: int = 8 * 1024 * 1024
    auth_enabled: bool = False

    def __post_init__(self):
        validate_database_url(self.database_url)
        if not self.api_key or not self.api_key.isascii() or any(c.isspace() for c in self.api_key):
            raise ValueError("PRESENTATION_API_KEY must be a nonempty ASCII token")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", self.workspace_id):
            raise ValueError("Invalid presentation workspace identifier")
        if not isinstance(self.max_body_bytes, int) or self.max_body_bytes < 1:
            raise ValueError("Body limit must be positive")
        if not isinstance(self.auth_enabled, bool):
            raise ValueError("Authentication flag must be boolean")

    @classmethod
    def from_env(cls):
        auth_flag = os.environ.get("PRESENTATION_AUTH_ENABLED", "0")
        if auth_flag not in {"0", "1"}:
            raise ValueError("PRESENTATION_AUTH_ENABLED must be 0 or 1")
        return cls(
            database_url=os.environ.get("PRESENTATION_DATABASE_URL", ""),
            api_key=os.environ.get("PRESENTATION_API_KEY", ""),
            workspace_id=os.environ.get("PRESENTATION_WORKSPACE_ID", "default"),
            auth_enabled=auth_flag == "1",
        )
