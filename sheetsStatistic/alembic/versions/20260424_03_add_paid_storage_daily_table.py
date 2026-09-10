"""add paid storage daily table

Revision ID: 20260424_03
Revises: 20260424_02
Create Date: 2026-04-24
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20260424_03"
down_revision = "20260424_02"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "paid_storage_daily",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("spreadsheet_id", sa.String(length=128), nullable=False),
        sa.Column("telegram_id", sa.BigInteger(), nullable=True),
        sa.Column("report_date", sa.Date(), nullable=False),
        sa.Column("original_date", sa.Date(), nullable=True),
        sa.Column("tariff_fix_date", sa.Date(), nullable=True),
        sa.Column("tariff_lower_date", sa.Date(), nullable=True),
        sa.Column("office_id", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("warehouse", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("warehouse_coef", sa.Float(), nullable=False, server_default="0"),
        sa.Column("log_warehouse_coef", sa.Float(), nullable=False, server_default="0"),
        sa.Column("gi_id", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("chrt_id", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("size", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("barcode", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("subject", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("brand", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("vendor_code", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("nm_id", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("volume", sa.Float(), nullable=False, server_default="0"),
        sa.Column("calc_type", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("warehouse_price", sa.Float(), nullable=False, server_default="0"),
        sa.Column("barcodes_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("pallet_place_code", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("pallet_count", sa.Float(), nullable=False, server_default="0"),
        sa.Column("loyalty_discount", sa.Float(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint(
            "spreadsheet_id",
            "report_date",
            "nm_id",
            "office_id",
            "gi_id",
            "chrt_id",
            "barcode",
            "original_date",
            name="uq_paid_storage_daily_sheet_scope",
        ),
    )
    op.create_index("ix_paid_storage_daily_spreadsheet_id", "paid_storage_daily", ["spreadsheet_id"])
    op.create_index("ix_paid_storage_daily_telegram_id", "paid_storage_daily", ["telegram_id"])
    op.create_index("ix_paid_storage_daily_report_date", "paid_storage_daily", ["report_date"])
    op.create_index("ix_paid_storage_daily_nm_id", "paid_storage_daily", ["nm_id"])
    op.create_index("ix_paid_storage_daily_sheet_date", "paid_storage_daily", ["spreadsheet_id", "report_date"])
    op.create_index(
        "ix_paid_storage_daily_sheet_nm_date",
        "paid_storage_daily",
        ["spreadsheet_id", "nm_id", "report_date"],
    )


def downgrade() -> None:
    op.drop_index("ix_paid_storage_daily_sheet_nm_date", table_name="paid_storage_daily")
    op.drop_index("ix_paid_storage_daily_sheet_date", table_name="paid_storage_daily")
    op.drop_index("ix_paid_storage_daily_nm_id", table_name="paid_storage_daily")
    op.drop_index("ix_paid_storage_daily_report_date", table_name="paid_storage_daily")
    op.drop_index("ix_paid_storage_daily_telegram_id", table_name="paid_storage_daily")
    op.drop_index("ix_paid_storage_daily_spreadsheet_id", table_name="paid_storage_daily")
    op.drop_table("paid_storage_daily")
