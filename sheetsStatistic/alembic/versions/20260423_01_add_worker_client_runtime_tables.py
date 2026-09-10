"""add worker/client runtime tables

Revision ID: 20260423_01
Revises:
Create Date: 2026-04-23
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = "20260423_01"
down_revision = None
branch_labels = None
depends_on = None


client_platform = postgresql.ENUM(
    "telegram",
    "max",
    "manual",
    name="clientplatform",
    create_type=False,
)
client_status = postgresql.ENUM(
    "new",
    "backfilling",
    "active",
    "grace_period",
    "paused_nonpayment",
    "failed",
    "archived",
    name="clientstatus",
    create_type=False,
)
secret_type = postgresql.ENUM(
    "wb_api_key",
    "wb_analytics_key",
    "wb_advert_key",
    "api_key",
    "other",
    name="secrettype",
    create_type=False,
)
subscription_state = postgresql.ENUM(
    "pending",
    "active",
    "grace_period",
    "past_due",
    "canceled",
    "expired",
    name="subscriptionstate",
    create_type=False,
)
payment_state = postgresql.ENUM(
    "pending",
    "succeeded",
    "failed",
    "canceled",
    "refunded",
    name="paymentstate",
    create_type=False,
)
payment_provider = postgresql.ENUM(
    "yookassa",
    "manual",
    "other",
    name="paymentprovider",
    create_type=False,
)
sync_job_type = postgresql.ENUM(
    "initial_backfill",
    "nightly_update",
    "interactive_refresh",
    "manual_rebuild",
    "manual_input_sync",
    name="syncjobtype",
    create_type=False,
)
sync_job_status = postgresql.ENUM(
    "queued",
    "running",
    "rate_limited",
    "completed",
    "partial",
    "failed",
    "canceled",
    name="syncjobstatus",
    create_type=False,
)


def upgrade() -> None:
    bind = op.get_bind()
    client_platform.create(bind, checkfirst=True)
    client_status.create(bind, checkfirst=True)
    secret_type.create(bind, checkfirst=True)
    subscription_state.create(bind, checkfirst=True)
    payment_state.create(bind, checkfirst=True)
    payment_provider.create(bind, checkfirst=True)
    sync_job_type.create(bind, checkfirst=True)
    sync_job_status.create(bind, checkfirst=True)

    op.create_table(
        "worker_node",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("label", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("api_base_url", sa.String(length=512), nullable=True),
        sa.Column("internal_base_url", sa.String(length=512), nullable=True),
        sa.Column("region", sa.String(length=64), nullable=False, server_default="ru"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("max_clients", sa.Integer(), nullable=False, server_default="50"),
        sa.Column("current_clients", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("code", name="uq_worker_node_code"),
    )
    op.create_index("ix_worker_node_is_active", "worker_node", ["is_active"])

    op.create_table(
        "client_account",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("platform", client_platform, nullable=False, server_default="telegram"),
        sa.Column("platform_user_id", sa.String(length=128), nullable=False),
        sa.Column("platform_username", sa.String(length=255), nullable=True),
        sa.Column("display_name", sa.String(length=255), nullable=True),
        sa.Column("legacy_telegram_id", sa.BigInteger(), nullable=True),
        sa.Column("worker_id", sa.Integer(), sa.ForeignKey("worker_node.id", ondelete="SET NULL"), nullable=True),
        sa.Column("status", client_status, nullable=False, server_default="new"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("became_client_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("grace_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("platform", "platform_user_id", name="uq_client_account_platform_user"),
    )
    op.create_index("ix_client_account_status", "client_account", ["status"])
    op.create_index("ix_client_account_worker_status", "client_account", ["worker_id", "status"])
    op.create_index("ix_client_account_legacy_telegram", "client_account", ["legacy_telegram_id"])

    op.create_table(
        "client_secret",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("client_id", sa.Integer(), sa.ForeignKey("client_account.id", ondelete="CASCADE"), nullable=False),
        sa.Column("secret_type", secret_type, nullable=False, server_default="wb_api_key"),
        sa.Column("encrypted_value", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("last_rotated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("client_id", "secret_type", name="uq_client_secret_type"),
    )
    op.create_index("ix_client_secret_client", "client_secret", ["client_id"])

    op.create_table(
        "client_spreadsheet",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("client_id", sa.Integer(), sa.ForeignKey("client_account.id", ondelete="CASCADE"), nullable=False),
        sa.Column("spreadsheet_id", sa.String(length=128), nullable=True),
        sa.Column("spreadsheet_url", sa.Text(), nullable=True),
        sa.Column("starter_spreadsheet_id", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=64), nullable=False, server_default="pending"),
        sa.Column("apps_script_configured", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("client_id", name="uq_client_spreadsheet_client"),
        sa.UniqueConstraint("spreadsheet_id", name="uq_client_spreadsheet_sheet"),
    )
    op.create_index("ix_client_spreadsheet_client", "client_spreadsheet", ["client_id"])

    op.create_table(
        "client_subscription",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("client_id", sa.Integer(), sa.ForeignKey("client_account.id", ondelete="CASCADE"), nullable=False),
        sa.Column("plan_code", sa.String(length=64), nullable=False, server_default="base"),
        sa.Column("state", subscription_state, nullable=False, server_default="pending"),
        sa.Column("auto_renew", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("grace_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_charge_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("payment_provider", payment_provider, nullable=False, server_default="yookassa"),
        sa.Column("provider_customer_id", sa.String(length=128), nullable=True),
        sa.Column("provider_subscription_id", sa.String(length=128), nullable=True),
        sa.Column("provider_payment_method_id", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_client_subscription_client_state", "client_subscription", ["client_id", "state"])
    op.create_index("ix_client_subscription_expires", "client_subscription", ["expires_at"])

    op.create_table(
        "client_payment",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("client_id", sa.Integer(), sa.ForeignKey("client_account.id", ondelete="CASCADE"), nullable=False),
        sa.Column("payment_provider", payment_provider, nullable=False, server_default="yookassa"),
        sa.Column("provider_payment_id", sa.String(length=128), nullable=False),
        sa.Column("provider_subscription_id", sa.String(length=128), nullable=True),
        sa.Column("provider_payment_method_id", sa.String(length=128), nullable=True),
        sa.Column("amount_rub", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("currency", sa.String(length=8), nullable=False, server_default="RUB"),
        sa.Column("status", payment_state, nullable=False, server_default="pending"),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("raw_payload", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint(
            "payment_provider",
            "provider_payment_id",
            name="uq_client_payment_provider_payment",
        ),
    )
    op.create_index("ix_client_payment_client_status", "client_payment", ["client_id", "status"])
    op.create_index("ix_client_payment_created", "client_payment", ["created_at"])

    op.create_table(
        "client_sync_job",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("client_id", sa.Integer(), sa.ForeignKey("client_account.id", ondelete="CASCADE"), nullable=False),
        sa.Column("worker_id", sa.Integer(), sa.ForeignKey("worker_node.id", ondelete="SET NULL"), nullable=True),
        sa.Column("job_type", sync_job_type, nullable=False, server_default="nightly_update"),
        sa.Column("status", sync_job_status, nullable=False, server_default="queued"),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=True),
        sa.Column("target_date_from", sa.Date(), nullable=True),
        sa.Column("target_date_to", sa.Date(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("summary_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_client_sync_job_client_status", "client_sync_job", ["client_id", "status"])
    op.create_index("ix_client_sync_job_worker_status", "client_sync_job", ["worker_id", "status"])
    op.create_index("ix_client_sync_job_type_status", "client_sync_job", ["job_type", "status"])
    op.create_index("ix_client_sync_job_scheduled", "client_sync_job", ["scheduled_for"])

    op.create_table(
        "client_sync_progress",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("client_id", sa.Integer(), sa.ForeignKey("client_account.id", ondelete="CASCADE"), nullable=False),
        sa.Column("stream_key", sa.String(length=64), nullable=False),
        sa.Column("cursor_date", sa.Date(), nullable=True),
        sa.Column("cursor_int", sa.Integer(), nullable=True),
        sa.Column("cursor_text", sa.String(length=255), nullable=True),
        sa.Column("checkpoint_json", sa.JSON(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("client_id", "stream_key", name="uq_client_sync_progress_stream"),
    )
    op.create_index("ix_client_sync_progress_client", "client_sync_progress", ["client_id"])


def downgrade() -> None:
    op.drop_index("ix_client_sync_progress_client", table_name="client_sync_progress")
    op.drop_table("client_sync_progress")

    op.drop_index("ix_client_sync_job_scheduled", table_name="client_sync_job")
    op.drop_index("ix_client_sync_job_type_status", table_name="client_sync_job")
    op.drop_index("ix_client_sync_job_worker_status", table_name="client_sync_job")
    op.drop_index("ix_client_sync_job_client_status", table_name="client_sync_job")
    op.drop_table("client_sync_job")

    op.drop_index("ix_client_payment_created", table_name="client_payment")
    op.drop_index("ix_client_payment_client_status", table_name="client_payment")
    op.drop_table("client_payment")

    op.drop_index("ix_client_subscription_expires", table_name="client_subscription")
    op.drop_index("ix_client_subscription_client_state", table_name="client_subscription")
    op.drop_table("client_subscription")

    op.drop_index("ix_client_spreadsheet_client", table_name="client_spreadsheet")
    op.drop_table("client_spreadsheet")

    op.drop_index("ix_client_secret_client", table_name="client_secret")
    op.drop_table("client_secret")

    op.drop_index("ix_client_account_legacy_telegram", table_name="client_account")
    op.drop_index("ix_client_account_worker_status", table_name="client_account")
    op.drop_index("ix_client_account_status", table_name="client_account")
    op.drop_table("client_account")

    op.drop_index("ix_worker_node_is_active", table_name="worker_node")
    op.drop_table("worker_node")

    bind = op.get_bind()
    sync_job_status.drop(bind, checkfirst=True)
    sync_job_type.drop(bind, checkfirst=True)
    payment_provider.drop(bind, checkfirst=True)
    payment_state.drop(bind, checkfirst=True)
    subscription_state.drop(bind, checkfirst=True)
    secret_type.drop(bind, checkfirst=True)
    client_status.drop(bind, checkfirst=True)
    client_platform.drop(bind, checkfirst=True)
