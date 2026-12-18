from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("create extension if not exists vector")
    op.execute("""alter table listings add column search_text text generated always as (
        coalesce(details->>'title', '') || ' ' ||
        coalesce(details->>'description', '') || ' ' ||
        coalesce(details->>'amenities', '') || ' ' ||
        coalesce(details->>'facing', '')
    ) stored""")
    op.execute("""create index listings_search_terms_idx on listings using gin
                  (to_tsvector('simple', search_text)) where published""")
    op.execute("""create table listing_embeddings (
        listing_id bigint primary key references listings(id) on delete cascade,
        model text not null,
        source_text text not null,
        embedding vector(768) not null
    )""")


def downgrade():
    op.execute("drop table listing_embeddings")
    op.execute("drop index listings_search_terms_idx")
    op.execute("alter table listings drop column search_text")
