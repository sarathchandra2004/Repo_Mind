import uuid
from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, Integer, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.enums import StructuralFactType


def _values_callable(enum_cls):
    return [member.value for member in enum_cls]


class StructuralFact(Base):
    """A statement-level fact (branch/loop/try/call/...) inside a node's
    body. Not part of docs/DATA_MODEL.md (nodes/edges are symbol-
    granularity) — a justified, explicitly-anticipated extension; see the
    Phase 2 plan's Context section.
    """

    __tablename__ = "structural_facts"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    analysis_job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("analysis_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    repository_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    node_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("nodes.id", ondelete="CASCADE"), nullable=True, index=True
    )
    """NULL means module-level — not inside any function/class."""

    fact_type: Mapped[StructuralFactType] = mapped_column(
        Enum(StructuralFactType, name="fact_type", native_enum=True, values_callable=_values_callable),
        nullable=False,
        index=True,
    )

    start_line: Mapped[int] = mapped_column(Integer, nullable=False)
    end_line: Mapped[int] = mapped_column(Integer, nullable=False)

    expression: Mapped[str | None] = mapped_column(Text, nullable=True)
    """ast.unparse output, truncated to 500 chars."""

    metadata_: Mapped[dict] = mapped_column("metadata", JSONB, nullable=False, default=dict)
    """Fact-type-specific extra fields, e.g. try -> {handler_types,
    has_finally, has_else}, for -> {target, iter}, call -> {callee_repr,
    arg_count}.
    """

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    def __repr__(self) -> str:  # pragma: no cover
        return f"<StructuralFact {self.fact_type} {self.start_line}-{self.end_line}>"
