from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""create table conversations (
        id bigserial primary key,
        customer text not null references accounts(phone),
        title text not null default 'New chat',
        pinned boolean not null default false,
        legacy boolean not null default false,
        updated_at timestamptz not null default now()
    )""")
    op.execute("create unique index conversations_legacy_idx on conversations(customer) where legacy")
    op.execute("create index conversations_customer_idx on conversations(customer, pinned desc, updated_at desc)")
    op.execute("alter table messages add column conversation_id bigint references conversations(id) on delete cascade")
    op.execute("""insert into conversations(customer,title,legacy)
                  select distinct customer,'Previous conversation',true from messages""")
    op.execute("""update messages m set conversation_id=c.id from conversations c
                  where c.customer=m.customer and c.legacy""")
    op.execute("create index messages_conversation_idx on messages(conversation_id, id desc)")


def downgrade():
    op.execute("alter table messages drop column conversation_id")
    op.execute("drop table conversations")
