"""Optional real-network integration test.

Exercises the real GitHub API and a real `git clone` of a small, stable
public repository (octocat/Hello-World). This is intentionally excluded
from the default test run — the normal suite must not depend on external
network availability — and only runs when explicitly opted into:

    REPOMIND_RUN_NETWORK_TESTS=1 pytest tests/integration -m network
"""
import os

import pytest

from app.core.config import get_settings
from app.services import git_clone, github

pytestmark = [
    pytest.mark.network,
    pytest.mark.skipif(
        os.environ.get("REPOMIND_RUN_NETWORK_TESTS") != "1",
        reason="Network integration tests are opt-in; set REPOMIND_RUN_NETWORK_TESTS=1 to run.",
    ),
]


def test_fetch_metadata_and_clone_real_public_repo(tmp_path):
    settings = get_settings()

    metadata = github.fetch_repository_metadata("octocat", "Hello-World", settings)
    assert metadata.owner.lower() == "octocat"
    assert metadata.private is False

    result = git_clone.clone_repository(
        metadata.clone_url,
        tmp_path / "clone",
        git_binary=settings.git_binary,
        timeout_seconds=60,
        max_size_bytes=50 * 1024 * 1024,
        max_files=5000,
        poll_interval_seconds=0.5,
    )

    assert len(result.commit_sha) == 40
