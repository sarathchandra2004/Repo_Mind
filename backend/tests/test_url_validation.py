import pytest

from app.core.errors import InvalidRepositoryUrlError, UnsupportedRepositoryHostError
from app.services.url_validation import parse_github_url


@pytest.mark.parametrize(
    "url,expected_owner,expected_name",
    [
        ("https://github.com/octocat/Hello-World", "octocat", "Hello-World"),
        ("https://github.com/octocat/Hello-World.git", "octocat", "Hello-World"),
        ("https://github.com/octocat/Hello-World/", "octocat", "Hello-World"),
    ],
)
def test_valid_urls_are_parsed(settings, url, expected_owner, expected_name):
    ref = parse_github_url(url, settings)
    assert ref.owner == expected_owner
    assert ref.name == expected_name
    assert ref.canonical_url == f"https://github.com/{expected_owner}/{expected_name}"
    assert ref.slug == f"{expected_owner.lower()}/{expected_name.lower()}"


@pytest.mark.parametrize(
    "url",
    [
        "",
        "   ",
        "not a url",
        "ftp://github.com/octocat/Hello-World",
        "git://github.com/octocat/Hello-World",
        "ssh://git@github.com/octocat/Hello-World",
        "file:///etc/passwd",
        "https://user:pass@github.com/octocat/Hello-World",
        "https://github.com/octocat",
        "https://github.com/octocat/Hello-World/extra",
        "https://github.com:8443/octocat/Hello-World",
        "https://github.com/octocat/Hello-World?x=1",
        "https://github.com/octocat/Hello-World#fragment",
        "https://github.com/../etc/passwd",
        "https://github.com/octocat/..",
        "https://github.com/octocat/%2e%2e",
        "https://github.com/oct%2Faaa/Hello-World",
        "https://github.com/octocat/Hello-World%2F../x",
        "x" * 3000,
    ],
)
def test_invalid_urls_are_rejected(settings, url):
    with pytest.raises(InvalidRepositoryUrlError):
        parse_github_url(url, settings)


def test_unsupported_host_is_rejected(settings):
    with pytest.raises(UnsupportedRepositoryHostError):
        parse_github_url("https://gitlab.com/octocat/Hello-World", settings)


def test_host_confusion_subdomain_is_rejected(settings):
    with pytest.raises(UnsupportedRepositoryHostError):
        parse_github_url("https://github.com.evil.com/octocat/Hello-World", settings)


def test_host_confusion_prefix_is_rejected(settings):
    with pytest.raises(UnsupportedRepositoryHostError):
        parse_github_url("https://evilgithub.com/octocat/Hello-World", settings)


def test_slug_is_lowercased_but_owner_case_preserved(settings):
    ref = parse_github_url("https://github.com/OctoCat/Hello-World", settings)
    assert ref.owner == "OctoCat"
    assert ref.name == "Hello-World"
    assert ref.slug == "octocat/hello-world"
