"""trim unused finance detailed columns

Revision ID: 20260530_01
Revises: 20260518_02
Create Date: 2026-05-30
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20260530_01"
down_revision = "20260518_02"
branch_labels = None
depends_on = None


_DROP_COLUMNS = [
    "currency",
    "gi_id",
    "dlv_prc",
    "fix_tariff_date_from",
    "fix_tariff_date_to",
    "subject_name",
    "brand_name",
    "title",
    "tech_size",
    "sku",
    "office_name",
    "retail_price",
    "sale_percent",
    "commission_percent",
    "delivery_amount",
    "return_amount",
    "order_dt",
    "sale_dt",
    "shk_id",
    "gi_box_type_name",
    "product_discount_for_report",
    "seller_promo",
    "spp",
    "kvw_base",
    "kvw",
    "sup_rating_up",
    "is_kgvp_v2",
    "acquiring_percent",
    "payment_processing",
    "acquiring_bank",
    "ppvz_office_name",
    "ppvz_office_id",
    "ppvz_supplier_name",
    "ppvz_supplier_inn",
    "declaration_number",
    "bonus_type_name",
    "sticker_id",
    "country",
    "srv_dbs",
    "rebill_logistic_org",
    "bank_payment_sum",
    "order_id",
    "kiz",
    "is_b2b",
    "trbx_id",
    "order_uid",
    "srid",
    "installment_cofinancing_amount",
    "wibes_discount_percent",
    "payment_schedule",
    "delivery_method",
    "seller_promo_id",
    "seller_promo_discount",
    "loyalty_id",
    "loyalty_discount",
    "uuid_promocode",
    "sale_price_promocode_discount_prc",
    "article_substitution",
    "sale_price_affiliated_discount_prc",
    "agency_vat",
    "sale_price_wholesale_discount_prc",
]


def upgrade() -> None:
    op.drop_index("ix_finance_detailed_daily_order_uid", table_name="finance_detailed_daily")
    op.drop_index("ix_finance_detailed_daily_srid", table_name="finance_detailed_daily")
    for col_name in _DROP_COLUMNS:
        op.drop_column("finance_detailed_daily", col_name)


def downgrade() -> None:
    add_specs = [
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
        ("shk_id", sa.BigInteger(), "0"),
        ("gi_box_type_name", sa.String(255), "''"),
        ("product_discount_for_report", sa.Float(), "0"),
        ("seller_promo", sa.String(255), "''"),
        ("spp", sa.Float(), "0"),
        ("kvw_base", sa.Float(), "0"),
        ("kvw", sa.Float(), "0"),
        ("sup_rating_up", sa.Float(), "0"),
        ("is_kgvp_v2", sa.Float(), "0"),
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
        ("bank_payment_sum", sa.Float(), "0"),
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
    for col_name, col_type, server_default in add_specs:
        nullable = server_default is None
        op.add_column(
            "finance_detailed_daily",
            sa.Column(col_name, col_type, nullable=nullable, server_default=server_default),
        )
    op.create_index("ix_finance_detailed_daily_order_uid", "finance_detailed_daily", ["order_uid"])
    op.create_index("ix_finance_detailed_daily_srid", "finance_detailed_daily", ["srid"])
