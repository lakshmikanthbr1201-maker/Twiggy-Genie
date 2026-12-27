"""PostgreSQL integration fixtures scoped to a disposable schema."""

from contextlib import contextmanager
from functools import partial
import os
from secrets import token_urlsafe
from uuid import uuid4

from alembic import command
from alembic.config import Config
from dotenv import dotenv_values
from fastapi.testclient import TestClient
from pydantic import SecretStr
import pytest
from sqlalchemy.schema import CreateSchema, DropSchema

from backend.config import AuthSettings, PROJECT_ROOT, Settings, postgres_url
from backend.database import make_engine
from backend.main import create_app
from backend.seed_dataset import seed_catalog


@pytest.fixture(scope="session")
def test_db_settings():
    dotenv = dotenv_values(PROJECT_ROOT / ".env")
    test_url = os.environ.get("TEST_DATABASE_URL", dotenv.get("TEST_DATABASE_URL"))
    if not test_url:
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL integration tests.")
    url = postgres_url(SecretStr(test_url))
    app_url = os.environ.get("DATABASE_URL", dotenv.get("DATABASE_URL"))
    if app_url:
        app = postgres_url(SecretStr(app_url))
        # Keep a separate database even if the same local server hosts both.
        if (app.host, app.port or 5432, app.database) == (url.host, url.port or 5432, url.database):
            pytest.fail("TEST_DATABASE_URL must target a different database than DATABASE_URL.")
    return Settings(database_url=SecretStr(test_url)), url


@contextmanager
def temporary_schema(url):
    schema = f"twiggy_test_{uuid4().hex}"
    admin = make_engine(url)
    isolated = make_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    created = False
    try:
        with admin.begin() as connection:
            connection.execute(CreateSchema(schema))
        created = True
        yield isolated
    finally:
        isolated.dispose()
        try:
            if created:
                with admin.begin() as connection:
                    connection.execute(DropSchema(schema, cascade=True))
        finally:
            admin.dispose()


def upgrade_schema(engine, revision):
    migration = Config(str(PROJECT_ROOT / "alembic.ini"))
    with engine.connect() as connection:
        migration.attributes["connection"] = connection
        command.upgrade(migration, revision)


@pytest.fixture(scope="session")
def engine(test_db_settings):
    _, url = test_db_settings
    with temporary_schema(url) as isolated:
        upgrade_schema(isolated, "head")
        yield isolated


@pytest.fixture
def legacy_engine(test_db_settings):
    _, url = test_db_settings
    with temporary_schema(url) as isolated:
        upgrade_schema(isolated, "0001_commerce_foundation")
        yield isolated, partial(upgrade_schema, isolated, "head")


@pytest.fixture(scope="session")
def seeded(engine, test_db_settings):
    settings, _ = test_db_settings
    return seed_catalog(engine, settings.seed_data_dir)


@pytest.fixture(scope="session")
def client(engine, seeded):
    with TestClient(create_app(engine)) as test_client:
        yield test_client


@pytest.fixture(scope="module")
def auth_settings():
    return AuthSettings(jwt_secret=SecretStr(token_urlsafe(48)), jwt_access_token_minutes=7)


@pytest.fixture(scope="module")
def auth_client(engine, auth_settings):
    with TestClient(create_app(engine, auth_settings=auth_settings)) as test_client:
        yield test_client
