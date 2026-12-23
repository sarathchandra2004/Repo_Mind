"""Queue and worker-side processing for Phase 3B semantic-generation jobs.

Deliberately separate from app/worker/runner.py's AnalysisJob queue — a
semantic generation job targets one Node, not a whole repository ingestion
run — but reuses the exact same `FOR UPDATE SKIP LOCKED` claim pattern and
claimed_at-timeout reaper so a single polling worker process can drain
both queues without Celery/Redis (docs/TECH_STACK.md).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AppError, UnsupportedNodeTypeError
from app.core.logging import get_logger, log_extra
from app.models import AnalysisJob, Node, Repository, SemanticExplanation
from app.models.enums import NodeType, SemanticGenerationJobStatus, SemanticValidationStatus
from app.models.semantic_generation_job import TERMINAL_SEMANTIC_JOB_STATUSES, SemanticGenerationJob
from app.services.llm.factory import build_provider
from app.services.semantic.function_context import collect_function_context
from app.services.semantic.generation import GenerationError, generate_explanation

logger = get_logger(__name__)

_ACCEPTED_NODE_TYPES = (NodeType.FUNCTION, NodeType.METHOD)


def enqueue_generation_job(
    db: Session,
    *,
    node: Node,
    job: AnalysisJob,
    repository: Repository,
    force: bool = False,
) -> SemanticGenerationJob:
    """Enqueues a semantic-generation job for `node` at `job.commit_sha`,
    deduplicating against in-flight or already-satisfied requests.

    Only FUNCTION/METHOD nodes are accepted (Phase 3B's explicit scope) —
    anything else is rejected before any row is written.
    """
    if node.type not in _ACCEPTED_NODE_TYPES:
        raise UnsupportedNodeTypeError(
            f"Node {node.id} is a {node.type.value}, not a function or method.",
            details={"node_id": str(node.id), "node_type": node.type.value},
        )
    if not job.commit_sha:
        raise UnsupportedNodeTypeError(
            "Analysis job has no recorded commit_sha; cannot enqueue a semantic generation job.",
            details={"analysis_job_id": str(job.id)},
        )

    existing_in_flight = db.scalars(
        select(SemanticGenerationJob).where(
            SemanticGenerationJob.target_node_id == node.id,
            SemanticGenerationJob.requested_commit_sha == job.commit_sha,
            SemanticGenerationJob.status.in_(
                [SemanticGenerationJobStatus.QUEUED, SemanticGenerationJobStatus.RUNNING]
            ),
        )
    ).first()
    if existing_in_flight is not None:
        return existing_in_flight

    if not force:
        current_explanation = db.scalars(
            select(SemanticExplanation).where(
                SemanticExplanation.target_node_id == node.id,
                SemanticExplanation.commit_sha == job.commit_sha,
                SemanticExplanation.is_current.is_(True),
                SemanticExplanation.validation_status == SemanticValidationStatus.VALID,
            )
        ).first()
        if current_explanation is not None:
            short_circuit = SemanticGenerationJob(
                target_node_id=node.id,
                repository_id=repository.id,
                analysis_job_id=job.id,
                requested_commit_sha=job.commit_sha,
                status=SemanticGenerationJobStatus.SUCCEEDED,
                resulting_explanation_id=current_explanation.id,
                started_at=datetime.now(timezone.utc),
                completed_at=datetime.now(timezone.utc),
            )
            db.add(short_circuit)
            db.commit()
            db.refresh(short_circuit)
            return short_circuit

    generation_job = SemanticGenerationJob(
        target_node_id=node.id,
        repository_id=repository.id,
        analysis_job_id=job.id,
        requested_commit_sha=job.commit_sha,
        status=SemanticGenerationJobStatus.QUEUED,
    )
    db.add(generation_job)
    db.commit()
    db.refresh(generation_job)
    return generation_job


def claim_next_semantic_job(db: Session, settings: Settings) -> SemanticGenerationJob | None:
    """Atomically claim the oldest queued semantic generation job, if any.

    Mirrors app/worker/runner.py::claim_next_job's `FOR UPDATE SKIP
    LOCKED` pattern so multiple worker processes can poll both job tables
    concurrently without double-claiming.
    """
    generation_job = db.scalars(
        select(SemanticGenerationJob)
        .where(SemanticGenerationJob.status == SemanticGenerationJobStatus.QUEUED)
        .order_by(SemanticGenerationJob.requested_at)
        .limit(1)
        .with_for_update(skip_locked=True)
    ).first()

    if generation_job is None:
        return None

    generation_job.status = SemanticGenerationJobStatus.RUNNING
    generation_job.claimed_by = settings.worker_id
    generation_job.claimed_at = datetime.now(timezone.utc)
    generation_job.started_at = generation_job.claimed_at
    db.commit()
    db.refresh(generation_job)
    return generation_job


def reap_abandoned_semantic_jobs(db: Session, settings: Settings) -> int:
    """Fail semantic generation jobs whose claim is older than the
    abandonment timeout — the backstop for a worker crashing mid-job.
    Mirrors app/worker/runner.py::reap_abandoned_jobs.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=settings.abandoned_job_timeout_minutes)
    stale_jobs = db.scalars(
        select(SemanticGenerationJob).where(
            SemanticGenerationJob.status == SemanticGenerationJobStatus.RUNNING,
            SemanticGenerationJob.claimed_at.isnot(None),
            SemanticGenerationJob.claimed_at < cutoff,
        )
    ).all()

    for stale_job in stale_jobs:
        stale_job.status = SemanticGenerationJobStatus.FAILED
        stale_job.error_code = "job_abandoned"
        stale_job.error_message = (
            f"Job exceeded the {settings.abandoned_job_timeout_minutes}-minute abandonment "
            "timeout without completing; the worker likely crashed or was killed."
        )
        stale_job.completed_at = datetime.now(timezone.utc)

    if stale_jobs:
        db.commit()
        logger.warning("Reaped abandoned semantic generation jobs", extra=log_extra(count=len(stale_jobs)))

    return len(stale_jobs)


def process_semantic_job(db: Session, generation_job: SemanticGenerationJob, settings: Settings) -> None:
    """Runs one semantic generation job to completion, always leaving it
    in a terminal status (SUCCEEDED/FAILED) — never raises past this
    function, since a worker-internal failure here must not crash the
    poll loop or block other queued jobs.
    """
    assert generation_job.status == SemanticGenerationJobStatus.RUNNING
    try:
        node = db.get(Node, generation_job.target_node_id)
        analysis_job = db.get(AnalysisJob, generation_job.analysis_job_id)
        repository = db.get(Repository, generation_job.repository_id)
        if node is None or analysis_job is None or repository is None:
            raise GenerationError(
                f"Node, AnalysisJob, or Repository referenced by semantic generation job "
                f"{generation_job.id} no longer exists."
            )

        function_context = collect_function_context(
            db, node=node, job=analysis_job, repository=repository, settings=settings
        )
        provider = build_provider(settings)
        explanation = generate_explanation(
            db,
            node=node,
            job=analysis_job,
            repository=repository,
            provider=provider,
            settings=settings,
            commit_sha=generation_job.requested_commit_sha,
            function_context=function_context,
        )

        # generate_explanation() returns normally even when the provider
        # failed or validation rejected the draft — it always persists a
        # row for auditability (see its docstring), but only a row with
        # validation_status == VALID is ever marked is_current and
        # retrievable via GET .../explanation. A job must not report
        # SUCCEEDED unless that's actually true, or the frontend ends up
        # polling a "succeeded" job whose result 404s.
        generation_job.resulting_explanation_id = explanation.id
        if explanation.validation_status == SemanticValidationStatus.VALID and explanation.is_current:
            generation_job.status = SemanticGenerationJobStatus.SUCCEEDED
        else:
            generation_job.status = SemanticGenerationJobStatus.FAILED
            generation_job.error_code = explanation.validation_status.value
            generation_job.error_message = (
                "; ".join(explanation.validation_errors)
                if explanation.validation_errors
                else f"Generated explanation was rejected ({explanation.validation_status.value})."
            )
            logger.warning(
                "Semantic generation produced a non-current explanation; marking job failed",
                extra=log_extra(
                    job_id=str(generation_job.id),
                    explanation_id=str(explanation.id),
                    validation_status=explanation.validation_status.value,
                ),
            )
    except (AppError, GenerationError) as exc:
        logger.warning(
            "Semantic generation job failed",
            extra=log_extra(job_id=str(generation_job.id), error=str(exc)),
        )
        generation_job.status = SemanticGenerationJobStatus.FAILED
        generation_job.error_code = getattr(exc, "code", "generation_error")
        generation_job.error_message = str(exc)
    except Exception:
        # Mirrors app/services/ingestion.py::process_ingestion_job's
        # catch-all: an unexpected error (e.g. a DB failure during
        # generate_explanation's persistence) must still leave the job in
        # a terminal FAILED state rather than propagating out of the
        # worker's poll loop and leaving the job claimed forever.
        db.rollback()
        generation_job.status = SemanticGenerationJobStatus.FAILED
        generation_job.error_code = "internal_error"
        generation_job.error_message = "Unexpected error during semantic explanation generation."
        logger.exception(
            "Unexpected semantic generation job failure", extra=log_extra(job_id=str(generation_job.id))
        )
    finally:
        generation_job.completed_at = datetime.now(timezone.utc)
        db.commit()
