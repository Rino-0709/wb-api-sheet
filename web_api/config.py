from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    database_url: str
    grants_file: Path
    cursor_secret: str
    cors_origins: tuple[str, ...] = ("*",)
    report_ttl_seconds: int = 3600
    report_cache_bytes: int = 32 * 1024 * 1024
    max_report_rows: int = 20000
    max_body_bytes: int = 131072

    @classmethod
    def from_env(cls) -> "Settings":
        secret = os.environ["WEB_API_CURSOR_SECRET"]
        if len(secret) < 32:
            raise ValueError("WEB_API_CURSOR_SECRET must contain at least 32 characters")
        return cls(
            database_url=os.environ["WEB_API_DATABASE_URL"],
            grants_file=Path(os.environ["WEB_API_GRANTS_FILE"]),
            cursor_secret=secret,
            cors_origins=tuple(os.environ.get("WEB_API_CORS_ORIGINS", "*").split(",")),
        )
