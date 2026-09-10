"""add admin bot tables

Revision ID: 20260423_02
Revises: 20260423_01
Create Date: 2026-04-23
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260423_02"
down_revision = "20260423_01"
branch_labels = None
depends_on = None


admin_contact_platform = postgresql.ENUM(
    "telegram",
    "max",
    name="admincontactplatform",
    create_type=False,
)
admin_event_level = postgresql.ENUM(
    "info",
    "warning",
    "error",
    "critical",
    name="admineventlevel",
    create_type=False,
)
admin_event_type = postgresql.ENUM(
    "user_started",
    "payment_succeeded",
    "payment_failed",
    "subscription_renewed",
    "client_added",
    "service_down",
    "service_recovered",
    "manual_action",
    name="admineventtype",
    create_type=False,
)


def upgrade() -> None:
    bind = op.get_bind()
    admin_contact_platform.create(bind, checkfirst=True)
    admin_event_level.create(bind, checkfirst=True)
    admin_event_type.create(bind, checkfirst=True)

    op.create_table(
        "admin_contact",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("platform", admin_contact_platform, nullable=False, server_default="telegram"),
        sa.Column("platform_user_id", sa.String(length=128), nullable=False),
        sa.Column("platform_username", sa.String(length=255), nullable=True),
        sa.Column("display_name", sa.String(length=255), nullable=True),
        sa.Column("chat_id", sa.String(length=128), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("platform", "platform_user_id", name="uq_admin_contact_platform_user"),
    )

    op.create_table(
        "admin_event",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("event_type", admin_event_type, nullable=False, server_default="manual_action"),
        sa.Column("level", admin_event_level, nullable=False, server_default="info"),
        sa.Column("source", sa.String(length=64), nullable=False, server_default="unknown"),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("client_id", sa.Integer(), sa.ForeignKey("client_account.id", ondelete="SET NULL"), nullable=True),
        sa.Column("platform", sa.String(length=64), nullable=True),
        sa.Column("platform_user_id", sa.String(length=128), nullable=True),
        sa.Column("payload_json", sa.JSON(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivery_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_admin_event_sent_created", "admin_event", ["sent_at", "created_at"])
    op.create_index("ix_admin_event_type_created", "admin_event", ["event_type", "created_at"])
    op.create_index("ix_admin_event_level_created", "admin_event", ["level", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_admin_event_level_created", table_name="admin_event")
    op.drop_index("ix_admin_event_type_created", table_name="admin_event")
    op.drop_index("ix_admin_event_sent_created", table_name="admin_event")
    op.drop_table("admin_event")
    op.drop_table("admin_contact")

    bind = op.get_bind()
    admin_event_type.drop(bind, checkfirst=True)
    admin_event_level.drop(bind, checkfirst=True)
    admin_contact_platform.drop(bind, checkfirst=True)
