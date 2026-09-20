"""One WB seller connection across all customers; never auto-merge existing data."""
from alembic import op
import sqlalchemy as sa

revision = "20260920_01"
down_revision = "20260917_01"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    # Block concurrent writes between the duplicate check and constraint creation.
    # Run during a maintenance window; fail rather than wait indefinitely.
    bind.execute(sa.text("SET LOCAL lock_timeout = '10s'"))
    bind.execute(sa.text("LOCK TABLE user_sheets IN SHARE ROW EXCLUSIVE MODE"))
    duplicates = bind.execute(sa.text("""
        SELECT count(*) FROM (
            SELECT seller_sid FROM user_sheets
            WHERE seller_sid IS NOT NULL
            GROUP BY seller_sid HAVING count(*) > 1
        ) AS duplicates
    """)).scalar_one()
    if duplicates:
        raise RuntimeError(
            "Cannot enforce unique WB seller: existing duplicate seller_sid groups "
            f"({duplicates}). Resolve ownership manually; no rows were changed."
        )
    constraints = sa.inspect(bind).get_unique_constraints("user_sheets")
    if not any(c["column_names"] == ["seller_sid"] for c in constraints):
        op.create_unique_constraint("uq_cabinet_seller", "user_sheets", ["seller_sid"])


def downgrade():
    op.drop_constraint("uq_cabinet_seller", "user_sheets", type_="unique")
