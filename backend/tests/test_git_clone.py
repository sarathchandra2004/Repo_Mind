"""Exercises the real subprocess-monitoring logic in app/services/git_clone.py
against a fake `git` binary (tests/fixtures/fake_git.py), so these tests
need neither network access nor a specific timing behavior from the real
git CLI. See that fixture's docstring for how the scenario is selected.
"""
from pathlib import Path

import pytest

from app.core.errors import CloneFailedError, CloneTimeoutError, RepositoryTooLargeError
from app.services.git_clone import clone_repository, fetch_exact_commit

FAKE_GIT = str(Path(__file__).parent / "fixtures" / "fake_git.py")


def test_clone_success(tmp_path):
    destination = tmp_path / "ws"

    result = clone_repository(
        "https://fake.invalid/owner/repo.git",
        destination,
        git_binary=FAKE_GIT,
        timeout_seconds=5,
        max_size_bytes=10 * 1024 * 1024,
        max_files=100,
        poll_interval_seconds=0.05,
    )

    assert result.commit_sha == "deadbeefdeadbeefdeadbeefdeadbeefdeadbeef"
    assert result.file_count == 1
    assert (destination / "file.txt").exists()


def test_clone_killed_for_exceeding_size_during_clone(tmp_path):
    """max_size_bytes (2MB) is far below the fake's eventual total (~20MB),
    but its timeout (10s) is far above how long it takes to exceed 2MB
    (~0.4-0.6s of 1MB/0.2s writes) — this proves the kill was triggered by
    the size check, not the timeout check.
    """
    destination = tmp_path / "ws"

    with pytest.raises(RepositoryTooLargeError):
        clone_repository(
            "https://fake.invalid/owner/too-large.git",
            destination,
            git_binary=FAKE_GIT,
            timeout_seconds=10,
            max_size_bytes=2 * 1024 * 1024,
            max_files=100,
            poll_interval_seconds=0.05,
        )


def test_clone_timeout_kills_process(tmp_path):
    destination = tmp_path / "ws"

    with pytest.raises(CloneTimeoutError):
        clone_repository(
            "https://fake.invalid/owner/slow.git",
            destination,
            git_binary=FAKE_GIT,
            timeout_seconds=1,
            max_size_bytes=10 * 1024 * 1024,
            max_files=100,
            poll_interval_seconds=0.05,
        )


def test_clone_nonzero_exit_raises_clone_failed(tmp_path):
    destination = tmp_path / "ws"

    with pytest.raises(CloneFailedError):
        clone_repository(
            "https://fake.invalid/owner/fail.git",
            destination,
            git_binary=FAKE_GIT,
            timeout_seconds=5,
            max_size_bytes=10 * 1024 * 1024,
            max_files=100,
            poll_interval_seconds=0.05,
        )


def test_clone_destination_must_not_already_exist(tmp_path):
    destination = tmp_path / "ws"
    destination.mkdir()

    with pytest.raises(FileExistsError):
        clone_repository(
            "https://fake.invalid/owner/repo.git",
            destination,
            git_binary=FAKE_GIT,
            timeout_seconds=5,
            max_size_bytes=10 * 1024 * 1024,
            max_files=100,
            poll_interval_seconds=0.05,
        )


def test_fetch_exact_commit_success_checks_out_requested_sha(tmp_path):
    destination = tmp_path / "exact"

    fetch_exact_commit(
        "https://fake.invalid/owner/repo.git",
        "deadbeefdeadbeefdeadbeefdeadbeefdeadbeef",
        destination,
        git_binary=FAKE_GIT,
        timeout_seconds=5,
    )

    assert (destination / "app.py").exists()


def test_fetch_exact_commit_raises_when_fetch_cannot_reach_commit(tmp_path):
    destination = tmp_path / "exact"

    with pytest.raises(CloneFailedError):
        fetch_exact_commit(
            "https://fake.invalid/owner/repo.git",
            "unreachable0000000000000000000000000000",
            destination,
            git_binary=FAKE_GIT,
            timeout_seconds=5,
        )


def test_fetch_exact_commit_raises_on_sha_mismatch_rather_than_substituting(tmp_path):
    """The fake's rev-parse always reports the same fixed SHA regardless of
    what was actually fetched/checked out — fetch_exact_commit must detect
    that mismatch against the requested SHA and raise instead of returning
    a "close enough" checkout.
    """
    destination = tmp_path / "exact"

    with pytest.raises(CloneFailedError):
        fetch_exact_commit(
            "https://fake.invalid/owner/repo.git",
            "1111111111111111111111111111111111111111",
            destination,
            git_binary=FAKE_GIT,
            timeout_seconds=5,
        )


def test_fetch_exact_commit_destination_must_not_already_exist(tmp_path):
    destination = tmp_path / "exact"
    destination.mkdir()

    with pytest.raises(FileExistsError):
        fetch_exact_commit(
            "https://fake.invalid/owner/repo.git",
            "deadbeefdeadbeefdeadbeefdeadbeefdeadbeef",
            destination,
            git_binary=FAKE_GIT,
            timeout_seconds=5,
        )
