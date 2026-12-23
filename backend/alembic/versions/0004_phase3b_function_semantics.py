"""Phase 3B function-level semantics: new claim categories, per-claim
verification fields, semantic_generation_jobs

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-22

"""
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0004"
down_revision: Union[str, None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_NEW_CLAIM_CATEGORIES = ("condition", "algorithm", "error_handling", "relationship")

verification_status = postgresql.ENUM(
    "unverified",
    "auto_validated",
    "contradicted",
    "stale",
    name="verification_status",
)

semantic_generation_job_status = postgresql.ENUM(
    "queued",
    "running",
    "succeeded",
    "failed",
    name="semantic_generation_job_status",
)


def upgrade() -> None:
    bind = op.get_bind()

    # PG12+ allows ADD VALUE inside a transaction block as long as the new
    # label isn't *used* by a statement in the same transaction — true
    # here, since nothing below references these labels. One statement
    # per label (ADD VALUE does not accept a list).
    for category in _NEW_CLAIM_CATEGORIES:
        op.execute(f"ALTER TYPE claim_category ADD VALUE IF NOT EXISTS '{category}'")

    verification_status.create(bind, checkfirst=True)
    semantic_generation_job_status.create(bind, checkfirst=True)

    op.add_column(
        "semantic_explanation_claims",
        sa.Column(
            "llm_evidence_classification",
            postgresql.ENUM(
                "documented",
                "confirmed_by_code",
                "inferred",
                "unknown",
                name="evidence_classification",
                create_type=False,
            ),
            nullable=True,
        ),
    )
    op.add_column(
        "semantic_explanation_claims",
        sa.Column(
            "verification_status",
            postgresql.ENUM(
                "unverified",
                "auto_validated",
                "contradicted",
                "stale",
                name="verification_status",
                create_type=False,
            ),
            nullable=False,
            server_default="unverified",
        ),
    )
    op.add_column(
        "semantic_explanation_claims",
        sa.Column(
            "verification_notes",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default="{}",
        ),
    )
    op.create_index(
        "ix_semantic_explanation_claims_verification_status",
        "semantic_explanation_claims",
        ["verification_status"],
    )

    op.create_table(
        "semantic_generation_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("target_node_id", sa.Uuid(), nullable=False),
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column("analysis_job_id", sa.Uuid(), nullable=False),
        sa.Column("requested_commit_sha", sa.String(length=64), nullable=False),
        sa.Column(
            "status",
            postgresql.ENUM(
                "queued",
                "running",
                "succeeded",
                "failed",
                name="semantic_generation_job_status",
                create_type=False,
            ),
            nullable=False,
        ),
        sa.Column("resulting_explanation_id", sa.Uuid(), nullable=True),
        sa.Column("error_code", sa.String(length=128), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("claimed_by", sa.String(length=255), nullable=True),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("requested_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            onupdate=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["target_node_id"], ["nodes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["analysis_job_id"], ["analysis_jobs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["resulting_explanation_id"], ["semantic_explanations.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_semantic_generation_jobs_target_node_id", "semantic_generation_jobs", ["target_node_id"])
    op.create_index("ix_semantic_generation_jobs_repository_id", "semantic_generation_jobs", ["repository_id"])
    op.create_index("ix_semantic_generation_jobs_analysis_job_id", "semantic_generation_jobs", ["analysis_job_id"])
    op.create_index("ix_semantic_generation_jobs_status", "semantic_generation_jobs", ["status"])


def downgrade() -> None:
    op.drop_index("ix_semantic_generation_jobs_status", table_name="semantic_generation_jobs")
    op.drop_index("ix_semantic_generation_jobs_analysis_job_id", table_name="semantic_generation_jobs")
    op.drop_index("ix_semantic_generation_jobs_repository_id", table_name="semantic_generation_jobs")
    op.drop_index("ix_semantic_generation_jobs_target_node_id", table_name="semantic_generation_jobs")
    op.drop_table("semantic_generation_jobs")
    semantic_generation_job_status.drop(op.get_bind(), checkfirst=True)

    op.drop_index(
        "ix_semantic_explanation_claims_verification_status", table_name="semantic_explanation_claims"
    )
    op.drop_column("semantic_explanation_claims", "verification_notes")
    op.drop_column("semantic_explanation_claims", "verification_status")
    op.drop_column("semantic_explanation_claims", "llm_evidence_classification")
    verification_status.drop(op.get_bind(), checkfirst=True)

    # The 4 claim_category labels added in upgrade() are intentionally
    # NOT removed here: Postgres has no ALTER TYPE ... DROP VALUE, and
    # removing a label requires recreating the whole enum type (and
    # every column/index that uses it) — out of proportion for a
    # downgrade path. Any row still using one of these labels would
    # block a full type-recreation downgrade anyway. Documented
    # limitation, consistent with Postgres's own enum model.
