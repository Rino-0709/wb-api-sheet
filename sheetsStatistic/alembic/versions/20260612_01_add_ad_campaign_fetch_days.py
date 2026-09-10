"""add successful advertising fetch days

Revision ID: 20260612_01
Revises: 20260530_01
Create Date: 2026-06-12
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20260612_01"
down_revision = "20260530_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ad_campaign_fetch_day",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("spreadsheet_id", sa.String(length=128), nullable=False),
        sa.Column("telegram_id", sa.BigInteger(), nullable=True),
        sa.Column("report_date", sa.Date(), nullable=False),
        sa.Column(
            "fetched_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "spreadsheet_id",
            "report_date",
            name="uq_ad_campaign_fetch_day_sheet_date",
        ),
    )
    op.create_index(
        "ix_ad_campaign_fetch_day_sheet_date",
        "ad_campaign_fetch_day",
        ["spreadsheet_id", "report_date"],
        unique=False,
    )
    op.create_index(
        op.f("ix_ad_campaign_fetch_day_spreadsheet_id"),
        "ad_campaign_fetch_day",
        ["spreadsheet_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_ad_campaign_fetch_day_telegram_id"),
        "ad_campaign_fetch_day",
        ["telegram_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_ad_campaign_fetch_day_report_date"),
        "ad_campaign_fetch_day",
        ["report_date"],
        unique=False,
    )

    # Existing ad rows prove that those days were fetched successfully.
    op.execute(
        """
        INSERT INTO ad_campaign_fetch_day (spreadsheet_id, telegram_id, report_date)
        SELECT spreadsheet_id, max(telegram_id), report_date
        FROM ad_campaign_daily
        GROUP BY spreadsheet_id, report_date
        ON CONFLICT (spreadsheet_id, report_date) DO NOTHING
        """
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_ad_campaign_fetch_day_report_date"),
        table_name="ad_campaign_fetch_day",
    )
    op.drop_index(
        op.f("ix_ad_campaign_fetch_day_telegram_id"),
        table_name="ad_campaign_fetch_day",
    )
    op.drop_index(
        op.f("ix_ad_campaign_fetch_day_spreadsheet_id"),
        table_name="ad_campaign_fetch_day",
    )
    op.drop_index(
        "ix_ad_campaign_fetch_day_sheet_date",
        table_name="ad_campaign_fetch_day",
    )
    op.drop_table("ad_campaign_fetch_day")
