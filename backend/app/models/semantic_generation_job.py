import uuid
from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models.enums import SemanticGenerationJobStatus

TERMINAL_SEMANTIC_JOB_STATUSES = frozenset(
    {SemanticGenerationJobStatus.SUCCEEDED, SemanticGenerationJobStatus.FAILED}
)


class SemanticGenerationJob(Base):
    """A Phase 3B background request to (re)generate one Node's semantic
    explanation. Deliberately separate from AnalysisJob — this targets a
    single Node, not a repository ingestion run — but reuses the same
    claim/poll pattern (app/worker/runner.py, app/services/semantic/
    jobs.py) against this table instead of `analysis_jobs`.
    """

    __tablename__ = "semantic_generation_jobs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)

    target_node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("nodes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    repository_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    analysis_job_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("analysis_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )

    requested_commit_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    """Snapshotted from analysis_job.commit_sha at enqueue time, so a job
    already in flight keeps targeting the commit it was created for even
    if the repository is re-ingested while it waits in the queue.
    """

    status: Mapped[SemanticGenerationJobStatus] = mapped_column(
        Enum(
            SemanticGenerationJobStatus,
            name="semantic_generation_job_status",
            native_enum=True,
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
        ),
        nullable=False,
        default=SemanticGenerationJobStatus.QUEUED,
        index=True,
    )

    resulting_explanation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("semantic_explanations.id", ondelete="SET NULL"), nullable=True
    )
    """Set once processing completes, regardless of whether the resulting
    explanation ended up VALID — a persisted PROVIDER_ERROR/REJECTED_*
    explanation row still has an id and is linked here; FAILED is
    reserved for jobs that never reached persistence at all (e.g.
    SourceSnapshotUnavailableError, missing node, dedupe bugs).
    """

    error_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    claimed_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    def __repr__(self) -> str:  # pragma: no cover
        return f"<SemanticGenerationJob {self.id} node={self.target_node_id} {self.status}>"
