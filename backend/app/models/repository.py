import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class Repository(Base):
    """A GitHub repository RepoMind has been asked to ingest.

    Columns beyond Phase 1's needs (per docs/DATA_MODEL.md `repositories`)
    are intentionally not yet present; they are added when the phase that
    needs them lands, rather than speculatively now.
    """

    __tablename__ = "repositories"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)

    url: Mapped[str] = mapped_column(Text, nullable=False)
    """Canonical https://github.com/<owner>/<repo> form, as validated at submission time."""

    owner: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)

    slug: Mapped[str] = mapped_column(String(511), nullable=False, unique=True, index=True)
    """lower(owner)/lower(name) — used to deduplicate repeated submissions of the same repo."""

    default_branch: Mapped[str | None] = mapped_column(String(255), nullable=True)
    reported_size_kb: Mapped[int | None] = mapped_column(Integer, nullable=True)
    """Size reported by the GitHub API before any clone is attempted."""

    is_private: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    resolved_commit_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    workspace_path: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Repository {self.slug}>"
