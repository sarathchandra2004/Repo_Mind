"""Response shapes for the read-only static-analysis APIs
(app/api/routes/analysis.py). Deliberately separate from node.py/edge.py/
structural_fact.py, which model the ORM rows themselves — these compose
those row-level schemas into the paginated/aggregate shapes the API
actually returns.
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from app.models.enums import NodeType
from app.schemas.edge import EdgeSummary
from app.schemas.node import NodeDetail, NodeSummary
from app.schemas.structural_fact import StructuralFactSummary


class PaginatedNodes(BaseModel):
    items: list[NodeSummary]
    total: int
    limit: int
    offset: int
    analysis_available: bool
    """False when the repository has no job with analysis results yet —
    distinguishes "nothing here because analysis hasn't run" from
    "nothing here because this filter matched zero rows".
    """


class PaginatedEdges(BaseModel):
    items: list[EdgeSummary]
    total: int
    limit: int
    offset: int
    analysis_available: bool


class PaginatedStructuralFacts(BaseModel):
    items: list[StructuralFactSummary]
    total: int
    limit: int
    offset: int
    analysis_available: bool


class IncidentEdge(EdgeSummary):
    """An edge incident to the node being displayed, enriched with the
    *other* endpoint's identity. `metadata.target_reference` is the raw
    syntactic reference text the analyzer saw at the call/import site
    (e.g. "session.run") — it is not necessarily the resolved node's
    name, so resolved/ambiguous edges should be rendered using
    `other_node_name` instead; `target_reference` remains the only
    identifying text available for unresolved edges, where no real
    other node exists.
    """

    direction: Literal["incoming", "outgoing"]
    other_node_name: str | None = None
    other_node_type: NodeType | None = None


class NodeDetailResponse(NodeDetail):
    parent_chain: list[NodeSummary]
    """Ancestors from the immediate parent up to the root, e.g. [Class,
    File] for a method node. Empty for a top-level file node.
    """
    structural_fact_count: int
    edges: list[IncidentEdge]
    """Every edge where this node is the source or destination."""


class AnalysisSummary(BaseModel):
    analysis_available: bool
    job_id: UUID | None = None
    commit_sha: str | None = None
    analyzer_version: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    node_counts_by_type: dict[str, int] = {}
    edge_counts_by_type: dict[str, int] = {}
    edge_counts_by_resolution_status: dict[str, int] = {}
    structural_fact_count: int = 0
    files_with_parse_errors: int = 0
