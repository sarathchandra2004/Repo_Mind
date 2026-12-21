"""Safe, bounded shallow cloning of a validated GitHub repository URL.

Security properties (docs/ARCHITECTURE.md §10):
  - `git` is always invoked as an argument array (never `shell=True`), so
    nothing in the clone URL can be interpreted by a shell.
  - The process runs with a minimal, explicit environment: no inherited
    credential helpers, no terminal prompting, HTTPS-only protocol, and no
    redirect-following at the git-protocol layer.
  - The destination's size and file count are polled *while the clone is
    running*, not only inspected afterward, and the process is killed the
    moment it overshoots configured limits. Known limitation: polling has
    a bounded detection latency (`poll_interval_seconds`), so a
    pathologically fast write burst could transiently exceed the cap
    before being caught — see docs/OPEN_QUESTIONS.md and the Known
    Limitations section of README.md.
  - Submodules, tags, and all branches but one are explicitly disabled to
    keep the fetched object set minimal.
  - `--quiet` suppresses git's continuous progress output on stderr, which
    is never read until after the polling loop below exits; without it, a
    long clone could fill the OS pipe buffer and deadlock the subprocess.
"""
import os
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from app.core.errors import CloneFailedError, CloneTimeoutError, RepositoryTooLargeError
from app.core.logging import get_logger, log_extra

logger = get_logger(__name__)


@dataclass(frozen=True)
class CloneResult:
    commit_sha: str
    total_size_bytes: int
    file_count: int


def _directory_size_and_count(path: Path) -> tuple[int, int]:
    total_size = 0
    file_count = 0
    for root, dirs, files in os.walk(path, followlinks=False):
        # Defense in depth: never descend into a symlinked directory, even
        # though a shallow clone of a repo we control the URL for is an
        # unlikely vector for this specifically.
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
        for filename in files:
            file_path = os.path.join(root, filename)
            if os.path.islink(file_path):
                continue
            try:
                total_size += os.path.getsize(file_path)
            except OSError:
                continue
            file_count += 1
    return total_size, file_count


def _kill_process_group(process: subprocess.Popen) -> None:
    try:
        os.killpg(os.getpgid(process.pid), signal.SIGKILL)
    except ProcessLookupError:
        pass


def clone_repository(
    clone_url: str,
    destination: Path,
    *,
    git_binary: str,
    timeout_seconds: int,
    max_size_bytes: int,
    max_files: int,
    poll_interval_seconds: float,
) -> CloneResult:
    destination.mkdir(parents=True, exist_ok=False, mode=0o700)

    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "/bin/false",
        "GIT_ALLOW_PROTOCOL": "https",
        "HOME": str(destination),
    }

    cmd = [
        git_binary,
        "-c", "protocol.file.allow=never",
        "-c", "credential.helper=",
        "-c", "http.followRedirects=false",
        "clone",
        "--quiet",
        "--depth", "1",
        "--no-tags",
        "--single-branch",
        "--no-recurse-submodules",
        "--",
        clone_url,
        str(destination),
    ]

    logger.info("Starting clone", extra=log_extra(clone_url=clone_url, destination=str(destination)))

    process = subprocess.Popen(
        cmd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )

    start = time.monotonic()
    killed_for: str | None = None
    kill_details: dict = {}

    while True:
        exit_code = process.poll()
        size_bytes, file_count = _directory_size_and_count(destination)

        if size_bytes > max_size_bytes or file_count > max_files:
            _kill_process_group(process)
            killed_for = "too_large"
            kill_details = {"size_bytes": size_bytes, "file_count": file_count}
            break

        if exit_code is not None:
            break

        if time.monotonic() - start > timeout_seconds:
            _kill_process_group(process)
            killed_for = "timeout"
            break

        time.sleep(poll_interval_seconds)

    try:
        stdout, stderr = process.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        _kill_process_group(process)
        stdout, stderr = b"", b""

    if killed_for == "too_large":
        raise RepositoryTooLargeError(
            "Repository exceeded configured size/file limits during clone.",
            details=kill_details,
        )
    if killed_for == "timeout":
        raise CloneTimeoutError(f"Clone exceeded {timeout_seconds}s timeout.")

    if process.returncode != 0:
        raise CloneFailedError(
            "git clone failed.",
            details={
                "returncode": process.returncode,
                "stderr": stderr.decode(errors="replace")[-2000:],
            },
        )

    size_bytes, file_count = _directory_size_and_count(destination)
    if size_bytes > max_size_bytes or file_count > max_files:
        raise RepositoryTooLargeError(
            "Repository exceeded configured size/file limits after clone.",
            details={"size_bytes": size_bytes, "file_count": file_count},
        )

    commit_sha = _resolve_head_sha(git_binary, destination)
    return CloneResult(commit_sha=commit_sha, total_size_bytes=size_bytes, file_count=file_count)


def _resolve_head_sha(git_binary: str, repo_path: Path) -> str:
    result = subprocess.run(
        [git_binary, "-C", str(repo_path), "rev-parse", "HEAD"],
        capture_output=True,
        timeout=10,
        env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
    )
    if result.returncode != 0:
        raise CloneFailedError("Could not resolve the cloned repository's HEAD commit.")
    return result.stdout.decode().strip()
