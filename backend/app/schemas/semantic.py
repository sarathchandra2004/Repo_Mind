"""Pydantic schemas for Phase 3A semantic explanations.

Two families:
  - `SemanticExplanationDraft`/`ExplanationClaimDraft`: the schema the LLM
    is asked to produce (passed to generate_structured as its
    `response_model`). Deliberately excludes target_node_id/repository_id/
    commit_sha/provider/timestamp/validation_status — those are supplied
    and verified by the generation service afterward, never trusted from
    model output.
  - `EvidenceReference`/`SemanticExplanationClaim`/`SemanticExplanation`:
    the persisted/API-facing shapes, built by the generation service from
    a validated draft plus metadata only the service controls.

There is deliberately no single "purpose: str" / "behavior: str" field at
the top level. The user's required content (purpose, responsibilities,
behavior, implementation logic, inputs, outputs, side effects, edge
cases) is exactly `ClaimCategory`'s vocabulary — each one is expressed as
one or more claims, each carrying its OWN evidence classification and
references, per the Phase 3A requirement that an entire explanation must
never be assigned a single blanket classification.
"""
from __future__ import annotations

from datetime import datetime
from uuid import UUID

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.enums import (
    ClaimCategory,
    EvidenceClassification,
    SemanticGenerationJobStatus,
    SemanticValidationStatus,
    VerificationStatus,
)


class EvidenceReference(BaseModel):
    """A structural pointer into the analyzed snapshot. Passing structural
    validation (app/services/semantic/validation.py) means "this file/
    line/symbol/commit combination exists in the analyzed snapshot" — it
    does NOT mean the referenced content actually supports the claim it's
    attached to; that would require a further content-level check this
    phase does not perform.
    """

    model_config = ConfigDict(from_attributes=True)

    file_path: str
    start_line: int | None = None
    end_line: int | None = None
    symbol: str | None = None


class ExplanationClaimDraft(BaseModel):
    """One claim exactly as emitted by the model, before persistence."""

    category: ClaimCategory
    text: str = Field(min_length=1, max_length=2000)
    evidence_classification: EvidenceClassification
    evidence_references: list[EvidenceReference] = Field(default_factory=list)


class SemanticExplanationDraft(BaseModel):
    """The structured-output schema requested from the LLM for a single
    target node.
    """

    claims: list[ExplanationClaimDraft] = Field(min_length=1)

    @model_validator(mode="after")
    def _require_core_categories(self) -> "SemanticExplanationDraft":
        present = {claim.category for claim in self.claims}
        missing = {ClaimCategory.PURPOSE, ClaimCategory.BEHAVIOR} - present
        if missing:
            raise ValueError(
                "missing required claim categories: " + ", ".join(sorted(c.value for c in missing))
            )
        return self


class SemanticExplanationClaim(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    category: ClaimCategory
    text: str
    evidence_classification: EvidenceClassification
    evidence_references: list[EvidenceReference]

    llm_evidence_classification: EvidenceClassification | None = None
    """The classification exactly as the model emitted it, present only
    when Phase 3B's verification layers downgraded `evidence_classification`
    from it — see app/models/semantic_explanation.py's matching column.
    """
    verification_status: VerificationStatus = VerificationStatus.UNVERIFIED
    verification_notes: list[str] = Field(default_factory=list)


class ClaimVerificationItem(BaseModel):
    """One claim's outcome from Phase 3B's Layer 3 (bounded, LLM-based
    skeptical evidence review) — a best-effort check, not proof. The model
    is asked to actively try to refute each claim against the same
    bounded function context used to generate it.
    """

    claim_index: int = Field(ge=0)
    """Index into the SemanticExplanationDraft.claims list this verdict applies to."""
    verdict: Literal["supported", "unsupported", "contradicted"]
    notes: str = Field(default="", max_length=1000)


class ClaimVerificationResult(BaseModel):
    """The structured-output schema requested from the LLM for Layer 3,
    covering every claim in one explanation in a single call.
    """

    verifications: list[ClaimVerificationItem] = Field(min_length=1)


class SemanticExplanation(BaseModel):
    """Persisted/API-facing shape of one generation attempt for one node."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    target_node_id: UUID
    repository_id: UUID
    analysis_job_id: UUID
    commit_sha: str

    claims: list[SemanticExplanationClaim]

    provider: str
    model: str
    validation_status: SemanticValidationStatus
    validation_errors: list[str]
    is_current: bool
    generated_at: datetime

    input_tokens: int | None = None
    output_tokens: int | None = None
    estimated_cost_usd: float | None = None


class SemanticGenerationJob(BaseModel):
    """Persisted/API-facing shape of one Phase 3B background generation
    request (app/models/semantic_generation_job.py).
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    target_node_id: UUID
    repository_id: UUID
    analysis_job_id: UUID
    requested_commit_sha: str
    status: SemanticGenerationJobStatus
    resulting_explanation_id: UUID | None = None
    error_code: str | None = None
    error_message: str | None = None
    requested_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None


class PaginatedSemanticExplanations(BaseModel):
    items: list[SemanticExplanation]
    total: int
    limit: int
    offset: int
