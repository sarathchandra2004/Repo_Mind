"""Phase 3B API: enqueue/poll/read function-level semantic explanations.

Only synchronous, enqueue-time failures (node not found, node is not a
function/method) become HTTP errors here. Everything that can go wrong
once a job is claimed by the worker (provider failures, missing source,
verification failures) is caught inside
app/services/semantic/jobs.py::process_semantic_job and written to the
job row instead — never raised through this router.
"""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import (
    AnalysisJobNotFoundError,
    NodeNotFoundError,
    RepositoryNotFoundError,
    SemanticExplanationNotFoundError,
    SemanticGenerationJobNotFoundError,
)
from app.database import get_db
from app.models import AnalysisJob, Node, Repository
from app.models.enums import SemanticValidationStatus
from app.models.semantic_explanation import SemanticExplanation as SemanticExplanationModel
from app.models.semantic_generation_job import SemanticGenerationJob as SemanticGenerationJobModel
from app.schemas.semantic import (
    PaginatedSemanticExplanations,
    SemanticExplanation,
    SemanticGenerationJob,
)
from app.services.semantic import jobs as semantic_jobs

router = APIRouter(prefix="/api/v1", tags=["semantic"])


class ExplanationRequest(BaseModel):
    force: bool = False


def _get_node(db: Session, node_id: UUID) -> Node:
    node = db.get(Node, node_id)
    if node is None:
        raise NodeNotFoundError(f"Node {node_id} was not found.")
    return node


def _get_analysis_job_for_node(db: Session, node: Node) -> AnalysisJob:
    analysis_job = db.get(AnalysisJob, node.analysis_job_id)
    if analysis_job is None:
        raise AnalysisJobNotFoundError(f"Analysis job for node {node.id} was not found.")
    return analysis_job


@router.post("/nodes/{node_id}/explanations", response_model=SemanticGenerationJob)
def request_explanation(
    node_id: UUID,
    body: ExplanationRequest = ExplanationRequest(),
    db: Session = Depends(get_db),
) -> SemanticGenerationJob:
    node = _get_node(db, node_id)
    analysis_job = _get_analysis_job_for_node(db, node)
    repository = db.get(Repository, node.repository_id)
    if repository is None:
        raise RepositoryNotFoundError(f"Repository for node {node_id} was not found.")

    generation_job = semantic_jobs.enqueue_generation_job(
        db, node=node, job=analysis_job, repository=repository, force=body.force
    )
    return SemanticGenerationJob.model_validate(generation_job)


@router.get("/nodes/{node_id}/explanations/jobs/{job_id}", response_model=SemanticGenerationJob)
def get_explanation_job(node_id: UUID, job_id: UUID, db: Session = Depends(get_db)) -> SemanticGenerationJob:
    _get_node(db, node_id)
    generation_job = db.get(SemanticGenerationJobModel, job_id)
    if generation_job is None or generation_job.target_node_id != node_id:
        raise SemanticGenerationJobNotFoundError(
            f"Semantic generation job {job_id} was not found for node {node_id}."
        )
    return SemanticGenerationJob.model_validate(generation_job)


@router.get("/nodes/{node_id}/explanation", response_model=SemanticExplanation)
def get_current_explanation(node_id: UUID, db: Session = Depends(get_db)) -> SemanticExplanation:
    _get_node(db, node_id)
    explanation = db.scalars(
        select(SemanticExplanationModel).where(
            SemanticExplanationModel.target_node_id == node_id,
            SemanticExplanationModel.is_current.is_(True),
            SemanticExplanationModel.validation_status == SemanticValidationStatus.VALID,
        )
    ).first()
    if explanation is None:
        raise SemanticExplanationNotFoundError(f"No current semantic explanation exists for node {node_id}.")
    return SemanticExplanation.model_validate(explanation)


@router.get("/nodes/{node_id}/explanations", response_model=PaginatedSemanticExplanations)
def list_explanations(
    node_id: UUID,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> PaginatedSemanticExplanations:
    _get_node(db, node_id)

    total = (
        db.scalar(
            select(func.count())
            .select_from(SemanticExplanationModel)
            .where(SemanticExplanationModel.target_node_id == node_id)
        )
        or 0
    )
    rows = db.scalars(
        select(SemanticExplanationModel)
        .where(SemanticExplanationModel.target_node_id == node_id)
        .order_by(SemanticExplanationModel.generated_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()

    return PaginatedSemanticExplanations(
        items=[SemanticExplanation.model_validate(e) for e in rows],
        total=total,
        limit=limit,
        offset=offset,
    )
