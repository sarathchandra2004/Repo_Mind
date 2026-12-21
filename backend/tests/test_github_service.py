import httpx
import pytest

from app.core.errors import RepositoryTooLargeError, RepositoryUnavailableError
from app.services import github


def test_fetch_metadata_success(settings, respx_mock):
    respx_mock.get("https://api.github.com/repos/octocat/Hello-World").mock(
        return_value=httpx.Response(
            200,
            json={
                "owner": {"login": "octocat"},
                "name": "Hello-World",
                "default_branch": "master",
                "size": 50,
                "private": False,
            },
        )
    )

    metadata = github.fetch_repository_metadata("octocat", "Hello-World", settings)

    assert metadata.owner == "octocat"
    assert metadata.name == "Hello-World"
    assert metadata.default_branch == "master"
    assert metadata.private is False
    assert metadata.clone_url == "https://github.com/octocat/Hello-World.git"


def test_fetch_metadata_private_repo_is_rejected(settings, respx_mock):
    respx_mock.get("https://api.github.com/repos/octocat/secret").mock(
        return_value=httpx.Response(
            200, json={"owner": {"login": "octocat"}, "name": "secret", "private": True, "size": 1}
        )
    )

    with pytest.raises(RepositoryUnavailableError):
        github.fetch_repository_metadata("octocat", "secret", settings)


def test_fetch_metadata_missing_private_field_fails_closed(settings, respx_mock):
    """No `private` key at all must be treated as private, not public."""
    respx_mock.get("https://api.github.com/repos/octocat/ambiguous").mock(
        return_value=httpx.Response(200, json={"owner": {"login": "octocat"}, "name": "ambiguous", "size": 1})
    )

    with pytest.raises(RepositoryUnavailableError):
        github.fetch_repository_metadata("octocat", "ambiguous", settings)


def test_fetch_metadata_too_large_is_rejected(settings, respx_mock):
    respx_mock.get("https://api.github.com/repos/octocat/huge").mock(
        return_value=httpx.Response(
            200, json={"owner": {"login": "octocat"}, "name": "huge", "private": False, "size": 10**9}
        )
    )

    with pytest.raises(RepositoryTooLargeError):
        github.fetch_repository_metadata("octocat", "huge", settings)


def test_fetch_metadata_not_found(settings, respx_mock):
    respx_mock.get("https://api.github.com/repos/octocat/missing").mock(return_value=httpx.Response(404))

    with pytest.raises(RepositoryUnavailableError):
        github.fetch_repository_metadata("octocat", "missing", settings)


def test_fetch_metadata_forbidden(settings, respx_mock):
    respx_mock.get("https://api.github.com/repos/octocat/forbidden").mock(return_value=httpx.Response(403))

    with pytest.raises(RepositoryUnavailableError):
        github.fetch_repository_metadata("octocat", "forbidden", settings)


def test_fetch_metadata_redirect_is_not_followed(settings, respx_mock):
    respx_mock.get("https://api.github.com/repos/octocat/redirected").mock(
        return_value=httpx.Response(
            302, headers={"Location": "https://evil.example/repos/octocat/redirected"}
        )
    )

    with pytest.raises(RepositoryUnavailableError):
        github.fetch_repository_metadata("octocat", "redirected", settings)


def test_fetch_metadata_timeout(settings, respx_mock):
    respx_mock.get("https://api.github.com/repos/octocat/slow").mock(side_effect=httpx.TimeoutException("timed out"))

    with pytest.raises(RepositoryUnavailableError):
        github.fetch_repository_metadata("octocat", "slow", settings)


def test_fetch_metadata_malformed_json(settings, respx_mock):
    respx_mock.get("https://api.github.com/repos/octocat/malformed").mock(
        return_value=httpx.Response(200, content=b"not json", headers={"Content-Type": "application/json"})
    )

    with pytest.raises(RepositoryUnavailableError):
        github.fetch_repository_metadata("octocat", "malformed", settings)
