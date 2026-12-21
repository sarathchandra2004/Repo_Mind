import uuid
from datetime import datetime

from sqlalchemy import DateTime, Enum, Float, ForeignKey, Integer, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.enums import EdgeType, EvidenceClassification, ResolutionStatus


def _values_callable(enum_cls):
    return [member.value for member in enum_cls]


class Edge(Base):
    """A directed structural relationship between two nodes. See
    docs/DATA_MODEL.md §3 `edges`. Phase 2 only ever writes
    DEPENDS_ON/CALLS/TESTED_BY — CONTAINS is intentionally never
    materialized here (see Node.parent_id and the Phase 2 plan).
    """

    __tablename__ = "edges"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    analysis_job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("analysis_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    repository_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False, index=True
    )

    src_node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("nodes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    dst_node_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("nodes.id", ondelete="CASCADE"), nullable=True, index=True
    )
    """NULL when the edge's target couldn't be resolved to a known node
    (resolution_status=unresolved/ambiguous) — the target is still
    recorded as text in metadata.target_reference.
    """

    type: Mapped[EdgeType] = mapped_column(
        Enum(EdgeType, name="edge_type", native_enum=True, values_callable=_values_callable),
        nullable=False,
        index=True,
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
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    """Always NULL in Phase 2."""

    resolution_status: Mapped[ResolutionStatus] = mapped_column(
        Enum(
            ResolutionStatus,
            name="resolution_status",
            native_enum=True,
            values_callable=_values_callable,
        ),
        nullable=False,
        default=ResolutionStatus.UNRESOLVED,
        index=True,
    )

    start_line: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_line: Mapped[int | None] = mapped_column(Integer, nullable=True)

    metadata_: Mapped[dict] = mapped_column("metadata", JSONB, nullable=False, default=dict)
    """target_reference (always populated, even when unresolved),
    dependency_kind (for DEPENDS_ON: import|inheritance|decorator), and a
    free-text evidence note.
    """

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Edge {self.type} {self.src_node_id}->{self.dst_node_id}>"
