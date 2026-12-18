import os

import psycopg
from alembic import context
from dotenv import load_dotenv
from sqlalchemy import create_engine, pool

load_dotenv()


def run_migrations():
    database_url = os.environ["DATABASE_URL"]
    if context.is_offline_mode():
        context.configure(url="postgresql+psycopg://", literal_binds=True)
        with context.begin_transaction():
            context.run_migrations()
        return

    engine = create_engine("postgresql+psycopg://", creator=lambda: psycopg.connect(database_url),
                           poolclass=pool.NullPool)
    try:
        with engine.connect() as connection:
            context.configure(connection=connection)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


run_migrations()
