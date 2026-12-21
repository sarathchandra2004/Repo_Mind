from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.models.analysis_job import AnalysisJob, AnalysisJobStatus
from app.models.repository import Repository
from app.schemas.analysis_job import AnalysisJobSummary


class RepositoryCreateRequest(BaseModel):
    url: str = Field(..., description="Public GitHub repository URL, e.g. https://github.com/owner/repo")


class RepositoryCreateResponse(BaseModel):
    repository_id: UUID
    job_id: UUID
    status: AnalysisJobStatus


class RepositoryListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    url: str
    owner: str
    name: str
    default_branch: str | None = None
    reported_size_kb: int | None = None
    resolved_commit_sha: str | None = None
    created_at: datetime
    latest_job: AnalysisJobSummary | None = None

    @classmethod
    def from_repository(cls, repository: Repository, latest_job: AnalysisJob | None) -> "RepositoryListItem":
        data = cls.model_validate(repository)
        data.latest_job = AnalysisJobSummary.model_validate(latest_job) if latest_job else None
        return data


class RepositoryDetail(RepositoryListItem):
    pass
