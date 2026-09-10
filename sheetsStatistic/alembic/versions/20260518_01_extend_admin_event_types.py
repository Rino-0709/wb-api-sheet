"""extend admin event types with auth/api/sync alerts

revision = 20260518_01
down_revision = 20260517_02

Adds new values to the `admineventtype` Postgres ENUM:
  - auth_token_failed   (Google OAuth/SA token revoked / WB API key invalid)
  - wb_api_failed       (WB endpoint returned 401/403/persistent 5xx)
  - sync_job_failed     (nightly task crashed)
  - rate_limit_hit      (Sheets/WB API quota exceeded repeatedly)
  - db_connection_lost  (PostgreSQL not reachable)

ALTER TYPE ... ADD VALUE — non-blocking and does not need DROP/CREATE.
"""

from __future__ import annotations

from alembic import op


revision = "20260518_01"
down_revision = "20260517_02"
branch_labels = None
depends_on = None


_NEW_VALUES = [
    "auth_token_failed",
    "wb_api_failed",
    "sync_job_failed",
    "rate_limit_hit",
    "db_connection_lost",
]


def upgrade() -> None:
    # ALTER TYPE ... ADD VALUE IF NOT EXISTS doesn't run inside a tx in
    # older PG. Use COMMIT and isolate each statement.
    op.execute("COMMIT")
    for value in _NEW_VALUES:
        op.execute(
            f"ALTER TYPE admineventtype ADD VALUE IF NOT EXISTS '{value}'"
        )


def downgrade() -> None:
    # PostgreSQL не поддерживает удаление значения из enum штатно.
    # Делать пересоздание ENUM не имеет смысла — оставляем no-op.
    pass
