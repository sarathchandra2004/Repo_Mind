import enum
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class AnalysisJobStatus(str, enum.Enum):
    """Full lifecycle per docs/DATA_MODEL.md.

    Phase 1 only produces/consumes QUEUED, INGESTING, READY, and FAILED.
    The remaining values are reserved for later phases; they are defined
    now so the enum type doesn't need a migration when those phases land.
    """

    QUEUED = "queued"
    INGESTING = "ingesting"
    ANALYZING_STRUCTURE = "analyzing_structure"
    ANALYZING_DOCS = "analyzing_docs"
    SYNTHESIZING = "synthesizing"
    CONSTRUCTING_GRAPH = "constructing_graph"
    VALIDATING = "validating"
    READY = "ready"
    FAILED = "failed"


TERMINAL_STATUSES = frozenset({AnalysisJobStatus.READY, AnalysisJobStatus.FAILED})


class AnalysisJob(Base):
    __tablename__ = "analysis_jobs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    repository_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False, index=True
    )

    status: Mapped[AnalysisJobStatus] = mapped_column(
        Enum(
            AnalysisJobStatus,
            name="analysis_job_status",
            native_enum=True,
            # Without this, SQLAlchemy binds/reads using the Python member's
            # *name* (e.g. "INGESTING"), not its str .value ("ingesting").
            # The Postgres enum type (alembic/versions/0001_initial_schema.py)
            # was created with lowercase labels matching .value, so the two
            # must stay in sync or every query against a migrated database
            # fails with "invalid input value for enum" at runtime.
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
        ),
        nullable=False,
        default=AnalysisJobStatus.QUEUED,
        index=True,
    )

    stage_progress: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    """Maps stage name -> ISO timestamp it was entered, for the UI progress display."""

    error_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    claimed_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    commit_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    """Copied from repositories.resolved_commit_sha right after ingestion
    resolves it, so a historical job keeps its own commit even if the
    repository is later re-ingested at a newer commit."""
    analyzer_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    """E.g. "ast-v1". Set when the static-analysis stage starts."""

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    def __repr__(self) -> str:  # pragma: no cover
        return f"<AnalysisJob {self.id} {self.status}>"
