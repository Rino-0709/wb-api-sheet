"""Per-cabinet daily digest preferences and durable delivery checkpoint."""
from alembic import op
import sqlalchemy as sa

revision = '20260917_01'
down_revision = '20260911_02'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('cabinet_daily_digest',
        sa.Column('cabinet_id', sa.Integer(), sa.ForeignKey('user_sheets.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('enabled', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('last_report_date', sa.Date(), nullable=True),
        sa.Column('retry_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('attempts', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('last_error', sa.String(100), nullable=True))
    # First rollout starts at the next 10:00, not an unsolicited evening catch-up.
    op.execute("""INSERT INTO cabinet_daily_digest (cabinet_id, last_report_date)
        SELECT id, (now() AT TIME ZONE 'Europe/Moscow')::date -
            CASE WHEN EXTRACT(HOUR FROM now() AT TIME ZONE 'Europe/Moscow') >= 10
                 THEN 1 ELSE 2 END
        FROM user_sheets""")
    # Existing installations use a restricted client-bot role.
    op.execute("""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname='wb_bot_client') THEN
            GRANT SELECT, INSERT, UPDATE ON cabinet_daily_digest TO wb_bot_client;
        END IF;
    END $$""")


def downgrade():
    op.drop_table('cabinet_daily_digest')
