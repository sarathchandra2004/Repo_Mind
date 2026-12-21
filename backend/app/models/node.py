import uuid
from datetime import datetime

from sqlalchemy import DateTime, Enum, Float, ForeignKey, String, Text, func
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.enums import EvidenceClassification, NodeType, VerificationStatus


def _values_callable(enum_cls):
    return [member.value for member in enum_cls]


class Node(Base):
    """A symbol-granularity unit (file/class/function/method/test in
    Phase 2; conceptual types added in Phase 3+). See
    docs/DATA_MODEL.md §3 `nodes` and the Phase 2 plan's DB section for
    why this references `analysis_job_id` rather than a not-yet-built
    `analysis_runs` table.
    """

    __tablename__ = "nodes"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    analysis_job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("analysis_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    repository_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False, index=True
    )

    type: Mapped[NodeType] = mapped_column(
        Enum(NodeType, name="node_type", native_enum=True, values_callable=_values_callable),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)

    purpose: Mapped[str | None] = mapped_column(Text, nullable=True)
    """Always NULL in Phase 2 — populated by Phase 3 synthesis."""
    responsibilities: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    """Always empty in Phase 2 — populated by Phase 3 synthesis."""
    explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    """Always NULL in Phase 2 — populated by Phase 3 synthesis."""

    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("nodes.id", ondelete="CASCADE"), nullable=True, index=True
    )

    evidence_classification: Mapped[EvidenceClassification] = mapped_column(
        Enum(
            EvidenceClassification,
            name="evidence_classification",
            native_enum=True,
            values_callable=_values_callable,
        ),
        nullable=False,
        default=EvidenceClassification.CONFIRMED_BY_CODE,
    )
    verification_status: Mapped[VerificationStatus] = mapped_column(
        Enum(
            VerificationStatus,
            name="verification_status",
            native_enum=True,
            values_callable=_values_callable,
        ),
        nullable=False,
        default=VerificationStatus.UNVERIFIED,
    )
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    """Always NULL in Phase 2 — only populated for `inferred` claims later."""

    metadata_: Mapped[dict] = mapped_column("metadata", JSONB, nullable=False, default=dict)
    """Phase 2's structural sub-shape: qualified_name, parameters,
    return_annotation, decorators, base_classes, is_async, docstring, and
    for file nodes line_count/size_bytes/parse_status/parse_error_message/
    parse_error_line. Named `metadata_` in Python since `metadata` is
    reserved on declarative models; the DB column itself is `metadata`.
    """

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Node {self.type} {self.name}>"
