"""Shared pytest fixtures for the backend test suite.

Environment variables must be set *before* app.database is first imported,
because it builds its engine/sessionmaker at module import time. This file
is pytest's first import for every test run, so it is the right place to
do that.

A disposable PostgreSQL instance is required (not SQLite) because the
schema uses Postgres-native JSONB and enum types; point
REPOMIND_DATABASE_URL at a throwaway database before running this suite,
e.g. a `postgres:16-alpine` container. See README.md "Running tests".
"""
import os

os.environ.setdefault(
    "REPOMIND_DATABASE_URL",
    "postgresql+psycopg://repomind:repomind@localhost:55432/repomind_test",
)
os.environ.setdefault("REPOMIND_WORKSPACE_ROOT", "/tmp/repomind-test-workspaces")
os.environ.setdefault("REPOMIND_LOG_LEVEL", "WARNING")

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import app.models  # noqa: E402,F401 - ensure all models are registered on Base.metadata
from app.core.config import get_settings  # noqa: E402
from app.database import Base, get_db  # noqa: E402
from app.main import app as fastapi_app  # noqa: E402

_BACKEND_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session")
def settings():
    return get_settings()


@pytest.fixture(scope="session")
def engine(settings):
    """Builds the schema by running the *real* Alembic migrations, not
    Base.metadata.create_all(). create_all() derives DDL (e.g. Postgres
    enum labels) straight from the current model definitions, which can
    silently diverge from what the migration actually creates — exactly
    the gap that let a model/migration enum-label mismatch slip past this
    suite until it was caught by docker-compose end-to-end testing.

    The schema is reset by dropping and recreating the whole `public`
    schema rather than Base.metadata.drop_all(): drop_all() only drops
    tables known to the current models and leaves Alembic's own
    `alembic_version` row in place, so a second test run against the same
    persistent test database sees a stamped version with no tables and
    `upgrade("head")` silently no-ops instead of recreating them.
    """
    engine = create_engine(settings.database_url, future=True)
    with engine.begin() as connection:
        connection.execute(text("DROP SCHEMA public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))

    alembic_cfg = Config(str(_BACKEND_ROOT / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(_BACKEND_ROOT / "alembic"))
    command.upgrade(alembic_cfg, "head")

    yield engine
    engine.dispose()


@pytest.fixture()
def db_session(engine):
    """A session bound to a connection-level transaction that is always
    rolled back at teardown, giving each test a clean, isolated database
    state without needing to truncate tables between tests.

    `join_transaction_mode="create_savepoint"` lets application code call
    db.commit()/db.rollback() freely (the ingestion pipeline commits after
    every stage) while keeping the outer transaction open for rollback.
    """
    connection = engine.connect()
    outer_transaction = connection.begin()
    session = sessionmaker(bind=connection, future=True, join_transaction_mode="create_savepoint")()
    try:
        yield session
    finally:
        session.close()
        outer_transaction.rollback()
        connection.close()


@pytest.fixture()
def tmp_workspace_root(tmp_path, monkeypatch, settings):
    root = tmp_path / "workspaces"
    monkeypatch.setattr(settings, "workspace_root", root)
    return root


@pytest.fixture()
def client(db_session):
    def _override_get_db():
        yield db_session

    fastapi_app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(fastapi_app) as test_client:
            yield test_client
    finally:
        fastapi_app.dependency_overrides.clear()
