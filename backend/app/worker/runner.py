"""The analysis worker: polls the PostgreSQL-backed job table, claims one
job at a time, and runs the ingestion pipeline against it.

No Celery/Redis per docs/TECH_STACK.md — a single polling loop over a
`FOR UPDATE SKIP LOCKED` claim query is sufficient durability and
correctness for Phase 1's one-job-at-a-time scope, and survives a worker
restart without losing job state (everything durable lives in Postgres).
"""
import signal
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging, get_logger, log_extra
from app.database import SessionLocal
from app.models import AnalysisJob, AnalysisJobStatus, Repository
from app.services import ingestion, workspace
from app.services.semantic import jobs as semantic_jobs

logger = get_logger(__name__)

_shutdown_requested = False


def _handle_shutdown_signal(signum, frame) -> None:  # pragma: no cover - exercised via signals only
    global _shutdown_requested
    _shutdown_requested = True


def claim_next_job(db: Session, settings: Settings) -> AnalysisJob | None:
    """Atomically claim the oldest queued job, if any.

    `FOR UPDATE SKIP LOCKED` lets multiple worker processes poll the same
    table concurrently without claiming the same job twice or blocking on
    each other's locks.
    """
    job = db.scalars(
        select(AnalysisJob)
        .where(AnalysisJob.status == AnalysisJobStatus.QUEUED)
        .order_by(AnalysisJob.created_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    ).first()

    if job is None:
        return None

    job.status = AnalysisJobStatus.INGESTING
    job.claimed_by = settings.worker_id
    job.claimed_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(job)
    return job


def reap_abandoned_jobs(db: Session, settings: Settings) -> int:
    """Fail jobs whose claim is older than the abandonment timeout.

    This is the backstop for a worker crashing mid-job: without it, a job
    claimed by a process that died would stay in `ingesting` or
    `analyzing_structure` forever, invisible to the UI as "stuck" rather
    than "failed". Phase 1 does not automatically retry abandoned jobs —
    see README Known Limitations.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=settings.abandoned_job_timeout_minutes)
    stale_jobs = db.scalars(
        select(AnalysisJob).where(
            AnalysisJob.status.in_(
                [AnalysisJobStatus.INGESTING, AnalysisJobStatus.ANALYZING_STRUCTURE]
            ),
            AnalysisJob.claimed_at.isnot(None),
            AnalysisJob.claimed_at < cutoff,
        )
    ).all()

    for job in stale_jobs:
        repository = db.get(Repository, job.repository_id)
        if repository is not None:
            workspace.remove_workspace(repository.workspace_path)
            repository.workspace_path = None
        job.status = AnalysisJobStatus.FAILED
        job.error_code = "job_abandoned"
        job.error_message = (
            f"Job exceeded the {settings.abandoned_job_timeout_minutes}-minute abandonment "
            "timeout without completing; the worker likely crashed or was killed."
        )
        job.completed_at = datetime.now(timezone.utc)

    if stale_jobs:
        db.commit()
        logger.warning("Reaped abandoned jobs", extra=log_extra(count=len(stale_jobs)))

    return len(stale_jobs)


def run_once(settings: Settings | None = None) -> bool:
    """Attempts to claim and process one AnalysisJob and one semantic
    generation job per call — the two queues are independent, so a
    semantic job waiting behind a slow ingestion (or vice versa) is never
    starved by only ever checking the other queue first.

    Returns True if either job was claimed and processed.
    """
    settings = settings or get_settings()
    db = SessionLocal()
    try:
        reap_abandoned_jobs(db, settings)
        semantic_jobs.reap_abandoned_semantic_jobs(db, settings)

        processed = False

        job = claim_next_job(db, settings)
        if job is not None:
            repository = db.get(Repository, job.repository_id)
            ingestion.process_ingestion_job(db, job, repository, settings)
            processed = True

        generation_job = semantic_jobs.claim_next_semantic_job(db, settings)
        if generation_job is not None:
            semantic_jobs.process_semantic_job(db, generation_job, settings)
            processed = True

        return processed
    finally:
        db.close()


def run_forever() -> None:  # pragma: no cover - thin loop around run_once
    configure_logging()
    settings = get_settings()
    signal.signal(signal.SIGTERM, _handle_shutdown_signal)
    signal.signal(signal.SIGINT, _handle_shutdown_signal)

    logger.info("Worker starting", extra=log_extra(worker_id=settings.worker_id))

    last_sweep = 0.0
    sweep_interval = max(settings.workspace_retention_hours * 3600 / 4, 60)

    while not _shutdown_requested:
        processed = run_once(settings)
        if not processed:
            time.sleep(settings.worker_poll_interval_seconds)

        now = time.monotonic()
        if now - last_sweep > sweep_interval:
            workspace.sweep_expired_workspaces(settings)
            last_sweep = now

    logger.info("Worker shutting down", extra=log_extra(worker_id=settings.worker_id))
