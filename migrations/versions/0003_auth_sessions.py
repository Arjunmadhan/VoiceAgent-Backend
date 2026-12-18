from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    op.execute('''

        create table auth_sessions (
            token_digest text primary key,
            phone text not null references accounts(phone) on delete cascade,
            expires_at timestamptz not null
        )
    
''')

    op.execute("create index auth_sessions_expiry on auth_sessions(expires_at)")
    op.execute("""create table otp_throttles (
        phone text not null,
        action text not null,
        window_started_at timestamptz not null,
        attempts integer not null,
        primary key(phone, action)
    )""")


def downgrade():
    op.execute("drop table otp_throttles, auth_sessions")
