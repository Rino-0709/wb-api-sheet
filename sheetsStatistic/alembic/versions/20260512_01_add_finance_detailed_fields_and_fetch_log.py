"""add finance detailed fields and fetch log table

Revision ID: 20260512_01
Revises: 20260424_03
Create Date: 2026-05-12
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20260512_01"
down_revision = "20260424_03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── 1. Extend finance_detailed_daily with missing columns ─────────────────
    new_columns = [
        ("report_id", sa.BigInteger(), "0"),
        ("date_from", sa.Date(), None),
        ("date_to", sa.Date(), None),
        ("create_date", sa.Date(), None),
        ("currency", sa.String(8), "''"),
        ("gi_id", sa.BigInteger(), "0"),
        ("dlv_prc", sa.Float(), "0"),
        ("fix_tariff_date_from", sa.Date(), None),
        ("fix_tariff_date_to", sa.Date(), None),
        ("subject_name", sa.String(255), "''"),
        ("brand_name", sa.String(255), "''"),
        ("title", sa.String(512), "''"),
        ("tech_size", sa.String(128), "''"),
        ("sku", sa.String(255), "''"),
        ("office_name", sa.String(255), "''"),
        ("retail_price", sa.Float(), "0"),
        ("sale_percent", sa.Float(), "0"),
        ("commission_percent", sa.Float(), "0"),
        ("delivery_amount", sa.Integer(), "0"),
        ("return_amount", sa.Integer(), "0"),
        ("order_dt", sa.DateTime(timezone=True), None),
        ("sale_dt", sa.DateTime(timezone=True), None),
        ("rr_date", sa.Date(), None),
        ("shk_id", sa.BigInteger(), "0"),
        ("gi_box_type_name", sa.String(255), "''"),
        ("product_discount_for_report", sa.Float(), "0"),
        ("seller_promo", sa.String(255), "''"),
        ("spp", sa.Float(), "0"),
        ("kvw_base", sa.Float(), "0"),
        ("kvw", sa.Float(), "0"),
        ("sup_rating_up", sa.Float(), "0"),
        ("is_kgvp_v2", sa.Float(), "0"),
        ("ppvz_sales_commission", sa.Float(), "0"),
        ("acquiring_fee", sa.Float(), "0"),
        ("acquiring_percent", sa.Float(), "0"),
        ("payment_processing", sa.String(128), "''"),
        ("acquiring_bank", sa.String(255), "''"),
        ("ppvz_office_name", sa.String(255), "''"),
        ("ppvz_office_id", sa.Integer(), "0"),
        ("ppvz_supplier_name", sa.String(255), "''"),
        ("ppvz_supplier_inn", sa.String(64), "''"),
        ("declaration_number", sa.String(255), "''"),
        ("bonus_type_name", sa.String(255), "''"),
        ("sticker_id", sa.String(255), "''"),
        ("country", sa.String(64), "''"),
        ("srv_dbs", sa.Boolean(), "false"),
        ("rebill_logistic_org", sa.String(255), "''"),
        ("order_id", sa.BigInteger(), "0"),
        ("kiz", sa.Text(), "''"),
        ("is_b2b", sa.Boolean(), "false"),
        ("trbx_id", sa.String(255), "''"),
        ("order_uid", sa.String(255), "''"),
        ("srid", sa.String(255), "''"),
        ("installment_cofinancing_amount", sa.Float(), "0"),
        ("wibes_discount_percent", sa.Float(), "0"),
        ("payment_schedule", sa.String(255), "''"),
        ("delivery_method", sa.String(255), "''"),
        ("seller_promo_id", sa.BigInteger(), "0"),
        ("seller_promo_discount", sa.Float(), "0"),
        ("loyalty_id", sa.BigInteger(), "0"),
        ("loyalty_discount", sa.Float(), "0"),
        ("uuid_promocode", sa.String(128), "''"),
        ("sale_price_promocode_discount_prc", sa.Float(), "0"),
        ("article_substitution", sa.String(255), "''"),
        ("sale_price_affiliated_discount_prc", sa.Float(), "0"),
        ("agency_vat", sa.Float(), "0"),
        ("sale_price_wholesale_discount_prc", sa.Float(), "0"),
    ]

    for col_name, col_type, server_default in new_columns:
        nullable = server_default is None
        op.add_column(
            "finance_detailed_daily",
            sa.Column(
                col_name,
                col_type,
                nullable=nullable,
                server_default=server_default,
            ),
        )

    op.create_index(
        "ix_finance_detailed_daily_sheet_rr_date",
        "finance_detailed_daily",
        ["spreadsheet_id", "rr_date"],
    )
    op.create_index(
        "ix_finance_detailed_daily_order_uid",
        "finance_detailed_daily",
        ["order_uid"],
    )
    op.create_index(
        "ix_finance_detailed_daily_srid",
        "finance_detailed_daily",
        ["srid"],
    )

    # ── 2. Create finance_fetch_log ───────────────────────────────────────────
    op.create_table(
        "finance_fetch_log",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("spreadsheet_id", sa.String(128), nullable=False),
        sa.Column("telegram_id", sa.BigInteger(), nullable=True),
        sa.Column("request_kind", sa.String(32), nullable=False, server_default="initial"),
        sa.Column("date_from", sa.Date(), nullable=True),
        sa.Column("date_to", sa.Date(), nullable=True),
        sa.Column("rrd_id_from", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("rrd_id_to", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("pages", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rows_written", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("retry_after_seconds", sa.Float(), nullable=True),
        sa.Column("status", sa.String(32), nullable=False, server_default="started"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_finance_fetch_log_sheet_started",
        "finance_fetch_log",
        ["spreadsheet_id", "started_at"],
    )
    op.create_index(
        "ix_finance_fetch_log_sheet_status_started",
        "finance_fetch_log",
        ["spreadsheet_id", "status", "started_at"],
    )


def downgrade() -> None:
    op.drop_table("finance_fetch_log")
    op.drop_index("ix_finance_detailed_daily_srid", table_name="finance_detailed_daily")
    op.drop_index("ix_finance_detailed_daily_order_uid", table_name="finance_detailed_daily")
    op.drop_index("ix_finance_detailed_daily_sheet_rr_date", table_name="finance_detailed_daily")

    columns_to_drop = [
        "report_id", "date_from", "date_to", "create_date", "currency",
        "gi_id", "dlv_prc", "fix_tariff_date_from", "fix_tariff_date_to",
        "subject_name", "brand_name", "title", "tech_size", "sku",
        "office_name", "retail_price", "sale_percent", "commission_percent",
        "delivery_amount", "return_amount", "order_dt", "sale_dt", "rr_date",
        "shk_id", "gi_box_type_name", "product_discount_for_report",
        "seller_promo", "spp", "kvw_base", "kvw", "sup_rating_up", "is_kgvp_v2",
        "ppvz_sales_commission", "acquiring_fee", "acquiring_percent",
        "payment_processing", "acquiring_bank", "ppvz_office_name",
        "ppvz_office_id", "ppvz_supplier_name", "ppvz_supplier_inn",
        "declaration_number", "bonus_type_name", "sticker_id", "country",
        "srv_dbs", "rebill_logistic_org", "order_id", "kiz", "is_b2b",
        "trbx_id", "order_uid", "srid",
        "installment_cofinancing_amount", "wibes_discount_percent",
        "payment_schedule", "delivery_method", "seller_promo_id",
        "seller_promo_discount", "loyalty_id", "loyalty_discount",
        "uuid_promocode", "sale_price_promocode_discount_prc",
        "article_substitution", "sale_price_affiliated_discount_prc",
        "agency_vat", "sale_price_wholesale_discount_prc",
    ]
    for col_name in columns_to_drop:
        op.drop_column("finance_detailed_daily", col_name)
