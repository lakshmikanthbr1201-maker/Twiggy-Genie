"""Alembic environment for PostgreSQL migrations."""

from alembic import context

from backend.config import Settings, postgres_url
from backend.database import make_engine
from backend.models import Base


def run_with_connection(connection):
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations():
    if context.is_offline_mode():
        context.configure(dialect_name="postgresql", target_metadata=Base.metadata, literal_binds=True)
        with context.begin_transaction():
            context.run_migrations()
        return

    connection = context.config.attributes.get("connection")
    if connection is not None:
        run_with_connection(connection)
        return

    engine = make_engine(postgres_url(Settings().database_url))
    try:
        with engine.connect() as connection:
            run_with_connection(connection)
    finally:
        engine.dispose()


run_migrations()
