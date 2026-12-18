from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("alter table bookings add column if not exists proposed_slot bigint references slots")


def downgrade():
    op.execute("alter table bookings drop column proposed_slot")
