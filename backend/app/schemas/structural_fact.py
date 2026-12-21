from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import StructuralFactType


class StructuralFactSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    analysis_job_id: UUID
    repository_id: UUID
    node_id: UUID | None = None
    fact_type: StructuralFactType
    start_line: int
    end_line: int
    expression: str | None = None
    metadata: dict = Field(validation_alias="metadata_", serialization_alias="metadata")
    created_at: datetime
