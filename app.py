import os
from contextlib import asynccontextmanager
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from doorline.config import AuthSettings
from doorline.database import database_pool, query
from doorline.routes import admin, auth, enquiries, listings, viewings, voice
from doorline.services.assistant import mount


@asynccontextmanager
async def lifespan(app):
    AuthSettings.from_environment().validate()
    with database_pool() as pool:
        with pool.connection() as db:
            config = Config(str(Path(__file__).with_name("alembic.ini")))
            expected = set(ScriptDirectory.from_config(config).get_heads())
            version_table = db.execute("select to_regclass('alembic_version') as name").fetchone()
            current = set()
            if version_table["name"]:
                current = {row["version_num"] for row in db.execute("select version_num from alembic_version")}
            if current != expected:
                raise RuntimeError("The database needs migrations. Run alembic upgrade head.")
        yield


app = FastAPI(title="Doorline", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=[os.getenv("FRONTEND_ORIGIN", "http://localhost:3000")],
                   allow_methods=["*"], allow_headers=["Authorization", "Content-Type"])

for router in (auth.router, listings.router, viewings.router, enquiries.router, admin.router, voice.router):
    app.include_router(router)

mount(app, auth.customer, query, listings.available_slots)
