"""drop legacy rnp_sku_payload_cache

The legacy 'РНП по SKU' constructor cached its full output payload
per (spreadsheet × vendor_code × period) so the next selector switch
could rerender from the cache instantly. The new constructor
(`services/sheets/rnp_sku_builder.py`) talks to PostgreSQL directly
and renders in <1 s on a fresh DB query, so the cache is no longer
needed. Drop the table — it can be recreated later with the new
metric schema if performance ever demands.

Revision ID: 20260517_02
Revises: 20260517_01
Create Date: 2026-05-17
"""

from __future__ import annotations

from alembic import op


revision = "20260517_02"
down_revision = "20260517_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table("rnp_sku_payload_cache")


def downgrade() -> None:
    # Recreating the legacy table is intentionally not supported — the
    # cache schema would need to match the new metric layout, which
    # this migration does not own.
    raise NotImplementedError(
        "downgrade not implemented; recreate rnp_sku_payload_cache manually"
    )
