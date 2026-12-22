"""semantic explanations: semantic_explanations, semantic_explanation_claims

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-21

"""
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0003"
down_revision: Union[str, None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

semantic_validation_status = postgresql.ENUM(
    "valid",
    "rejected_schema",
    "rejected_evidence",
    "rejected_source_reference",
    "provider_error",
    name="semantic_validation_status",
)

claim_category = postgresql.ENUM(
    "purpose",
    "responsibility",
    "behavior",
    "input",
    "output",
    "side_effect",
    "edge_case",
    "implementation_logic",
    name="claim_category",
)


def upgrade() -> None:
    bind = op.get_bind()
    semantic_validation_status.create(bind, checkfirst=True)
    claim_category.create(bind, checkfirst=True)

    op.create_table(
        "semantic_explanations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("analysis_job_id", sa.Uuid(), nullable=False),
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column("target_node_id", sa.Uuid(), nullable=False),
        sa.Column("commit_sha", sa.String(length=64), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=255), nullable=False),
        sa.Column(
            "validation_status",
            postgresql.ENUM(
                "valid",
                "rejected_schema",
                "rejected_evidence",
                "rejected_source_reference",
                "provider_error",
                name="semantic_validation_status",
                create_type=False,
            ),
            nullable=False,
        ),
        sa.Column("validation_errors", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("is_current", sa.Boolean(), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("estimated_cost_usd", sa.Float(), nullable=True),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["analysis_job_id"], ["analysis_jobs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["target_node_id"], ["nodes.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_semantic_explanations_analysis_job_id", "semantic_explanations", ["analysis_job_id"])
    op.create_index("ix_semantic_explanations_repository_id", "semantic_explanations", ["repository_id"])
    op.create_index("ix_semantic_explanations_target_node_id", "semantic_explanations", ["target_node_id"])
    op.create_index("ix_semantic_explanations_validation_status", "semantic_explanations", ["validation_status"])
    op.create_index("ix_semantic_explanations_is_current", "semantic_explanations", ["is_current"])
    # At most one "current" explanation per node: a partial unique index
    # (not a table-level UNIQUE constraint) because is_current=False rows
    # for the same node must coexist as history.
    op.create_index(
        "uq_semantic_explanations_current_per_node",
        "semantic_explanations",
        ["target_node_id"],
        unique=True,
        postgresql_where=sa.text("is_current"),
    )

    op.create_table(
        "semantic_explanation_claims",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("semantic_explanation_id", sa.Uuid(), nullable=False),
        sa.Column(
            "category",
            postgresql.ENUM(
                "purpose",
                "responsibility",
                "behavior",
                "input",
                "output",
                "side_effect",
                "edge_case",
                "implementation_logic",
                name="claim_category",
                create_type=False,
            ),
            nullable=False,
        ),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column(
            "evidence_classification",
            postgresql.ENUM(
                "documented",
                "confirmed_by_code",
                "inferred",
                "unknown",
                name="evidence_classification",
                create_type=False,
            ),
            nullable=False,
        ),
        sa.Column("evidence_references", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["semantic_explanation_id"], ["semantic_explanations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_semantic_explanation_claims_semantic_explanation_id",
        "semantic_explanation_claims",
        ["semantic_explanation_id"],
    )
    op.create_index("ix_semantic_explanation_claims_category", "semantic_explanation_claims", ["category"])
    op.create_index(
        "ix_semantic_explanation_claims_evidence_classification",
        "semantic_explanation_claims",
        ["evidence_classification"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_semantic_explanation_claims_evidence_classification", table_name="semantic_explanation_claims"
    )
    op.drop_index("ix_semantic_explanation_claims_category", table_name="semantic_explanation_claims")
    op.drop_index(
        "ix_semantic_explanation_claims_semantic_explanation_id", table_name="semantic_explanation_claims"
    )
    op.drop_table("semantic_explanation_claims")

    op.drop_index("uq_semantic_explanations_current_per_node", table_name="semantic_explanations")
    op.drop_index("ix_semantic_explanations_is_current", table_name="semantic_explanations")
    op.drop_index("ix_semantic_explanations_validation_status", table_name="semantic_explanations")
    op.drop_index("ix_semantic_explanations_target_node_id", table_name="semantic_explanations")
    op.drop_index("ix_semantic_explanations_repository_id", table_name="semantic_explanations")
    op.drop_index("ix_semantic_explanations_analysis_job_id", table_name="semantic_explanations")
    op.drop_table("semantic_explanations")

    claim_category.drop(op.get_bind(), checkfirst=True)
    semantic_validation_status.drop(op.get_bind(), checkfirst=True)
