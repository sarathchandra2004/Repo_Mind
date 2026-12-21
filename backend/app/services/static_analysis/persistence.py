"""Writes the DB-free facts produced by python_analyzer.py/relationships.py
into the `nodes`/`edges`/`structural_facts` tables for one analysis job.

Node ids are generated client-side (uuid.uuid4()) before any ORM object
is built, so parent_id (for nodes) and src_node_id/dst_node_id (for
edges) can all be set directly from the (relative_path, qualified_name)
-> id map without a flush/round-trip in between. Caller controls the
transaction (commits after this returns), matching ingestion.py's
process_ingestion_job pattern elsewhere in this codebase.
"""
from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.models import AnalysisJob, Edge, Node, Repository, ResolutionStatus, StructuralFact
from app.services.static_analysis.facts import FileAnalysisResult, NodeFact
from app.services.static_analysis.relationships import EdgeFact

NodeKey = tuple[str, str]


@dataclass(frozen=True)
class PersistenceSummary:
    file_count: int
    files_with_parse_errors: int
    node_count: int
    edge_count: int
    structural_fact_count: int
    resolved_edge_count: int
    unresolved_edge_count: int
    ambiguous_edge_count: int


def persist_analysis_results(
    db: Session,
    job: AnalysisJob,
    repository: Repository,
    file_results: Sequence[FileAnalysisResult],
    edge_facts: Sequence[EdgeFact],
) -> PersistenceSummary:
    node_ids: dict[NodeKey, uuid.UUID] = {}
    for file_result in file_results:
        for node_fact in file_result.nodes:
            node_ids[(node_fact.relative_path, node_fact.qualified_name)] = uuid.uuid4()

    nodes: list[Node] = []
    for file_result in file_results:
        for node_fact in file_result.nodes:
            node_key = (node_fact.relative_path, node_fact.qualified_name)
            parent_id = None
            if node_fact.parent_qualified_name is not None:
                parent_id = node_ids.get((node_fact.relative_path, node_fact.parent_qualified_name))
            nodes.append(
                Node(
                    id=node_ids[node_key],
                    analysis_job_id=job.id,
                    repository_id=repository.id,
                    type=node_fact.type,
                    name=node_fact.name,
                    parent_id=parent_id,
                    metadata_=_node_metadata(node_fact),
                )
            )
    db.add_all(nodes)
    db.flush()  # nodes/edges have no ORM relationship() between them, so the
    # unit of work won't otherwise order these inserts before edges/structural_facts,
    # which reference nodes.id by a plain FK column.

    edges: list[Edge] = []
    resolved_count = unresolved_count = ambiguous_count = 0
    for edge_fact in edge_facts:
        src_id = node_ids[(edge_fact.src_relative_path, edge_fact.src_qualified_name)]
        dst_id = None
        if edge_fact.dst_relative_path is not None and edge_fact.dst_qualified_name is not None:
            dst_id = node_ids.get((edge_fact.dst_relative_path, edge_fact.dst_qualified_name))

        if edge_fact.resolution_status == ResolutionStatus.RESOLVED:
            resolved_count += 1
        elif edge_fact.resolution_status == ResolutionStatus.AMBIGUOUS:
            ambiguous_count += 1
        else:
            unresolved_count += 1

        edges.append(
            Edge(
                analysis_job_id=job.id,
                repository_id=repository.id,
                src_node_id=src_id,
                dst_node_id=dst_id,
                type=edge_fact.type,
                evidence_classification=edge_fact.evidence_classification,
                resolution_status=edge_fact.resolution_status,
                start_line=edge_fact.start_line,
                end_line=edge_fact.end_line,
                metadata_=edge_fact.extra_metadata,
            )
        )
    db.add_all(edges)

    structural_facts: list[StructuralFact] = []
    for file_result in file_results:
        for fact in file_result.structural_facts:
            node_id = None
            if fact.owner_qualified_name is not None:
                node_id = node_ids.get((fact.relative_path, fact.owner_qualified_name))
            structural_facts.append(
                StructuralFact(
                    analysis_job_id=job.id,
                    repository_id=repository.id,
                    node_id=node_id,
                    fact_type=fact.fact_type,
                    start_line=fact.start_line,
                    end_line=fact.end_line,
                    expression=fact.expression,
                    metadata_=fact.extra_metadata,
                )
            )
    db.add_all(structural_facts)

    return PersistenceSummary(
        file_count=len(file_results),
        files_with_parse_errors=sum(1 for fr in file_results if fr.parse_status == "error"),
        node_count=len(nodes),
        edge_count=len(edges),
        structural_fact_count=len(structural_facts),
        resolved_edge_count=resolved_count,
        unresolved_edge_count=unresolved_count,
        ambiguous_edge_count=ambiguous_count,
    )


def _node_metadata(node_fact: NodeFact) -> dict:
    """Node has no dedicated start_line/end_line/relative_path columns
    (unlike Edge/StructuralFact), so the Phase 2 plan's "preserve accurate
    source file and line references" requirement is met by always
    carrying them in metadata_ instead.
    """
    metadata: dict = {
        "qualified_name": node_fact.qualified_name,
        "relative_path": node_fact.relative_path,
        "start_line": node_fact.start_line,
        "end_line": node_fact.end_line,
        **node_fact.extra_metadata,
    }
    if node_fact.decorators:
        metadata["decorators"] = list(node_fact.decorators)
    if node_fact.base_classes:
        metadata["base_classes"] = list(node_fact.base_classes)
    if node_fact.parameters:
        metadata["parameters"] = list(node_fact.parameters)
    if node_fact.return_annotation is not None:
        metadata["return_annotation"] = node_fact.return_annotation
    if node_fact.is_async:
        metadata["is_async"] = True
    if node_fact.docstring is not None:
        metadata["docstring"] = node_fact.docstring
    return metadata
