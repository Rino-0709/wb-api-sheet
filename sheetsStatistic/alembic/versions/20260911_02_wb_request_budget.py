"""Persist WB quotas and unfinished request pages."""
from alembic import op
import sqlalchemy as sa

revision = "20260911_02"
down_revision = "20260911_01"
branch_labels = None
depends_on = None


def upgrade():
    tables = sa.inspect(op.get_bind()).get_table_names()
    if "wb_request_budget" not in tables:
        op.create_table("wb_request_budget",
                        sa.Column("key", sa.String(64), primary_key=True),
                        sa.Column("next_allowed_at", sa.DateTime(timezone=True), nullable=False))
    if "wb_request_page" not in tables:
        op.create_table("wb_request_page",
                        sa.Column("scope", sa.String(200), primary_key=True),
                        sa.Column("key", sa.String(64), primary_key=True),
                        sa.Column("payload", sa.JSON(), nullable=False))


def downgrade():
    raise RuntimeError("Do not discard active WB quotas or unfinished pages automatically")
