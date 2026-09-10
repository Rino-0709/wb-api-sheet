"""add wb tariff cache tables (box, pallet, commission, return)

Revision ID: 20260517_01
Revises: 20260515_01
Create Date: 2026-05-17
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20260517_01"
down_revision = "20260515_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── Box ──────────────────────────────────────────────────────────────
    op.create_table(
        "wb_tariff_box_daily",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("effective_date", sa.Date(), nullable=False),
        sa.Column("dt_next_box", sa.Date(), nullable=True),
        sa.Column("dt_till_max", sa.Date(), nullable=True),
        sa.Column("geo_name", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("warehouse_name", sa.String(length=255), nullable=False),
        sa.Column("box_delivery_base", sa.Float(), nullable=False, server_default="0"),
        sa.Column("box_delivery_coef_expr", sa.Float(), nullable=False, server_default="0"),
        sa.Column("box_delivery_liter", sa.Float(), nullable=False, server_default="0"),
        sa.Column("box_delivery_marketplace_base", sa.Float(), nullable=False, server_default="0"),
        sa.Column("box_delivery_marketplace_coef_expr", sa.Float(), nullable=False, server_default="0"),
        sa.Column("box_delivery_marketplace_liter", sa.Float(), nullable=False, server_default="0"),
        sa.Column("box_storage_base", sa.Float(), nullable=False, server_default="0"),
        sa.Column("box_storage_coef_expr", sa.Float(), nullable=False, server_default="0"),
        sa.Column("box_storage_liter", sa.Float(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("effective_date", "warehouse_name", name="uq_wb_tariff_box_daily_date_wh"),
    )
    op.create_index("ix_wb_tariff_box_daily_date", "wb_tariff_box_daily", ["effective_date"])

    # ── Pallet ───────────────────────────────────────────────────────────
    op.create_table(
        "wb_tariff_pallet_daily",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("effective_date", sa.Date(), nullable=False),
        sa.Column("dt_next_pallet", sa.Date(), nullable=True),
        sa.Column("dt_till_max", sa.Date(), nullable=True),
        sa.Column("warehouse_name", sa.String(length=255), nullable=False),
        sa.Column("pallet_delivery_expr", sa.Float(), nullable=False, server_default="0"),
        sa.Column("pallet_delivery_value_base", sa.Float(), nullable=False, server_default="0"),
        sa.Column("pallet_delivery_value_liter", sa.Float(), nullable=False, server_default="0"),
        sa.Column("pallet_storage_expr", sa.Float(), nullable=False, server_default="0"),
        sa.Column("pallet_storage_value_expr", sa.Float(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("effective_date", "warehouse_name", name="uq_wb_tariff_pallet_daily_date_wh"),
    )
    op.create_index("ix_wb_tariff_pallet_daily_date", "wb_tariff_pallet_daily", ["effective_date"])

    # ── Commission ───────────────────────────────────────────────────────
    op.create_table(
        "wb_tariff_commission",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("effective_date", sa.Date(), nullable=False),
        sa.Column("parent_id", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("parent_name", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("subject_id", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("subject_name", sa.String(length=255), nullable=False, server_default=""),
        sa.Column("kgvp_marketplace", sa.Float(), nullable=False, server_default="0"),
        sa.Column("kgvp_supplier", sa.Float(), nullable=False, server_default="0"),
        sa.Column("kgvp_supplier_express", sa.Float(), nullable=False, server_default="0"),
        sa.Column("kgvp_pickup", sa.Float(), nullable=False, server_default="0"),
        sa.Column("kgvp_booking", sa.Float(), nullable=False, server_default="0"),
        sa.Column("paid_storage_kgvp", sa.Float(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("effective_date", "subject_id", name="uq_wb_tariff_commission_date_subject"),
    )
    op.create_index("ix_wb_tariff_commission_date", "wb_tariff_commission", ["effective_date"])

    # ── Return ───────────────────────────────────────────────────────────
    op.create_table(
        "wb_tariff_return_daily",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("effective_date", sa.Date(), nullable=False),
        sa.Column("dt_next_delivery_dump_kgt", sa.Date(), nullable=True),
        sa.Column("dt_next_delivery_dump_srg", sa.Date(), nullable=True),
        sa.Column("dt_next_delivery_dump_sup", sa.Date(), nullable=True),
        sa.Column("warehouse_name", sa.String(length=255), nullable=False),
        sa.Column("delivery_dump_kgt_office_base", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("delivery_dump_kgt_office_liter", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("delivery_dump_kgt_return_expr", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("delivery_dump_srg_office_expr", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("delivery_dump_srg_return_expr", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("delivery_dump_sup_courier_base", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("delivery_dump_sup_courier_liter", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("delivery_dump_sup_office_base", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("delivery_dump_sup_office_liter", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("delivery_dump_sup_return_expr", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("effective_date", "warehouse_name", name="uq_wb_tariff_return_daily_date_wh"),
    )
    op.create_index("ix_wb_tariff_return_daily_date", "wb_tariff_return_daily", ["effective_date"])


def downgrade() -> None:
    op.drop_index("ix_wb_tariff_return_daily_date", table_name="wb_tariff_return_daily")
    op.drop_table("wb_tariff_return_daily")
    op.drop_index("ix_wb_tariff_commission_date", table_name="wb_tariff_commission")
    op.drop_table("wb_tariff_commission")
    op.drop_index("ix_wb_tariff_pallet_daily_date", table_name="wb_tariff_pallet_daily")
    op.drop_table("wb_tariff_pallet_daily")
    op.drop_index("ix_wb_tariff_box_daily_date", table_name="wb_tariff_box_daily")
    op.drop_table("wb_tariff_box_daily")
