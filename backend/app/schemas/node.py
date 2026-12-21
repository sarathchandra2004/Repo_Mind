from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import EvidenceClassification, NodeType, VerificationStatus


class NodeSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    analysis_job_id: UUID
    repository_id: UUID
    type: NodeType
    name: str
    parent_id: UUID | None = None
    relative_path: str | None = None
    """Repository-relative path of the file this node belongs to (every
    node's metadata carries this, not just file nodes) — lets callers
    disambiguate same-named files/symbols in different directories
    without a separate per-node detail request.
    """
    evidence_classification: EvidenceClassification
    verification_status: VerificationStatus
    created_at: datetime


class NodeDetail(NodeSummary):
    purpose: str | None = None
    responsibilities: list[str]
    explanation: str | None = None
    confidence: float | None = None
    metadata: dict = Field(validation_alias="metadata_", serialization_alias="metadata")
    updated_at: datetime
