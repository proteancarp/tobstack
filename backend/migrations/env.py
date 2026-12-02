"""Alembic environment. Runs as lab_migrator using DB_URL_MIGRATOR only."""
import os

from alembic import context
from sqlalchemy import create_engine, pool


def _url() -> str:
    url = os.environ.get("DB_URL_MIGRATOR")
    if not url:
        raise RuntimeError("DB_URL_MIGRATOR is required to run migrations")
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


# The version table lives in `app` because lab_migrator cannot create objects in `public`.
VERSION_SCHEMA = "app"


def run_migrations_offline() -> None:
    context.configure(url=_url(), literal_binds=True, version_table_schema=VERSION_SCHEMA)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, version_table_schema=VERSION_SCHEMA)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
