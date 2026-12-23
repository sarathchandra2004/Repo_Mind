import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Enum, Float, ForeignKey, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.enums import (
    ClaimCategory,
    EvidenceClassification,
    SemanticValidationStatus,
    VerificationStatus,
)


def _values_callable(enum_cls):
    return [member.value for member in enum_cls]


class SemanticExplanation(Base):
    """One generation attempt of an LLM-produced explanation for a single
    node. Not in docs/DATA_MODEL.md (which only sketches a flat
    `semantic_summaries` table) — a justified Phase 3A extension, same
    precedent as `structural_facts` in Phase 2: per-claim evidence
    tracking needs its own child table (`SemanticExplanationClaim`)
    rather than overloading `Node.purpose`/`.explanation`.

    Supports regeneration/versioning: a node can have many rows here
    across repeated generation attempts, but at most one with
    `is_current=True` (enforced by a partial unique index in the
    migration) — regenerating does not delete history, it supersedes it.
    """

    __tablename__ = "semantic_explanations"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)

    analysis_job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("analysis_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    repository_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    target_node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("nodes.id", ondelete="CASCADE"), nullable=False, index=True
    )

    commit_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    """The commit this explanation was generated against — must match the
    target node's analysis_job.commit_sha (checked by validation.py); a
    row generated against a stale commit is a correctness bug, not just
    staleness.
    """

    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(255), nullable=False)

    validation_status: Mapped[SemanticValidationStatus] = mapped_column(
        Enum(
            SemanticValidationStatus,
            name="semantic_validation_status",
            native_enum=True,
            values_callable=_values_callable,
        ),
        nullable=False,
        default=SemanticValidationStatus.VALID,
        index=True,
    )
    validation_errors: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    """Human-readable reasons when validation_status != VALID. Empty on success."""

    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    """Exactly one row per target_node_id may have is_current=True — see
    the partial unique index in the migration. Regeneration sets the
    previous current row's flag to False in the same transaction rather
    than deleting it.
    """

    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    estimated_cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    """NULL whenever usage or pricing is unknown — never fabricated (see
    app/services/llm/pricing.py).
    """

    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    claims: Mapped[list["SemanticExplanationClaim"]] = relationship(
        back_populates="explanation", cascade="all, delete-orphan", order_by="SemanticExplanationClaim.created_at"
    )

    def __repr__(self) -> str:  # pragma: no cover
        return f"<SemanticExplanation node={self.target_node_id} current={self.is_current}>"


class SemanticExplanationClaim(Base):
    """A single substantive claim within a SemanticExplanation, carrying
    its own evidence classification and references — per Phase 3A's
    explicit requirement that an entire explanation must never be
    assigned one blanket classification.
    """

    __tablename__ = "semantic_explanation_claims"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    semantic_explanation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("semantic_explanations.id", ondelete="CASCADE"), nullable=False, index=True
    )

    category: Mapped[ClaimCategory] = mapped_column(
        Enum(ClaimCategory, name="claim_category", native_enum=True, values_callable=_values_callable),
        nullable=False,
        index=True,
    )
    text: Mapped[str] = mapped_column(Text, nullable=False)

    evidence_classification: Mapped[EvidenceClassification] = mapped_column(
        Enum(
            EvidenceClassification,
            name="evidence_classification",
            native_enum=True,
            values_callable=_values_callable,
        ),
        nullable=False,
        index=True,
    )

    evidence_references: Mapped[list[dict]] = mapped_column(JSONB, nullable=False, default=list)
    """List of {file_path, start_line, end_line, symbol} dicts — see
    app/schemas/semantic.py's EvidenceReference. Stored as JSONB rather
    than normalized into a 4th table per the "avoid redundant storage"
    instruction; evidence_classification stays a first-class, indexed
    column precisely so it remains a WHERE clause, not just data buried
    in this JSON.
    """

    llm_evidence_classification: Mapped[EvidenceClassification | None] = mapped_column(
        Enum(
            EvidenceClassification,
            name="evidence_classification",
            native_enum=True,
            values_callable=_values_callable,
            create_type=False,
        ),
        nullable=True,
    )
    """The classification exactly as the model emitted it, preserved only
    when Phase 3B's verification layers (app/services/semantic/
    deterministic_checks.py, claim_verification.py) downgrade
    `evidence_classification` from it. NULL means the final value is
    unchanged from what the model originally produced — never upgraded,
    only held or downgraded (see generation.py's merge step).
    """

    verification_status: Mapped[VerificationStatus] = mapped_column(
        Enum(
            VerificationStatus,
            name="verification_status",
            native_enum=True,
            values_callable=_values_callable,
        ),
        nullable=False,
        default=VerificationStatus.UNVERIFIED,
        server_default=VerificationStatus.UNVERIFIED.value,
        index=True,
    )
    """Outcome of Phase 3B's Layer 2 (deterministic fact-check) + Layer 3
    (LLM evidence review) passes, merged: AUTO_VALIDATED (passed both
    applicable checks), CONTRADICTED (either layer actively refuted it),
    or UNVERIFIED (no applicable deterministic rule and Layer 3 did not
    run or did not reach this claim — never means "passed", only "not
    checked"). STALE is reserved, unused by this phase. Only ever set for
    claims belonging to a VALID (Layer-1-passing) draft; claims rejected
    at Layer 1 keep the UNVERIFIED default.
    """

    verification_notes: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    """Human-readable reasons from Layers 2/3, mirroring
    SemanticExplanation.validation_errors's pattern. Empty when
    verification_status is UNVERIFIED.
    """

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    explanation: Mapped[SemanticExplanation] = relationship(back_populates="claims")

    def __repr__(self) -> str:  # pragma: no cover
        return f"<SemanticExplanationClaim {self.category} {self.evidence_classification}>"
