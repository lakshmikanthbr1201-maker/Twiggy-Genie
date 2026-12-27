"""Run migrations and seed only inside an explicitly configured test database."""

from contextlib import contextmanager
import os
from uuid import uuid4

from alembic import command
from alembic.config import Config
from dotenv import dotenv_values
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.schema import CreateSchema, DropSchema

from backend.config import PROJECT_ROOT, Settings, postgres_url
from backend.database import make_engine
from backend.seed_dataset import seed_catalog


def evaluation_settings():
    dotenv = dotenv_values(PROJECT_ROOT / ".env")
    test_value = os.environ.get("TEST_DATABASE_URL", dotenv.get("TEST_DATABASE_URL"))
    if not test_value:
        raise ValueError("Set TEST_DATABASE_URL to a separate PostgreSQL test database.")
    test_url = postgres_url(SecretStr(test_value))
    development = os.environ.get("DATABASE_URL", dotenv.get("DATABASE_URL"))
    if development and test_url.database == postgres_url(SecretStr(development)).database:
        raise ValueError("Use a test database with a different name from DATABASE_URL.")
    return Settings(database_url=SecretStr(test_value)), test_url


@contextmanager
def isolated_catalog(url, data_dir):
    schema = f"twiggy_eval_{uuid4().hex}"
    admin = make_engine(url)
    engine = make_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    created = False
    try:
        with admin.begin() as connection:
            connection.execute(CreateSchema(schema))
        created = True
        config = Config(str(PROJECT_ROOT / "alembic.ini"))
        with engine.connect() as connection:
            identity = connection.execute(select(func.current_database(), func.current_schema())).one()
            if tuple(identity) != (url.database, schema):
                raise RuntimeError("The evaluation connection is outside its isolated schema.")
            connection.rollback()
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        seed_catalog(engine, data_dir)
        yield engine
    finally:
        engine.dispose()
        try:
            if created:
                with admin.begin() as connection:
                    connection.execute(DropSchema(schema, cascade=True))
        finally:
            admin.dispose()
