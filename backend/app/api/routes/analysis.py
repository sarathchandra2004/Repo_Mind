"""Read-only APIs over the static-analysis results written by
app/services/static_analysis/pipeline.py. Phase 2 only — these expose
*facts* (nodes/edges/structural facts from AST parsing), never a
semantic explanation, per the Phase 2 scope.

All repository-scoped endpoints resolve to the repository's latest job
that has `analyzer_version` set (i.e. the static-analysis stage actually
ran for it), optionally overridden with `?job_id=`. When no such job
exists yet, paginated endpoints return an empty page with
`analysis_available: false` rather than a 404 — "no analysis yet" is a
normal state (job still queued/ingesting/failed), not an error.
"""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.errors import AnalysisJobNotFoundError, NodeNotFoundError, RepositoryNotFoundError
from app.database import get_db
from app.models import (
    AnalysisJob,
    Edge,
    EdgeType,
    Node,
    NodeType,
    Repository,
    ResolutionStatus,
    StructuralFact,
)
from app.schemas.analysis import (
    AnalysisSummary,
    IncidentEdge,
    NodeDetailResponse,
    PaginatedEdges,
    PaginatedNodes,
    PaginatedStructuralFacts,
)
from app.schemas.edge import EdgeSummary
from app.schemas.node import NodeDetail, NodeSummary
from app.schemas.structural_fact import StructuralFactSummary

router = APIRouter(prefix="/api/v1", tags=["analysis"])


def _get_repository(db: Session, repository_id: UUID) -> Repository:
    repository = db.get(Repository, repository_id)
    if repository is None:
        raise RepositoryNotFoundError(f"Repository {repository_id} was not found.")
    return repository


def _node_summary(node: Node) -> NodeSummary:
    # `relative_path` lives inside metadata_ (every node type carries it),
    # not as its own mapped column, so from_attributes mapping can't pick
    # it up automatically — set it explicitly after validation.
    summary = NodeSummary.model_validate(node)
    summary.relative_path = (node.metadata_ or {}).get("relative_path")
    return summary


def _resolve_job(db: Session, repository_id: UUID, job_id: UUID | None) -> AnalysisJob | None:
    if job_id is not None:
        job = db.get(AnalysisJob, job_id)
        if job is None or job.repository_id != repository_id:
            raise AnalysisJobNotFoundError(f"Analysis job {job_id} was not found for this repository.")
        return job

    return db.scalar(
        select(AnalysisJob)
        .where(AnalysisJob.repository_id == repository_id, AnalysisJob.analyzer_version.isnot(None))
        .order_by(AnalysisJob.created_at.desc())
        .limit(1)
    )


