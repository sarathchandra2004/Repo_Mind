"""Strict validation/normalization of user-submitted GitHub repository URLs.

This is the first and most important untrusted-input boundary in the
system (docs/ARCHITECTURE.md §10). Every check here exists to defeat a
specific class of attack, called out in the comments, rather than being
generic "be careful" validation.
"""
import re
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

from app.core.config import Settings
from app.core.errors import InvalidRepositoryUrlError, UnsupportedRepositoryHostError

# GitHub's own constraints are a bit looser in edge cases, but RepoMind only
# needs to be at least as strict as GitHub, never more permissive.
_OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
_REPO_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
_RESERVED_REPO_NAMES = {".", "..", ".git"}
_MAX_URL_LENGTH = 2048


@dataclass(frozen=True)
class GitHubRepoRef:
    owner: str
    name: str
    canonical_url: str
    slug: str


def parse_github_url(raw_url: str, settings: Settings) -> GitHubRepoRef:
    raw_url = (raw_url or "").strip()
    if not raw_url:
        raise InvalidRepositoryUrlError("Repository URL must not be empty.")
    if len(raw_url) > _MAX_URL_LENGTH:
        raise InvalidRepositoryUrlError("Repository URL is too long.")

    try:
        parsed = urlsplit(raw_url)
    except ValueError as exc:
        raise InvalidRepositoryUrlError("Repository URL could not be parsed.") from exc

    # Reject every scheme except https: blocks git://, ssh://, file://,
    # ext::, and shell-metacharacter-bearing custom schemes outright.
    if parsed.scheme != "https":
        raise InvalidRepositoryUrlError(
            "Only https:// GitHub URLs are supported.", details={"scheme": parsed.scheme}
        )

    # Blocks the classic "https://github.com@evil.com/..." host-confusion trick.
    if parsed.username or parsed.password:
        raise InvalidRepositoryUrlError("Repository URL must not contain embedded credentials.")

    # urlsplit().hostname is lowercased; an exact-match allowlist (not
    # endswith/contains) blocks "github.com.evil.com" and "evilgithub.com".
    if parsed.hostname not in settings.allowed_repository_hosts:
        raise UnsupportedRepositoryHostError(
            f"Host '{parsed.hostname}' is not a supported repository host.",
            details={"allowed_hosts": list(settings.allowed_repository_hosts)},
        )

    if parsed.port not in (None, 443):
        raise InvalidRepositoryUrlError("Repository URL must use the default HTTPS port.")

    if parsed.query or parsed.fragment:
        raise InvalidRepositoryUrlError("Repository URL must not contain a query string or fragment.")

    raw_segments = [segment for segment in parsed.path.split("/") if segment != ""]
    if len(raw_segments) != 2:
        raise InvalidRepositoryUrlError(
            "Repository URL must have the form https://github.com/<owner>/<repo>."
        )

    owner_raw, repo_raw = (unquote(segment) for segment in raw_segments)

    # Percent-decoding can turn "%2F" into "/", smuggling extra path
    # segments past the length-2 check above; re-check after decoding.
    if "/" in owner_raw or "/" in repo_raw:
        raise InvalidRepositoryUrlError("Repository URL path segments are malformed.")

    repo_name = repo_raw[:-4] if repo_raw.endswith(".git") else repo_raw

    if not _OWNER_RE.match(owner_raw):
        raise InvalidRepositoryUrlError("Repository owner contains invalid characters.")
    if not _REPO_RE.match(repo_name) or repo_name in _RESERVED_REPO_NAMES:
        raise InvalidRepositoryUrlError("Repository name contains invalid characters.")

    # The clone URL is always reconstructed from validated parts, never the
    # raw user string, so nothing attacker-controlled reaches `git clone`.
    canonical_url = f"https://github.com/{owner_raw}/{repo_name}"
    slug = f"{owner_raw.lower()}/{repo_name.lower()}"

    return GitHubRepoRef(owner=owner_raw, name=repo_name, canonical_url=canonical_url, slug=slug)
