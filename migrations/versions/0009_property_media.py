from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""create table property_media (
        id uuid primary key,
        listing_id bigint not null references listings(id) on delete cascade,
        content_type text not null,
        filename text not null,
        content bytea not null
    )""")
    op.execute("create index property_media_listing_idx on property_media(listing_id)")


def downgrade():
    op.execute("drop table property_media")
