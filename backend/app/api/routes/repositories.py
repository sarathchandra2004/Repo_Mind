from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.errors import RepositoryNotFoundError
from app.database import get_db
from app.models import AnalysisJob, AnalysisJobStatus, Repository
from app.schemas.repository import (
    RepositoryCreateRequest,
    RepositoryCreateResponse,
    RepositoryDetail,
    RepositoryListItem,
)
from app.services.url_validation import parse_github_url

router = APIRouter(prefix="/api/v1/repositories", tags=["repositories"])


def _latest_job(db: Session, repository_id: UUID) -> AnalysisJob | None:
    return db.scalar(
        select(AnalysisJob)
        .where(AnalysisJob.repository_id == repository_id)
        .order_by(AnalysisJob.created_at.desc())
        .limit(1)
    )


@router.post("", response_model=RepositoryCreateResponse, status_code=status.HTTP_202_ACCEPTED)
def create_repository(
    payload: RepositoryCreateRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> RepositoryCreateResponse:
    """Validate the URL, register (or reuse) the repository, and enqueue an
    ingestion job. Cloning happens asynchronously in the worker process —
    this endpoint returns a job id immediately rather than blocking.
    """
    ref = parse_github_url(payload.url, settings)

    repository = db.scalar(select(Repository).where(Repository.slug == ref.slug))
    if repository is None:
        repository = Repository(url=ref.canonical_url, owner=ref.owner, name=ref.name, slug=ref.slug)
        db.add(repository)
        db.flush()

    job = AnalysisJob(repository_id=repository.id, status=AnalysisJobStatus.QUEUED)
    db.add(job)
    db.commit()
    db.refresh(job)

    return RepositoryCreateResponse(repository_id=repository.id, job_id=job.id, status=job.status)


@router.get("", response_model=list[RepositoryListItem])
def list_repositories(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[RepositoryListItem]:
    repositories = db.scalars(
        select(Repository).order_by(Repository.created_at.desc()).limit(limit).offset(offset)
    ).all()
    return [
        RepositoryListItem.from_repository(repo, _latest_job(db, repo.id)) for repo in repositories
    ]


@router.get("/{repository_id}", response_model=RepositoryDetail)
def get_repository(repository_id: UUID, db: Session = Depends(get_db)) -> RepositoryDetail:
    repository = db.get(Repository, repository_id)
    if repository is None:
        raise RepositoryNotFoundError(f"Repository {repository_id} was not found.")
    return RepositoryDetail.from_repository(repository, _latest_job(db, repository.id))
