from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import EdgeType, EvidenceClassification, ResolutionStatus


class EdgeSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    analysis_job_id: UUID
    repository_id: UUID
    src_node_id: UUID
    dst_node_id: UUID | None = None
    type: EdgeType
    evidence_classification: EvidenceClassification
    confidence: float | None = None
    resolution_status: ResolutionStatus
    start_line: int | None = None
    end_line: int | None = None
    metadata: dict = Field(validation_alias="metadata_", serialization_alias="metadata")
    created_at: datetime
