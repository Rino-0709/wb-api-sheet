"""add admin_alert_snooze table

revision = 20260518_02
down_revision = 20260518_01

Snooze хранится по типу события. Когда админ нажимает "🔕 Snooze 1h"
в Telegram, в таблицу записывается (event_type, snoozed_until) и
диспатчер на это время не шлёт события этого типа.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "20260518_02"
down_revision = "20260518_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "admin_alert_snooze",
        sa.Column("event_type", sa.String(length=64), primary_key=True),
        sa.Column("snoozed_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("snoozed_by", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_admin_alert_snooze_until",
        "admin_alert_snooze",
        ["snoozed_until"],
    )


def downgrade() -> None:
    op.drop_index("ix_admin_alert_snooze_until", table_name="admin_alert_snooze")
    op.drop_table("admin_alert_snooze")
