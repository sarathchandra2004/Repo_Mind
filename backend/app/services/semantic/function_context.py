"""Collects the real source text and surrounding structural context for
one function/method node — the input Phase 3B's generation and
verification layers reason over.

Everything here is either a direct slice of the analyzed commit's actual
source text or a Phase 2 fact already persisted in the database. Source
is never paraphrased, reconstructed from metadata, or substituted from a
different commit: if the exact analyzed commit's text cannot be obtained,
`SourceSnapshotUnavailableError` is raised rather than returning
something approximate.
"""
from __future__ import annotations

import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AppError, SourceSnapshotUnavailableError
from app.models import AnalysisJob, Edge, Node, Repository, StructuralFact
from app.models.enums import EdgeType, NodeType, ResolutionStatus
from app.services import git_clone, workspace


@dataclass(frozen=True)
class CalleeReference:
    """One outgoing CALLS edge from the target function."""

    qualified_name: str | None
    """The resolved callee's qualified_name, or None if unresolved/ambiguous —
    see resolution_status for why."""
    target_reference: str
    resolution_status: ResolutionStatus
    start_line: int | None
    end_line: int | None
    node_type: str | None = None
    """The resolved callee's Node.type (e.g. "function", "method", "class"),
    or None if unresolved/ambiguous — lets the LLM describe the callee's
    actual kind instead of guessing."""


@dataclass(frozen=True)
class CallerReference:
    """One other node with a resolved CALLS edge into the target function."""

    node_id: uuid.UUID
    qualified_name: str
    relative_path: str
    node_type: str | None = None
    """The caller Node's actual type (e.g. "function", "method") — always
    known in production, since this is a resolved edge to a real persisted
    node; optional here only so existing tests that don't care about it
    don't need updating."""


@dataclass(frozen=True)
class FunctionContext:
    node: Node
    relative_path: str
    start_line: int
    end_line: int
    source_text: str
    """Exact slice of the analyzed commit's file, lines start_line..end_line inclusive."""
    module_docstring: str | None
    parent_class_name: str | None
    parent_class_docstring: str | None
    structural_facts: tuple[StructuralFact, ...]
    """Statement-level facts (if/for/while/try/raise/...) whose node_id is this function."""
    outgoing_calls: tuple[CalleeReference, ...]
    incoming_calls: tuple[CallerReference, ...]
    imports: tuple[str, ...]
    """Raw target_reference text of the containing file's import edges."""


def collect_function_context(
    db: Session,
    *,
    node: Node,
    job: AnalysisJob,
    repository: Repository,
    settings: Settings,
) -> FunctionContext:
    if node.type not in (NodeType.FUNCTION, NodeType.METHOD):
        raise SourceSnapshotUnavailableError(
            f"Node {node.id} is a {node.type.value}, not a function or method.",
            details={"node_id": str(node.id), "node_type": node.type.value},
        )

    relative_path = node.metadata_.get("relative_path")
    start_line = node.metadata_.get("start_line")
    end_line = node.metadata_.get("end_line")
    if not relative_path or start_line is None or end_line is None:
        raise SourceSnapshotUnavailableError(
            "Node is missing the source location metadata required to collect its context.",
            details={"node_id": str(node.id)},
        )
    if not job.commit_sha:
        raise SourceSnapshotUnavailableError(
            "Analysis job has no recorded commit SHA; cannot safely retrieve source.",
            details={"analysis_job_id": str(job.id)},
        )

    source_text = _read_function_source(
        repository=repository,
        job=job,
        settings=settings,
        relative_path=relative_path,
        start_line=start_line,
        end_line=end_line,
    )

    file_node = _find_file_node(db, job.id, relative_path)
    module_docstring = file_node.metadata_.get("docstring") if file_node else None

    parent_class_name: str | None = None
    parent_class_docstring: str | None = None
    if node.parent_id is not None:
        parent = db.get(Node, node.parent_id)
        if parent is not None and parent.type == NodeType.CLASS:
            parent_class_name = parent.name
            parent_class_docstring = parent.metadata_.get("docstring")

    structural_facts = tuple(
        db.execute(
            select(StructuralFact).where(StructuralFact.node_id == node.id).order_by(StructuralFact.start_line)
        )
        .scalars()
        .all()
    )

    call_edges = (
        db.execute(select(Edge).where(Edge.src_node_id == node.id, Edge.type == EdgeType.CALLS)).scalars().all()
    )
    dst_ids = {edge.dst_node_id for edge in call_edges if edge.dst_node_id is not None}
    dst_nodes_by_id: dict[uuid.UUID, Node] = {}
    if dst_ids:
        dst_nodes_by_id = {n.id: n for n in db.execute(select(Node).where(Node.id.in_(dst_ids))).scalars().all()}
    outgoing_calls = tuple(
        CalleeReference(
            qualified_name=(
                dst_nodes_by_id[edge.dst_node_id].metadata_.get("qualified_name")
                if edge.dst_node_id in dst_nodes_by_id
                else None
            ),
            target_reference=edge.metadata_.get("target_reference", ""),
            resolution_status=edge.resolution_status,
            start_line=edge.start_line,
            end_line=edge.end_line,
            node_type=(
                dst_nodes_by_id[edge.dst_node_id].type.value if edge.dst_node_id in dst_nodes_by_id else None
            ),
        )
        for edge in call_edges
    )

    incoming_rows = db.execute(
        select(Node)
        .join(Edge, Edge.src_node_id == Node.id)
        .where(Edge.dst_node_id == node.id, Edge.type == EdgeType.CALLS, Edge.resolution_status == ResolutionStatus.RESOLVED)
    ).scalars().all()
    incoming_calls = tuple(
        CallerReference(
            node_id=caller.id,
            qualified_name=caller.metadata_.get("qualified_name", caller.name),
            relative_path=caller.metadata_.get("relative_path", ""),
            node_type=caller.type.value,
        )
        for caller in incoming_rows
    )

    imports: tuple[str, ...] = ()
    if file_node is not None:
        import_edges = (
            db.execute(
                select(Edge).where(Edge.src_node_id == file_node.id, Edge.type == EdgeType.DEPENDS_ON)
            )
            .scalars()
            .all()
        )
        imports = tuple(
            edge.metadata_.get("target_reference", "")
            for edge in import_edges
            if edge.metadata_.get("dependency_kind") == "import"
        )

    return FunctionContext(
        node=node,
        relative_path=relative_path,
        start_line=start_line,
        end_line=end_line,
        source_text=source_text,
        module_docstring=module_docstring,
        parent_class_name=parent_class_name,
        parent_class_docstring=parent_class_docstring,
        structural_facts=structural_facts,
        outgoing_calls=outgoing_calls,
        incoming_calls=incoming_calls,
        imports=imports,
    )


