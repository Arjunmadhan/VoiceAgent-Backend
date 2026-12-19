from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

BASE_FIELDS = ("title", "description", "amenities", "facing")
SEARCH_FIELDS = (
    "city", "locality", "aliases", "market", "property_type", "home_style",
    "apartment_name", "bhk", "floors", "lift_available", "parking", "furnishing", "plot_use",
)


def replace_search_text(fields):
    expression = " || ' ' || ".join(f"coalesce(details->>'{field}', '')" for field in fields)
    op.execute("drop index listings_search_terms_idx")
    op.execute("alter table listings drop column search_text")
    op.execute(f"alter table listings add column search_text text generated always as ({expression}) stored")
    op.execute("""create index listings_search_terms_idx on listings using gin
                  (to_tsvector('simple', search_text)) where published""")


def upgrade():
    replace_search_text(BASE_FIELDS + SEARCH_FIELDS)


def downgrade():
    replace_search_text(BASE_FIELDS)
