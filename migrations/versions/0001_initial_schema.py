from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA = """create table if not exists accounts (
 phone text primary key, role text not null check (role in ('customer','owner','admin'))
);
create table if not exists listings (
 id bigserial primary key, owner text not null references accounts, details jsonb not null,
 published boolean not null default true
);
create table if not exists views (
 listing bigint references listings, customer text references accounts, primary key(listing, customer)
);
create table if not exists slots (
 id bigserial primary key, listing bigint not null references listings, starts_at timestamptz not null,
 unique(listing, starts_at)
);
create table if not exists bookings (
 id bigserial primary key, slot bigint not null references slots, customer text not null references accounts,
 status text not null default 'pending' check (status in ('pending','confirmed','declined','cancelled')),
 unique(slot, customer)
);
create unique index if not exists single_confirmed_booking on bookings(slot) where status='confirmed';
create table if not exists enquiries (
 id bigserial primary key, listing bigint references listings, customer text references accounts,
 question text not null, resolved boolean not null default false, unique(listing,customer,question)
);
create table if not exists content (
 id bigserial primary key, kind text not null check (kind in ('prompt','faq')), title text not null,
 body text not null, actor text not null references accounts, created timestamptz default now()
);
create table if not exists active_content (
 kind text not null, title text not null, version bigint not null references content,
 primary key(kind,title)
);
create table if not exists messages (
 id bigserial primary key, customer text not null references accounts, turn uuid not null,
 role text not null, body text not null, listing bigint references listings
);
create table if not exists usage (
 id bigserial primary key, turn uuid not null, service text not null, model text not null,
 provider_id text, input_tokens bigint, cached_tokens bigint, output_tokens bigint,
 units numeric, estimate_inr numeric, rate_version text, created timestamptz default now(),
 unique(service, model, provider_id)
);"""


def upgrade():
    for statement in SCHEMA.split(";"):
        if statement.strip():
            op.execute(statement)


def downgrade():
    op.execute("drop table usage, messages, active_content, content, enquiries, bookings, slots, views, listings, accounts")
