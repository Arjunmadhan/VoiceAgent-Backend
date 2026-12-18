from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("alter table messages add column listing_results bigint[]")
    op.execute("""create index messages_listing_context_idx on messages(customer, id desc)
                  where listing_results is not null or listing is not null""")


def downgrade():
    op.execute("drop index messages_listing_context_idx")
    op.execute("alter table messages drop column listing_results")
