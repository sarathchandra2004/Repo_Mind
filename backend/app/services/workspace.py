"""Isolated, temporary clone-workspace management.

Per the resolved open question on workspace retention: a successful job's
workspace is retained (later phases need the actual source files for
static analysis, source references, and export), but failed or abandoned
jobs are cleaned up immediately, and a time-based reaper removes anything
left behind past the configured retention window.
"""
import shutil
import time
import uuid
from pathlib import Path

from app.core.config import Settings
from app.core.logging import get_logger, log_extra

logger = get_logger(__name__)


def workspace_path_for_job(settings: Settings, job_id: uuid.UUID) -> Path:
    settings.workspace_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    return settings.workspace_root / str(job_id)


def remove_workspace(path: Path | str | None) -> None:
    if not path:
        return
    path = Path(path)
    try:
        if path.exists():
            shutil.rmtree(path, ignore_errors=False)
            logger.info("Removed workspace", extra=log_extra(path=str(path)))
    except OSError:
        logger.exception("Failed to remove workspace %s", path)


def sweep_expired_workspaces(settings: Settings) -> list[str]:
    """Remove any workspace directory older than the retention window.

    Intended to run periodically (see app.worker.runner). Operates purely
    on the filesystem; callers are responsible for keeping the database's
    `workspace_path` column consistent with what remains on disk.
    """
    removed: list[str] = []
    if not settings.workspace_root.exists():
        return removed

    cutoff = time.time() - settings.workspace_retention_hours * 3600
    for child in settings.workspace_root.iterdir():
        try:
            if child.is_dir() and child.stat().st_mtime < cutoff:
                shutil.rmtree(child, ignore_errors=True)
                removed.append(str(child))
        except OSError:
            logger.exception("Failed while sweeping workspace %s", child)

    if removed:
        logger.info("Swept expired workspaces", extra=log_extra(count=len(removed)))
    return removed
