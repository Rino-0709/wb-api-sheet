"""Separate seller cabinets from their Telegram owner."""
from alembic import op
import sqlalchemy as sa

revision = "20260911_01"
down_revision = "20260612_01"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    # Startup create_all may already have created the new schema on a fresh DB.
    columns = {c["name"] for c in inspector.get_columns("user_sheets")}
    for name, type_ in (
        ("cabinet_name", sa.String(100)), ("seller_sid", sa.String(128)),
        ("client_id", sa.Integer()), ("link_available_at", sa.DateTime(timezone=True)),
    ):
        if name not in columns:
            op.add_column("user_sheets", sa.Column(name, type_, nullable=True))
    for constraint in inspector.get_unique_constraints("user_sheets"):
        if constraint["column_names"] == ["telegram_id"]:
            op.drop_constraint(constraint["name"], "user_sheets", type_="unique")
    for index in inspector.get_indexes("user_sheets"):
        if index["column_names"] == ["telegram_id"] and index["unique"] and not index.get("duplicates_constraint"):
            op.drop_index(index["name"], table_name="user_sheets")
            op.create_index(index["name"], "user_sheets", ["telegram_id"])
    constraints = sa.inspect(bind).get_unique_constraints("user_sheets")
    if not any(c["column_names"] == ["telegram_id", "seller_sid"] for c in constraints):
        op.create_unique_constraint("uq_cabinet_owner_seller", "user_sheets", ["telegram_id", "seller_sid"])
    if not any(c["column_names"] == ["client_id"] for c in constraints):
        op.create_unique_constraint("uq_cabinet_client", "user_sheets", ["client_id"])
    if not any(f["constrained_columns"] == ["client_id"] for f in sa.inspect(bind).get_foreign_keys("user_sheets")):
        op.create_foreign_key("fk_cabinet_client", "user_sheets", "client_account", ["client_id"], ["id"])
    if "cabinet_notification" not in inspector.get_table_names():
        op.create_table(
            "cabinet_notification",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("cabinet_id", sa.Integer(), nullable=False, unique=True),
            sa.Column("user_id", sa.BigInteger(), nullable=False),
            sa.Column("cabinet_name", sa.String(100), nullable=False),
            sa.Column("sheet_url", sa.Text(), nullable=False),
            sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("sent_at", sa.DateTime(timezone=True)),
            sa.Column("attempts", sa.Integer(), nullable=False),
            sa.Column("delivery_error", sa.Text()),
        )
        op.create_index("ix_cabinet_notification_due_at", "cabinet_notification", ["due_at"])


def downgrade():
    raise RuntimeError("Cabinet downgrade requires an explicit data migration; no data is deleted automatically.")