def _find_file_node(db: Session, analysis_job_id: uuid.UUID, relative_path: str) -> Node | None:
    return (
        db.execute(
            select(Node).where(
                Node.analysis_job_id == analysis_job_id,
                Node.type == NodeType.FILE,
                Node.metadata_["relative_path"].astext == relative_path,
            )
        )
        .scalars()
        .first()
    )


def _read_function_source(
    *,
    repository: Repository,
    job: AnalysisJob,
    settings: Settings,
    relative_path: str,
    start_line: int,
    end_line: int,
) -> str:
    job_workspace = workspace.workspace_path_for_job(settings, job.id)
    file_path = job_workspace / relative_path
    if job_workspace.exists() and file_path.exists():
        return _extract_lines(file_path, start_line, end_line)

    # Fast path unavailable (workspace swept) — fetch the exact analyzed
    # commit into a throwaway directory, verify it, read, then discard.
    # Never falls back to any other commit.
    clone_url = f"https://github.com/{repository.owner}/{repository.name}.git"
    settings.workspace_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=settings.workspace_root) as tmp_dir:
        snapshot_path = Path(tmp_dir) / "snapshot"
        try:
            git_clone.fetch_exact_commit(
                clone_url,
                job.commit_sha,
                snapshot_path,
                git_binary=settings.git_binary,
                timeout_seconds=settings.clone_timeout_seconds,
            )
        except AppError as exc:
            raise SourceSnapshotUnavailableError(
                f"Could not retrieve commit {job.commit_sha} to read source for {relative_path}: {exc.message}",
                details={"commit_sha": job.commit_sha, "relative_path": relative_path},
            ) from exc

        snapshot_file_path = snapshot_path / relative_path
        if not snapshot_file_path.exists():
            raise SourceSnapshotUnavailableError(
                f"File {relative_path} not found at commit {job.commit_sha}.",
                details={"commit_sha": job.commit_sha, "relative_path": relative_path},
            )
        return _extract_lines(snapshot_file_path, start_line, end_line)


def _extract_lines(file_path: Path, start_line: int, end_line: int) -> str:
    try:
        text = file_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise SourceSnapshotUnavailableError(f"Could not read {file_path}: {exc}") from exc

    lines = text.splitlines()
    if start_line < 1 or end_line > len(lines) or start_line > end_line:
        raise SourceSnapshotUnavailableError(
            "Recorded line range no longer matches this file's contents at the analyzed commit.",
            details={"start_line": start_line, "end_line": end_line, "file_line_count": len(lines)},
        )
    return "\n".join(lines[start_line - 1 : end_line])
