from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""alter table accounts
                  add column full_name text,
                  add column email text,
                  add column password_hash text""")


def downgrade():
    op.execute("alter table accounts drop column password_hash, drop column email, drop column full_name")
