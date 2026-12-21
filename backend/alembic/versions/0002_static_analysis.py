"""static analysis: nodes, edges, structural_facts

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-21

"""
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0002"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

node_type = postgresql.ENUM(
    "repository",
    "subsystem",
    "capability",
    "responsibility",
    "module",
    "algorithm",
    "directory",
    "file",
    "class",
    "function",
    "method",
    "config",
    "test",
    name="node_type",
)

edge_type = postgresql.ENUM(
    "contains",
    "implements",
    "contributes_to",
    "depends_on",
    "calls",
    "configures",
    "tested_by",
    "related_to",
    name="edge_type",
)

evidence_classification = postgresql.ENUM(
    "documented",
    "confirmed_by_code",
    "inferred",
    "unknown",
    name="evidence_classification",
)

verification_status = postgresql.ENUM(
    "unverified",
    "auto_validated",
    "contradicted",
    "stale",
    name="verification_status",
)

resolution_status = postgresql.ENUM(
    "resolved",
    "unresolved",
    "ambiguous",
    name="resolution_status",
)

fact_type = postgresql.ENUM(
    "if",
    "for",
    "while",
    "try",
    "with",
    "raise",
    "return",
    "yield",
    "await",
    "match",
    "assign",
    "call",
    name="fact_type",
)


def upgrade() -> None:
    bind = op.get_bind()
    node_type.create(bind, checkfirst=True)
    edge_type.create(bind, checkfirst=True)
    evidence_classification.create(bind, checkfirst=True)
    verification_status.create(bind, checkfirst=True)
    resolution_status.create(bind, checkfirst=True)
    fact_type.create(bind, checkfirst=True)

    op.add_column("analysis_jobs", sa.Column("commit_sha", sa.String(length=64), nullable=True))
    op.add_column("analysis_jobs", sa.Column("analyzer_version", sa.String(length=64), nullable=True))

    op.create_table(
        "nodes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("analysis_job_id", sa.Uuid(), nullable=False),
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column(
            "type",
            postgresql.ENUM(
                "repository",
                "subsystem",
                "capability",
                "responsibility",
                "module",
                "algorithm",
                "directory",
                "file",
                "class",
                "function",
                "method",
                "config",
                "test",
                name="node_type",
                create_type=False,
            ),
            nullable=False,
        ),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("purpose", sa.Text(), nullable=True),
        sa.Column("responsibilities", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=True),
        sa.Column("parent_id", sa.Uuid(), nullable=True),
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
        ),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["analysis_job_id"], ["analysis_jobs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["parent_id"], ["nodes.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_nodes_analysis_job_id", "nodes", ["analysis_job_id"])
    op.create_index("ix_nodes_repository_id", "nodes", ["repository_id"])
    op.create_index("ix_nodes_type", "nodes", ["type"])
    op.create_index("ix_nodes_parent_id", "nodes", ["parent_id"])

    op.create_table(
        "edges",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("analysis_job_id", sa.Uuid(), nullable=False),
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column("src_node_id", sa.Uuid(), nullable=False),
        sa.Column("dst_node_id", sa.Uuid(), nullable=True),
        sa.Column(
            "type",
            postgresql.ENUM(
                "contains",
                "implements",
                "contributes_to",
                "depends_on",
                "calls",
                "configures",
                "tested_by",
                "related_to",
                name="edge_type",
                create_type=False,
            ),
            nullable=False,
        ),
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
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column(
            "resolution_status",
            postgresql.ENUM(
                "resolved",
                "unresolved",
                "ambiguous",
                name="resolution_status",
                create_type=False,
            ),
            nullable=False,
        ),
        sa.Column("start_line", sa.Integer(), nullable=True),
        sa.Column("end_line", sa.Integer(), nullable=True),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["analysis_job_id"], ["analysis_jobs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["src_node_id"], ["nodes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["dst_node_id"], ["nodes.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_edges_analysis_job_id", "edges", ["analysis_job_id"])
    op.create_index("ix_edges_repository_id", "edges", ["repository_id"])
    op.create_index("ix_edges_src_node_id", "edges", ["src_node_id"])
    op.create_index("ix_edges_dst_node_id", "edges", ["dst_node_id"])
    op.create_index("ix_edges_type", "edges", ["type"])
    op.create_index("ix_edges_resolution_status", "edges", ["resolution_status"])

    op.create_table(
        "structural_facts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("analysis_job_id", sa.Uuid(), nullable=False),
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column("node_id", sa.Uuid(), nullable=True),
        sa.Column(
            "fact_type",
            postgresql.ENUM(
                "if",
                "for",
                "while",
                "try",
                "with",
                "raise",
                "return",
                "yield",
                "await",
                "match",
                "assign",
                "call",
                name="fact_type",
                create_type=False,
            ),
            nullable=False,
        ),
        sa.Column("start_line", sa.Integer(), nullable=False),
        sa.Column("end_line", sa.Integer(), nullable=False),
        sa.Column("expression", sa.Text(), nullable=True),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["analysis_job_id"], ["analysis_jobs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["node_id"], ["nodes.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_structural_facts_analysis_job_id", "structural_facts", ["analysis_job_id"])
    op.create_index("ix_structural_facts_repository_id", "structural_facts", ["repository_id"])
    op.create_index("ix_structural_facts_node_id", "structural_facts", ["node_id"])
    op.create_index("ix_structural_facts_fact_type", "structural_facts", ["fact_type"])


def downgrade() -> None:
    op.drop_index("ix_structural_facts_fact_type", table_name="structural_facts")
    op.drop_index("ix_structural_facts_node_id", table_name="structural_facts")
    op.drop_index("ix_structural_facts_repository_id", table_name="structural_facts")
    op.drop_index("ix_structural_facts_analysis_job_id", table_name="structural_facts")
    op.drop_table("structural_facts")

    op.drop_index("ix_edges_resolution_status", table_name="edges")
    op.drop_index("ix_edges_type", table_name="edges")
    op.drop_index("ix_edges_dst_node_id", table_name="edges")
    op.drop_index("ix_edges_src_node_id", table_name="edges")
    op.drop_index("ix_edges_repository_id", table_name="edges")
    op.drop_index("ix_edges_analysis_job_id", table_name="edges")
    op.drop_table("edges")

    op.drop_index("ix_nodes_parent_id", table_name="nodes")
    op.drop_index("ix_nodes_type", table_name="nodes")
    op.drop_index("ix_nodes_repository_id", table_name="nodes")
    op.drop_index("ix_nodes_analysis_job_id", table_name="nodes")
    op.drop_table("nodes")

    op.drop_column("analysis_jobs", "analyzer_version")
    op.drop_column("analysis_jobs", "commit_sha")

    fact_type.drop(op.get_bind(), checkfirst=True)
    resolution_status.drop(op.get_bind(), checkfirst=True)
    verification_status.drop(op.get_bind(), checkfirst=True)
    evidence_classification.drop(op.get_bind(), checkfirst=True)
    edge_type.drop(op.get_bind(), checkfirst=True)
    node_type.drop(op.get_bind(), checkfirst=True)
