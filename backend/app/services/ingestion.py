"""Orchestrates the full ingestion pipeline for a single claimed job.

Kept deliberately separate from app/worker/runner.py: this module knows
how to *perform* one ingestion; the worker module knows how to *find and
claim* jobs to perform. That split makes this function directly testable
without a database polling loop.
"""
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AppError
from app.core.logging import get_logger, log_extra
from app.models import AnalysisJob, AnalysisJobStatus, Repository
from app.services import git_clone, github, workspace
from app.services.static_analysis.pipeline import run_static_analysis

logger = get_logger(__name__)


def _mark_stage(job: AnalysisJob, stage: str) -> None:
    job.stage_progress = {**job.stage_progress, stage: datetime.now(timezone.utc).isoformat()}


def process_ingestion_job(
    db: Session, job: AnalysisJob, repository: Repository, settings: Settings
) -> None:
    job.status = AnalysisJobStatus.INGESTING
    job.started_at = datetime.now(timezone.utc)
    _mark_stage(job, "ingesting:started")
    db.commit()

    workspace_path = workspace.workspace_path_for_job(settings, job.id)

    try:
        _mark_stage(job, "ingesting:fetching_metadata")
        db.commit()

        metadata = github.fetch_repository_metadata(repository.owner, repository.name, settings)

        repository.owner = metadata.owner
        repository.name = metadata.name
        repository.slug = f"{metadata.owner.lower()}/{metadata.name.lower()}"
        repository.default_branch = metadata.default_branch
        repository.reported_size_kb = metadata.size_kb
        repository.is_private = metadata.private
        db.commit()

        _mark_stage(job, "ingesting:cloning")
        db.commit()

        result = git_clone.clone_repository(
            metadata.clone_url,
            workspace_path,
            git_binary=settings.git_binary,
            timeout_seconds=settings.clone_timeout_seconds,
            max_size_bytes=settings.max_repository_size_mb * 1024 * 1024,
            max_files=settings.max_analyzed_files,
            poll_interval_seconds=settings.size_poll_interval_seconds,
        )

        repository.resolved_commit_sha = result.commit_sha
        repository.workspace_path = str(workspace_path)
        db.commit()

        _mark_stage(job, "ingesting:completed")
        db.commit()

        job.status = AnalysisJobStatus.ANALYZING_STRUCTURE
        job.commit_sha = repository.resolved_commit_sha
        _mark_stage(job, "analyzing_structure:started")
        db.commit()

        summary = run_static_analysis(db, job, repository, settings)

        _mark_stage(job, "analyzing_structure:completed")
        job.status = AnalysisJobStatus.READY
        job.completed_at = datetime.now(timezone.utc)
        db.commit()

        logger.info(
            "Ingestion succeeded",
            extra=log_extra(
                job_id=str(job.id),
                repository=repository.slug,
                commit=result.commit_sha,
                files_analyzed=summary.file_count,
                nodes=summary.node_count,
                edges=summary.edge_count,
            ),
        )

    except AppError as exc:
        _fail_job(db, job, repository, workspace_path, exc.code, exc.message)
        logger.warning(
            "Ingestion failed",
            extra=log_extra(job_id=str(job.id), error_code=exc.code, message=exc.message),
        )
    except Exception:
        _fail_job(db, job, repository, workspace_path, "internal_error", "Unexpected error during ingestion.")
        logger.exception("Unexpected ingestion failure", extra=log_extra(job_id=str(job.id)))


def _fail_job(
    db: Session,
    job: AnalysisJob,
    repository: Repository,
    workspace_path,
    error_code: str,
    error_message: str,
) -> None:
    db.rollback()
    workspace.remove_workspace(workspace_path)
    repository.workspace_path = None
    job.status = AnalysisJobStatus.FAILED
    job.error_code = error_code
    job.error_message = error_message
    job.completed_at = datetime.now(timezone.utc)
    db.commit()
