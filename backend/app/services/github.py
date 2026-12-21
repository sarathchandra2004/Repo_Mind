"""Pre-clone repository metadata lookup via the GitHub REST API.

Resolving metadata before cloning lets us reject oversized or private
repositories without ever downloading their contents (docs/ARCHITECTURE.md
§10 — "an oversized or private repository can be rejected before a clone
is attempted, not just after").
"""
from dataclasses import dataclass

import httpx

from app.core.config import Settings
from app.core.errors import RepositoryTooLargeError, RepositoryUnavailableError


@dataclass(frozen=True)
class GitHubRepoMetadata:
    owner: str
    name: str
    default_branch: str
    size_kb: int
    private: bool
    clone_url: str


def fetch_repository_metadata(owner: str, name: str, settings: Settings) -> GitHubRepoMetadata:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "RepoMind-Ingestion/0.1",
    }
    if settings.github_token:
        headers["Authorization"] = f"Bearer {settings.github_token}"

    url = f"{settings.github_api_base_url}/repos/{owner}/{name}"

    try:
        # follow_redirects=False: a redirect to a non-GitHub host must never
        # be followed silently (docs/ARCHITECTURE.md "unsafe redirects").
        with httpx.Client(timeout=settings.github_api_timeout_seconds, follow_redirects=False) as client:
            response = client.get(url, headers=headers)
    except httpx.TimeoutException as exc:
        raise RepositoryUnavailableError(f"Timed out contacting GitHub API for {owner}/{name}.") from exc
    except httpx.HTTPError as exc:
        raise RepositoryUnavailableError(f"Could not reach GitHub API: {exc}") from exc

    if response.is_redirect:
        raise RepositoryUnavailableError(
            "GitHub API returned an unexpected redirect; refusing to follow it."
        )
    if response.status_code == 404:
        raise RepositoryUnavailableError(f"Repository {owner}/{name} was not found (or is private).")
    if response.status_code == 403:
        raise RepositoryUnavailableError(
            "GitHub API access was forbidden (rate limit or permissions)."
        )
    if response.status_code != 200:
        raise RepositoryUnavailableError(
            f"GitHub API returned an unexpected status ({response.status_code})."
        )

    try:
        data = response.json()
    except ValueError as exc:
        raise RepositoryUnavailableError("GitHub API returned a malformed response.") from exc

    if data.get("private", True):
        # Default to treating missing/ambiguous visibility as private: fail
        # closed, not open, when we can't positively confirm public access.
        raise RepositoryUnavailableError("Private repositories are not supported yet.")

    size_kb = int(data.get("size") or 0)
    max_size_kb = settings.max_repository_size_mb * 1024
    if size_kb > max_size_kb:
        raise RepositoryTooLargeError(
            f"Repository reports {size_kb} KB, exceeding the {settings.max_repository_size_mb} MB limit.",
            details={"reported_size_kb": size_kb, "limit_kb": max_size_kb},
        )

    owner_login = data.get("owner", {}).get("login") or owner
    repo_name = data.get("name") or name

    return GitHubRepoMetadata(
        owner=owner_login,
        name=repo_name,
        default_branch=data.get("default_branch") or "main",
        size_kb=size_kb,
        private=False,
        clone_url=f"https://github.com/{owner_login}/{repo_name}.git",
    )
