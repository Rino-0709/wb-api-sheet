"""add supplier sale raw table

Revision ID: 20260424_02
Revises: 20260424_01
Create Date: 2026-04-24
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20260424_02"
down_revision = "20260424_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "supplier_sale_raw",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("spreadsheet_id", sa.String(length=128), nullable=False),
        sa.Column("telegram_id", sa.BigInteger(), nullable=True),
        sa.Column("report_date", sa.Date(), nullable=False),
        sa.Column("sale_datetime", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_change_datetime", sa.DateTime(timezone=True), nullable=False),
        sa.Column("warehouse_name", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("warehouse_type", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("country_name", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("oblast_okrug_name", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("region_name", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("supplier_article", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("nm_id", sa.Integer(), nullable=False),
        sa.Column("barcode", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("category", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("subject", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("brand", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("tech_size", sa.String(length=128), nullable=False, server_default=""),
        sa.Column("income_id", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_supply", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("is_realization", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("total_price", sa.Float(), nullable=False, server_default="0"),
        sa.Column("discount_percent", sa.Float(), nullable=False, server_default="0"),
        sa.Column("spp", sa.Float(), nullable=False, server_default="0"),
        sa.Column("payment_sale_amount", sa.Float(), nullable=False, server_default="0"),
        sa.Column("for_pay", sa.Float(), nullable=False, server_default="0"),
        sa.Column("finished_price", sa.Float(), nullable=False, server_default="0"),
        sa.Column("price_with_disc", sa.Float(), nullable=False, server_default="0"),
        sa.Column("sale_id", sa.String(length=255), nullable=False),
        sa.Column("sticker", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("g_number", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("srid", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("spreadsheet_id", "sale_id", name="uq_supplier_sale_raw_sheet_sale_id"),
    )

    op.create_index("ix_supplier_sale_raw_spreadsheet_id", "supplier_sale_raw", ["spreadsheet_id"])
    op.create_index("ix_supplier_sale_raw_telegram_id", "supplier_sale_raw", ["telegram_id"])
    op.create_index("ix_supplier_sale_raw_report_date", "supplier_sale_raw", ["report_date"])
    op.create_index("ix_supplier_sale_raw_sale_datetime", "supplier_sale_raw", ["sale_datetime"])
    op.create_index(
        "ix_supplier_sale_raw_last_change_datetime",
        "supplier_sale_raw",
        ["last_change_datetime"],
    )
    op.create_index("ix_supplier_sale_raw_nm_id", "supplier_sale_raw", ["nm_id"])
    op.create_index("ix_supplier_sale_raw_sheet_date", "supplier_sale_raw", ["spreadsheet_id", "report_date"])
    op.create_index(
        "ix_supplier_sale_raw_sheet_nm_date",
        "supplier_sale_raw",
        ["spreadsheet_id", "nm_id", "report_date"],
    )
    op.create_index(
        "ix_supplier_sale_raw_sheet_last_change",
        "supplier_sale_raw",
        ["spreadsheet_id", "last_change_datetime"],
    )


def downgrade() -> None:
    op.drop_index("ix_supplier_sale_raw_sheet_last_change", table_name="supplier_sale_raw")
    op.drop_index("ix_supplier_sale_raw_sheet_nm_date", table_name="supplier_sale_raw")
    op.drop_index("ix_supplier_sale_raw_sheet_date", table_name="supplier_sale_raw")
    op.drop_index("ix_supplier_sale_raw_nm_id", table_name="supplier_sale_raw")
    op.drop_index("ix_supplier_sale_raw_last_change_datetime", table_name="supplier_sale_raw")
    op.drop_index("ix_supplier_sale_raw_sale_datetime", table_name="supplier_sale_raw")
    op.drop_index("ix_supplier_sale_raw_report_date", table_name="supplier_sale_raw")
    op.drop_index("ix_supplier_sale_raw_telegram_id", table_name="supplier_sale_raw")
    op.drop_index("ix_supplier_sale_raw_spreadsheet_id", table_name="supplier_sale_raw")
    op.drop_table("supplier_sale_raw")