@router.get("/repositories/{repository_id}/nodes", response_model=PaginatedNodes)
def list_nodes(
    repository_id: UUID,
    type: NodeType | None = None,
    parent_id: UUID | None = None,
    job_id: UUID | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> PaginatedNodes:
    _get_repository(db, repository_id)
    job = _resolve_job(db, repository_id, job_id)
    if job is None:
        return PaginatedNodes(items=[], total=0, limit=limit, offset=offset, analysis_available=False)

    filters = [Node.analysis_job_id == job.id]
    if type is not None:
        filters.append(Node.type == type)
    if parent_id is not None:
        filters.append(Node.parent_id == parent_id)

    total = db.scalar(select(func.count()).select_from(Node).where(*filters)) or 0
    rows = db.scalars(
        select(Node).where(*filters).order_by(Node.name, Node.id).limit(limit).offset(offset)
    ).all()

    return PaginatedNodes(
        items=[_node_summary(n) for n in rows],
        total=total,
        limit=limit,
        offset=offset,
        analysis_available=True,
    )


@router.get("/nodes/{node_id}", response_model=NodeDetailResponse)
def get_node(node_id: UUID, db: Session = Depends(get_db)) -> NodeDetailResponse:
    node = db.get(Node, node_id)
    if node is None:
        raise NodeNotFoundError(f"Node {node_id} was not found.")

    parent_chain: list[NodeSummary] = []
    current = node
    while current.parent_id is not None:
        parent = db.get(Node, current.parent_id)
        if parent is None:
            break
        parent_chain.append(_node_summary(parent))
        current = parent

    structural_fact_count = db.scalar(
        select(func.count()).select_from(StructuralFact).where(StructuralFact.node_id == node.id)
    ) or 0

    incident_edges = db.scalars(
        select(Edge).where(or_(Edge.src_node_id == node.id, Edge.dst_node_id == node.id))
    ).all()

    # For each incident edge, the "other" endpoint is whichever of
    # src/dst isn't this node. It's None for edges where this node is
    # the source and the edge is unresolved/ambiguous (no real
    # destination node exists yet) — those stay identified only by
    # metadata.target_reference, the raw call-site text.
    other_node_ids = {
        (edge.dst_node_id if edge.src_node_id == node.id else edge.src_node_id)
        for edge in incident_edges
    }
    other_node_ids.discard(None)
    other_nodes: dict[UUID, Node] = {}
    if other_node_ids:
        other_nodes = {
            n.id: n for n in db.scalars(select(Node).where(Node.id.in_(other_node_ids))).all()
        }

    def _incident_edge(edge: Edge) -> IncidentEdge:
        is_outgoing = edge.src_node_id == node.id
        other_id = edge.dst_node_id if is_outgoing else edge.src_node_id
        other = other_nodes.get(other_id) if other_id is not None else None
        return IncidentEdge.model_construct(
            **EdgeSummary.model_validate(edge).model_dump(),
            direction="outgoing" if is_outgoing else "incoming",
            other_node_name=other.name if other is not None else None,
            other_node_type=other.type if other is not None else None,
        )

    detail_fields = NodeDetail.model_validate(node).model_dump()
    detail_fields["relative_path"] = (node.metadata_ or {}).get("relative_path")
    # model_construct (not NodeDetailResponse(**detail_fields, ...)) because
    # `metadata`'s validation_alias ("metadata_") would otherwise require
    # that exact key on construction, while model_dump() emits the field
    # name ("metadata") — model_construct sets fields directly from
    # already-validated data, bypassing alias resolution entirely.
    return NodeDetailResponse.model_construct(
        **detail_fields,
        parent_chain=parent_chain,
        structural_fact_count=structural_fact_count,
        edges=[_incident_edge(e) for e in incident_edges],
    )


@router.get("/nodes/{node_id}/structural-facts", response_model=PaginatedStructuralFacts)
def list_node_structural_facts(
    node_id: UUID,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> PaginatedStructuralFacts:
    node = db.get(Node, node_id)
    if node is None:
        raise NodeNotFoundError(f"Node {node_id} was not found.")

    total = db.scalar(
        select(func.count()).select_from(StructuralFact).where(StructuralFact.node_id == node_id)
    ) or 0
    rows = db.scalars(
        select(StructuralFact)
        .where(StructuralFact.node_id == node_id)
        .order_by(StructuralFact.start_line, StructuralFact.id)
        .limit(limit)
        .offset(offset)
    ).all()

    return PaginatedStructuralFacts(
        items=[StructuralFactSummary.model_validate(f) for f in rows],
        total=total,
        limit=limit,
        offset=offset,
        analysis_available=True,
    )


@router.get("/repositories/{repository_id}/edges", response_model=PaginatedEdges)
def list_edges(
    repository_id: UUID,
    type: EdgeType | None = None,
    resolution_status: ResolutionStatus | None = None,
    src_node_id: UUID | None = None,
    dst_node_id: UUID | None = None,
    job_id: UUID | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> PaginatedEdges:
    _get_repository(db, repository_id)
    job = _resolve_job(db, repository_id, job_id)
    if job is None:
        return PaginatedEdges(items=[], total=0, limit=limit, offset=offset, analysis_available=False)

    filters = [Edge.analysis_job_id == job.id]
    if type is not None:
        filters.append(Edge.type == type)
    if resolution_status is not None:
        filters.append(Edge.resolution_status == resolution_status)
    if src_node_id is not None:
        filters.append(Edge.src_node_id == src_node_id)
    if dst_node_id is not None:
        filters.append(Edge.dst_node_id == dst_node_id)

    total = db.scalar(select(func.count()).select_from(Edge).where(*filters)) or 0
    rows = db.scalars(
        select(Edge).where(*filters).order_by(Edge.created_at, Edge.id).limit(limit).offset(offset)
    ).all()

    return PaginatedEdges(
        items=[EdgeSummary.model_validate(e) for e in rows],
        total=total,
        limit=limit,
        offset=offset,
        analysis_available=True,
    )


@router.get("/repositories/{repository_id}/parse-errors", response_model=PaginatedNodes)
def list_parse_errors(
    repository_id: UUID,
    job_id: UUID | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> PaginatedNodes:
    _get_repository(db, repository_id)
    job = _resolve_job(db, repository_id, job_id)
    if job is None:
        return PaginatedNodes(items=[], total=0, limit=limit, offset=offset, analysis_available=False)

    filters = [
        Node.analysis_job_id == job.id,
        Node.type == NodeType.FILE,
        Node.metadata_["parse_status"].astext == "error",
    ]

    total = db.scalar(select(func.count()).select_from(Node).where(*filters)) or 0
    rows = db.scalars(
        select(Node).where(*filters).order_by(Node.name, Node.id).limit(limit).offset(offset)
    ).all()

    return PaginatedNodes(
        items=[_node_summary(n) for n in rows],
        total=total,
        limit=limit,
        offset=offset,
        analysis_available=True,
    )


@router.get("/repositories/{repository_id}/analysis-summary", response_model=AnalysisSummary)
def get_analysis_summary(
    repository_id: UUID,
    job_id: UUID | None = None,
    db: Session = Depends(get_db),
) -> AnalysisSummary:
    _get_repository(db, repository_id)
    job = _resolve_job(db, repository_id, job_id)
    if job is None:
        return AnalysisSummary(analysis_available=False)

    node_counts = dict(
        db.execute(
            select(Node.type, func.count()).where(Node.analysis_job_id == job.id).group_by(Node.type)
        ).all()
    )
    edge_counts = dict(
        db.execute(
            select(Edge.type, func.count()).where(Edge.analysis_job_id == job.id).group_by(Edge.type)
        ).all()
    )
    resolution_counts = dict(
        db.execute(
            select(Edge.resolution_status, func.count())
            .where(Edge.analysis_job_id == job.id)
            .group_by(Edge.resolution_status)
        ).all()
    )
    structural_fact_count = db.scalar(
        select(func.count()).select_from(StructuralFact).where(StructuralFact.analysis_job_id == job.id)
    ) or 0
    files_with_parse_errors = db.scalar(
        select(func.count())
        .select_from(Node)
        .where(
            Node.analysis_job_id == job.id,
            Node.type == NodeType.FILE,
            Node.metadata_["parse_status"].astext == "error",
        )
    ) or 0

    return AnalysisSummary(
        analysis_available=True,
        job_id=job.id,
        commit_sha=job.commit_sha,
        analyzer_version=job.analyzer_version,
        started_at=job.started_at,
        completed_at=job.completed_at,
        node_counts_by_type={k.value: v for k, v in node_counts.items()},
        edge_counts_by_type={k.value: v for k, v in edge_counts.items()},
        edge_counts_by_resolution_status={k.value: v for k, v in resolution_counts.items()},
        structural_fact_count=structural_fact_count,
        files_with_parse_errors=files_with_parse_errors,
    )
