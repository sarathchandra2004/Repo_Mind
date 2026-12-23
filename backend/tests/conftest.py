"""Shared pytest fixtures for the backend test suite.

Environment variables must be set *before* app.database is first imported,
because it builds its engine/sessionmaker at module import time. This file
is pytest's first import for every test run, so it is the right place to
do that.

A disposable PostgreSQL instance is required (not SQLite) because the
schema uses Postgres-native JSONB and enum types; point
REPOMIND_TEST_DATABASE_URL at a throwaway database before running this
suite, e.g. a `postgres:16-alpine` container. See README.md "Running
tests".

Tests intentionally read a *separate* variable, `REPOMIND_TEST_DATABASE_URL`
— never the application's own `REPOMIND_DATABASE_URL` — and then force
`REPOMIND_DATABASE_URL` in this process's environment to that value. This
is a deliberate change from the previous `os.environ.setdefault(
"REPOMIND_DATABASE_URL", ...)` approach: that pattern only applied a test
default when the variable was *unset*, so when pytest was run inside the
`api`/`worker` containers — which always have `REPOMIND_DATABASE_URL`
pre-set by Compose to the production database — the test suite silently
inherited and then ran its schema-dropping fixture against production.
That is exactly what wiped the production database on 2026-12-20/21 (see
docs/DATABASE_DATA_LOSS_INVESTIGATION_REPORT.md). Using a distinctly-named
variable for tests, and unconditionally overwriting
`REPOMIND_DATABASE_URL` from it rather than deferring to whatever the
ambient environment already contains, means the test process can never
inherit production credentials no matter where pytest is invoked from.
"""
import os

_TEST_DATABASE_URL = os.environ.setdefault(
    "REPOMIND_TEST_DATABASE_URL",
    "postgresql+psycopg://repomind:repomind@localhost:55432/repomind_test",
)
# Force, not setdefault: the test suite must never inherit whatever
# REPOMIND_DATABASE_URL the ambient environment (e.g. a production
# container) already has set.
os.environ["REPOMIND_DATABASE_URL"] = _TEST_DATABASE_URL
os.environ.setdefault("REPOMIND_WORKSPACE_ROOT", "/tmp/repomind-test-workspaces")
os.environ.setdefault("REPOMIND_LOG_LEVEL", "WARNING")

from pathlib import Path  # noqa: E402
from urllib.parse import urlparse  # noqa: E402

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


# The production `db` Compose service is always reachable under one of
# these names/ports, from inside the Compose network or via its published
# host port — any of them is an unsafe target for the schema-dropping
# fixture below, regardless of which one `REPOMIND_TEST_DATABASE_URL`
# happens to resolve to.
_UNSAFE_PRODUCTION_HOSTS = frozenset({"db", "repo_mind-db-1", "repo_mind_db_1"})
_UNSAFE_PRODUCTION_PORT = 5432


def _refuse_if_not_a_disposable_test_database(database_url: str) -> None:
    """Hard-refuse to run the schema-dropping `engine` fixture against
    anything that isn't unambiguously a disposable test database.

    This is defense-in-depth on top of reading a dedicated
    `REPOMIND_TEST_DATABASE_URL` variable (see module docstring): even if
    that variable is ever misconfigured to point at something production-
    shaped, this check still refuses to run. That is exactly the failure
    mode that wiped the production database on 2026-12-20/21 — see
    docs/DATABASE_DATA_LOSS_INVESTIGATION_REPORT.md.
    """
    parsed = urlparse(database_url)
    host = parsed.hostname or ""
    port = parsed.port
    db_name = (parsed.path or "").lstrip("/")

    reasons = []
    if host in _UNSAFE_PRODUCTION_HOSTS:
        reasons.append(f"host {host!r} is the production Compose `db` service")
    if port == _UNSAFE_PRODUCTION_PORT:
        reasons.append(f"port {port} is the production database's published port")
    if not db_name.endswith("_test"):
        reasons.append(f"database name {db_name!r} does not end in '_test'")

    if reasons:
        raise RuntimeError(
            "Refusing to run the test suite's schema-dropping `engine` fixture "
            f"against REPOMIND_DATABASE_URL host={host!r} port={port!r} "
            f"db={db_name!r}: {'; '.join(reasons)}. This fixture runs `DROP "
            "SCHEMA public CASCADE` at the start of every test session. Point "
            "REPOMIND_TEST_DATABASE_URL at a disposable database — host not "
            "`db`, port not 5432, name ending in `_test` — before running "
            "pytest. See README.md 'Running Tests' for the correct "
            "`repomind-test-db` setup (port 55432, db=repomind_test). Never "
            "run pytest inside the api/worker containers — they have "
            "REPOMIND_DATABASE_URL pre-set to the production database."
        )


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
    _refuse_if_not_a_disposable_test_database(settings.database_url)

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
