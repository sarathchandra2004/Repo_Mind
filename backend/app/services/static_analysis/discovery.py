"""Finds the `.py` files a static-analysis job should look at, respecting
the same resource-limit settings as ingestion (app.core.config.Settings).

Mirrors app.services.git_clone's security posture: never follow symlinks,
always skip `.git`.
"""
import os
from dataclasses import dataclass
from pathlib import Path

_IGNORED_DIR_NAMES = {".git"}


@dataclass(frozen=True)
class DiscoveredFile:
    relative_path: str
    """Posix-style path relative to the repository root, e.g. "app/main.py"."""
    absolute_path: Path
    size_bytes: int


@dataclass(frozen=True)
class SkippedFile:
    relative_path: str
    reason: str
    """"too_large" (exceeds max_single_file_size_mb) or
    "max_files_exceeded" (repository has more .py files than
    max_analyzed_files; only the first N, sorted by path, are analyzed).
    """


@dataclass(frozen=True)
class DiscoveryResult:
    files: tuple[DiscoveredFile, ...]
    skipped: tuple[SkippedFile, ...]


def discover_python_files(
    root: Path,
    *,
    max_files: int,
    max_single_file_size_mb: int,
) -> DiscoveryResult:
    """Walk `root` and return every `.py` file, sorted by relative path
    for deterministic output. Files over `max_single_file_size_mb` are
    reported as skipped rather than silently dropped. If there are more
    candidate files than `max_files`, only the first `max_files` (by
    sorted path) are analyzed and the rest are reported as skipped —
    never silently truncated.
    """
    max_size_bytes = max_single_file_size_mb * 1024 * 1024
    candidates: list[tuple[str, Path, int]] = []

    for current_dir, dir_names, file_names in os.walk(root, followlinks=False):
        dir_names[:] = [
            name
            for name in dir_names
            if name not in _IGNORED_DIR_NAMES and not os.path.islink(os.path.join(current_dir, name))
        ]
        for file_name in file_names:
            if not file_name.endswith(".py"):
                continue
            absolute_path = Path(current_dir) / file_name
            if absolute_path.is_symlink():
                continue
            try:
                size_bytes = absolute_path.stat().st_size
            except OSError:
                continue
            relative_path = absolute_path.relative_to(root).as_posix()
            candidates.append((relative_path, absolute_path, size_bytes))

    candidates.sort(key=lambda item: item[0])

    files: list[DiscoveredFile] = []
    skipped: list[SkippedFile] = []
    for relative_path, absolute_path, size_bytes in candidates:
        if len(files) >= max_files:
            skipped.append(SkippedFile(relative_path=relative_path, reason="max_files_exceeded"))
            continue
        if size_bytes > max_size_bytes:
            skipped.append(SkippedFile(relative_path=relative_path, reason="too_large"))
            continue
        files.append(DiscoveredFile(relative_path=relative_path, absolute_path=absolute_path, size_bytes=size_bytes))

    return DiscoveryResult(files=tuple(files), skipped=tuple(skipped))
