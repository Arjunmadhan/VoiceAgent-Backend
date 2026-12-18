import os
from contextlib import contextmanager

from dotenv import load_dotenv
from fastapi import HTTPException
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

load_dotenv()
active_pool = None


@contextmanager
def database_pool():
    global active_pool
    pool = ConnectionPool(os.environ["DATABASE_URL"], open=False, kwargs={"row_factory": dict_row})
    try:
        pool.open(wait=True)
        active_pool = pool
        yield pool
    finally:
        active_pool = None
        pool.close()


def database_connection():
    if active_pool is None:
        raise RuntimeError("The database pool is not running.")
    return active_pool.connection()


def query(sql, params=(), one=False):
    with database_connection() as db:
        result = db.execute(sql, params)
        if result.description:
            return result.fetchone() if one else result.fetchall()


def found(row):
    if row is None:
        raise HTTPException(404, "Record not found or unavailable.")
    return row
