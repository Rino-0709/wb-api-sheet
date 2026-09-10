"""add nm_cost_history table

Revision ID: 20260515_01
Revises: 20260512_01
Create Date: 2026-05-15
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20260515_01"
down_revision = "20260512_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "nm_cost_history",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("spreadsheet_id", sa.String(length=128), nullable=False),
        sa.Column("telegram_id", sa.BigInteger(), nullable=True),
        sa.Column("nm_id", sa.BigInteger(), nullable=False),
        sa.Column("effective_date", sa.Date(), nullable=False),
        sa.Column("cost", sa.Float(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint(
            "spreadsheet_id", "nm_id", "effective_date",
            name="uq_nm_cost_history_sheet_nm_date",
        ),
    )
    op.create_index("ix_nm_cost_history_telegram_id", "nm_cost_history", ["telegram_id"])
    op.create_index("ix_nm_cost_history_sheet", "nm_cost_history", ["spreadsheet_id"])
    op.create_index(
        "ix_nm_cost_history_sheet_nm", "nm_cost_history", ["spreadsheet_id", "nm_id"]
    )
    op.create_index(
        "ix_nm_cost_history_sheet_nm_date",
        "nm_cost_history",
        ["spreadsheet_id", "nm_id", "effective_date"],
    )


def downgrade() -> None:
    op.drop_index("ix_nm_cost_history_sheet_nm_date", table_name="nm_cost_history")
    op.drop_index("ix_nm_cost_history_sheet_nm", table_name="nm_cost_history")
    op.drop_index("ix_nm_cost_history_sheet", table_name="nm_cost_history")
    op.drop_index("ix_nm_cost_history_telegram_id", table_name="nm_cost_history")
    op.drop_table("nm_cost_history")
