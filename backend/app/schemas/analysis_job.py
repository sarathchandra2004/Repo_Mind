from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.models.analysis_job import AnalysisJobStatus


class AnalysisJobSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    repository_id: UUID
    status: AnalysisJobStatus
    stage_progress: dict
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
