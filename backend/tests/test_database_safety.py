"""Regression tests for the test-database safety guard in conftest.py.

These pin down the exact failure mode that wiped the production database
on 2026-12-20/21 (see docs/DATABASE_DATA_LOSS_INVESTIGATION_REPORT.md):
pytest run inside a container that already has `REPOMIND_DATABASE_URL`
set to production, silently inheriting it via `os.environ.setdefault(...)`
and then running a schema-dropping fixture against it. Both independent
defenses added afterward are tested here: (1) tests read a distinctly
named `REPOMIND_TEST_DATABASE_URL` and force `REPOMIND_DATABASE_URL` from
it rather than deferring to the ambient environment, and (2)
`_refuse_if_not_a_disposable_test_database()` rejects anything
production-shaped even if that first defense were ever misconfigured.
"""
import subprocess
import sys
from pathlib import Path

import pytest

from tests.conftest import (
    _UNSAFE_PRODUCTION_HOSTS,
    _UNSAFE_PRODUCTION_PORT,
    _refuse_if_not_a_disposable_test_database,
)

_BACKEND_ROOT = Path(__file__).resolve().parent.parent

PRODUCTION_LIKE_URLS = [
    "postgresql+psycopg://repomind:repomind@db:5432/repomind",
    "postgresql+psycopg://repomind:repomind@repo_mind-db-1:5432/repomind",
    "postgresql+psycopg://repomind:repomind@localhost:5432/repomind",
    "postgresql+psycopg://repomind:repomind@localhost:55432/repomind",
    "postgresql+psycopg://repomind:repomind@db:55432/repomind_test",
]

SAFE_TEST_URLS = [
    "postgresql+psycopg://repomind:repomind@localhost:55432/repomind_test",
    "postgresql+psycopg://repomind_test:repomind_test@localhost:55432/repomind_test",
]


@pytest.mark.parametrize("url", PRODUCTION_LIKE_URLS)
def test_refuses_every_production_like_url(url):
    with pytest.raises(RuntimeError, match="Refusing"):
        _refuse_if_not_a_disposable_test_database(url)


@pytest.mark.parametrize("url", SAFE_TEST_URLS)
def test_allows_every_disposable_test_url(url):
    _refuse_if_not_a_disposable_test_database(url)  # must not raise


def test_production_host_is_in_the_unsafe_set():
    assert "db" in _UNSAFE_PRODUCTION_HOSTS


def test_production_port_matches_postgres_default():
    assert _UNSAFE_PRODUCTION_PORT == 5432


def test_conftest_import_overrides_inherited_production_database_url():
    """Reproduces the exact root cause: a process environment that already
    has REPOMIND_DATABASE_URL set to production (as every api/worker
    container does) before conftest.py is ever imported. Importing
    conftest.py must force it to the disposable test URL, not defer to
    the inherited value.
    """
    script = (
        "import os; "
        "os.environ['REPOMIND_DATABASE_URL'] = "
        "'postgresql+psycopg://repomind:repomind@db:5432/repomind'; "
        "import sys; sys.path.insert(0, 'tests'); "
        "import conftest; "
        "print(os.environ['REPOMIND_DATABASE_URL'])"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(_BACKEND_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    final_url = result.stdout.strip().splitlines()[-1]
    assert final_url != "postgresql+psycopg://repomind:repomind@db:5432/repomind"
    assert "repomind_test" in final_url or "REPOMIND_TEST_DATABASE_URL" in final_url
    with pytest.raises(RuntimeError):
        _refuse_if_not_a_disposable_test_database(
            "postgresql+psycopg://repomind:repomind@db:5432/repomind"
        )
