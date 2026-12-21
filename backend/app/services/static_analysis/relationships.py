"""Resolves the not-yet-resolved `ReferenceFact`s produced by python_analyzer.py
into `EdgeFact`s, using a whole-job symbol table built from every analyzed
file's `NodeFact`s.

Resolution is intentionally conservative: a reference is only RESOLVED
when exactly one real node in the job's symbol table matches; if several
equally plausible candidates match it is AMBIGUOUS; otherwise it is
UNRESOLVED. `target_reference` (the raw source text) is always kept in
`extra_metadata` regardless of outcome — nothing is ever silently
dropped, and nothing is ever marked RESOLVED without a real node behind
it (no fabricated semantic claims, per the Phase 2 plan).

DEPENDS_ON covers import/inheritance/decorator references (fold decision
from the Phase 2 plan). TESTED_BY is derived, not extracted directly: any
RESOLVED CALLS edge whose source is a `NodeType.TEST` node and whose
destination is not itself a test produces an additional TESTED_BY edge.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from app.models.enums import EdgeType, EvidenceClassification, NodeType, ResolutionStatus
from app.services.static_analysis.facts import FileAnalysisResult, NodeFact, ReferenceFact

NodeKey = tuple[str, str]  # (relative_path, qualified_name)


@dataclass(frozen=True)
class EdgeFact:
    """DB-free, not-yet-persisted representation of one eventual `edges`
    row. persistence.py maps (relative_path, qualified_name) pairs to
    real node ids once nodes have been inserted.
    """

    type: EdgeType
    src_relative_path: str
    src_qualified_name: str
    dst_relative_path: str | None
    dst_qualified_name: str | None
    resolution_status: ResolutionStatus
    evidence_classification: EvidenceClassification
    start_line: int | None = None
    end_line: int | None = None
    extra_metadata: dict = field(default_factory=dict)


def resolve_relationships(file_results: Sequence[FileAnalysisResult]) -> list[EdgeFact]:
    nodes_by_key: dict[NodeKey, NodeFact] = {}
    for file_result in file_results:
        for node_fact in file_result.nodes:
            nodes_by_key[(node_fact.relative_path, node_fact.qualified_name)] = node_fact

    module_index = _build_module_index(file_result.relative_path for file_result in file_results)

    edges: list[EdgeFact] = []

    # Pass 1: resolve imports first and record each file's local-name ->
    # resolved-target map (e.g. "from base import Base" binds "Base" in
    # derived.py's namespace). Inheritance/decorator/call targets are
    # frequently bare names that only resolve through this map.
    local_imports: dict[tuple[str, str], NodeKey] = {}
    for file_result in file_results:
        for ref in file_result.references:
            if ref.kind != "import":
                continue
            candidates = _resolve_import_target(ref, nodes_by_key, module_index)
            edge = _build_edge(ref, EdgeType.DEPENDS_ON, candidates, {"dependency_kind": "import"})
            edges.append(edge)
            if edge.resolution_status == ResolutionStatus.RESOLVED:
                local_name = _local_import_name(ref)
                local_imports[(ref.relative_path, local_name)] = (edge.dst_relative_path, edge.dst_qualified_name)

    # Pass 2: inheritance/decorator/call references, now able to resolve
    # bare names through local_imports.
    for file_result in file_results:
        for ref in file_result.references:
            if ref.kind == "import":
                continue
            if ref.kind == "call":
                edge_type = EdgeType.CALLS
                extra_metadata = None
            else:
                edge_type = EdgeType.DEPENDS_ON
                extra_metadata = {"dependency_kind": ref.kind}
            candidates = _resolve_reference_target(
                ref.target_reference,
                ref.relative_path,
                ref.source_qualified_name,
                nodes_by_key,
                module_index,
                local_imports,
                allow_self_cls=ref.kind == "call",
            )
            edges.append(_build_edge(ref, edge_type, candidates, extra_metadata))

    edges.extend(_derive_tested_by(edges, nodes_by_key))
    return edges


def _local_import_name(ref: ReferenceFact) -> str:
    """The name an import binds in its own file's namespace — what a
    later bare-name reference (e.g. a base class or a call target) would
    actually use to reach it.
    """
    alias = ref.extra_metadata.get("alias")
    if alias:
        return alias
    imported_name = ref.extra_metadata.get("imported_name")
    if imported_name is not None:
        return imported_name
    return ref.target_reference.split(".")[0]


def _build_module_index(relative_paths: Iterable[str]) -> dict[str, str]:
    """Maps a dotted Python module path (e.g. "pkg.sub") to the
    relative_path of the file that defines it, so an import's or a
    dotted call's module component can be matched against files
    actually present in this job.
    """
    index: dict[str, str] = {}
    for relative_path in relative_paths:
        path = PurePosixPath(relative_path)
        parts = list(path.parts[:-1])
        if path.stem != "__init__":
            parts.append(path.stem)
        module_path = ".".join(parts)
        if module_path:
            index[module_path] = relative_path
    return index


def _resolve_import_target(
    ref: ReferenceFact, nodes_by_key: dict[NodeKey, NodeFact], module_index: dict[str, str]
) -> list[NodeKey]:
    candidates: list[NodeKey] = []

    def add_if_exists(relative_path: str | None, qualified_name: str) -> None:
        if relative_path is None:
            return
        key = (relative_path, qualified_name)
        if key in nodes_by_key and key not in candidates:
            candidates.append(key)

    level = ref.extra_metadata.get("level", 0)
    module = ref.extra_metadata.get("module", "")
    imported_name = ref.extra_metadata.get("imported_name")

    if imported_name is None:
        # Plain `import a.b.c` — target_reference IS the dotted module path,
        # and the "symbol" is the module itself (qualified_name == relative_path
        # for file nodes).
        resolved_relative_path = module_index.get(ref.target_reference)
        if resolved_relative_path is not None:
            add_if_exists(resolved_relative_path, resolved_relative_path)
        return candidates

    if level > 0:
        source_dir = PurePosixPath(ref.relative_path).parent
        dir_parts = [] if str(source_dir) == "." else list(source_dir.parts)
        if level - 1 > len(dir_parts):
            return candidates  # climbs above the repository root
        base_parts = dir_parts[: len(dir_parts) - (level - 1)]
    else:
        base_parts = []

    prefix_parts = [*base_parts, module] if module else base_parts
    prefix = ".".join(prefix_parts)

    # Case A: imported_name is a symbol defined inside the `prefix` module.
    add_if_exists(module_index.get(prefix), imported_name)

    # Case B: imported_name is itself a submodule of the `prefix` package
    # (e.g. `from pkg import sub` where sub is pkg/sub.py).
    submodule_path = f"{prefix}.{imported_name}" if prefix else imported_name
    submodule_relative_path = module_index.get(submodule_path)
    if submodule_relative_path is not None:
        add_if_exists(submodule_relative_path, submodule_relative_path)

    return candidates


def _resolve_reference_target(
    target_text: str,
    relative_path: str,
    enclosing_qualified_name: str,
    nodes_by_key: dict[NodeKey, NodeFact],
    module_index: dict[str, str],
    local_imports: dict[tuple[str, str], NodeKey],
    *,
    allow_self_cls: bool,
) -> list[NodeKey]:
    candidates: list[NodeKey] = []

    def add_key(key: NodeKey) -> None:
        if key in nodes_by_key and key not in candidates:
            candidates.append(key)

    def add_local(qualified_name: str) -> None:
        add_key((relative_path, qualified_name))

    if allow_self_cls and "." in target_text:
        receiver, _, remainder = target_text.partition(".")
        if receiver in ("self", "cls") and "." not in remainder and "." in enclosing_qualified_name:
            class_qualified_name = enclosing_qualified_name.rsplit(".", 1)[0]
            class_node = nodes_by_key.get((relative_path, class_qualified_name))
            if class_node is not None and class_node.type == NodeType.CLASS:
                add_local(f"{class_qualified_name}.{remainder}")

    # A bare name (or a dotted path whose first segment is a bare name)
    # may refer to something this file imported under that name — e.g.
    # "class Derived(Base)" after "from base import Base" resolves via
    # the file's own import map, not module_index.
    parts = target_text.split(".")
    head, rest = parts[0], parts[1:]
    imported_target = local_imports.get((relative_path, head))
    if imported_target is not None:
        if rest:
            add_key((imported_target[0], ".".join(rest)))
        else:
            add_key(imported_target)

    if "." not in target_text:
        add_local(target_text)
        add_local(f"{enclosing_qualified_name}.<locals>.{target_text}")
        if "." in enclosing_qualified_name:
            add_local(f"{enclosing_qualified_name.rsplit('.', 1)[0]}.{target_text}")
        return candidates

    for split_at in range(len(parts) - 1, 0, -1):
        module_path = ".".join(parts[:split_at])
        symbol_path = ".".join(parts[split_at:])
        candidate_relative_path = module_index.get(module_path)
        if candidate_relative_path is not None:
            add_key((candidate_relative_path, symbol_path))

    whole_module_relative_path = module_index.get(target_text)
    if whole_module_relative_path is not None:
        add_key((whole_module_relative_path, whole_module_relative_path))

    return candidates


def _build_edge(
    ref: ReferenceFact,
    edge_type: EdgeType,
    candidates: list[NodeKey],
    extra_metadata: dict | None = None,
) -> EdgeFact:
    metadata = {"target_reference": ref.target_reference, **ref.extra_metadata, **(extra_metadata or {})}

    if len(candidates) == 1:
        dst_relative_path, dst_qualified_name = candidates[0]
        status = ResolutionStatus.RESOLVED
    elif len(candidates) > 1:
        dst_relative_path, dst_qualified_name = None, None
        status = ResolutionStatus.AMBIGUOUS
        metadata["ambiguous_candidates"] = [f"{rp}:{qn}" for rp, qn in candidates]
    else:
        dst_relative_path, dst_qualified_name = None, None
        status = ResolutionStatus.UNRESOLVED

    return EdgeFact(
        type=edge_type,
        src_relative_path=ref.relative_path,
        src_qualified_name=ref.source_qualified_name,
        dst_relative_path=dst_relative_path,
        dst_qualified_name=dst_qualified_name,
        resolution_status=status,
        evidence_classification=EvidenceClassification.CONFIRMED_BY_CODE,
        start_line=ref.start_line,
        end_line=ref.end_line,
        extra_metadata=metadata,
    )


def _derive_tested_by(edges: list[EdgeFact], nodes_by_key: dict[NodeKey, NodeFact]) -> list[EdgeFact]:
    derived: list[EdgeFact] = []
    seen: set[tuple[NodeKey, NodeKey]] = set()

    for edge in edges:
        if edge.type != EdgeType.CALLS or edge.resolution_status != ResolutionStatus.RESOLVED:
            continue

        src_key = (edge.src_relative_path, edge.src_qualified_name)
        dst_key = (edge.dst_relative_path, edge.dst_qualified_name)
        src_node = nodes_by_key.get(src_key)
        dst_node = nodes_by_key.get(dst_key)
        if src_node is None or dst_node is None:
            continue
        if src_node.type != NodeType.TEST or dst_node.type == NodeType.TEST:
            continue

        dedup_key = (dst_key, src_key)
        if dedup_key in seen:
            continue
        seen.add(dedup_key)

        derived.append(
            EdgeFact(
                type=EdgeType.TESTED_BY,
                src_relative_path=dst_node.relative_path,
                src_qualified_name=dst_node.qualified_name,
                dst_relative_path=src_node.relative_path,
                dst_qualified_name=src_node.qualified_name,
                resolution_status=ResolutionStatus.RESOLVED,
                evidence_classification=EvidenceClassification.CONFIRMED_BY_CODE,
                start_line=edge.start_line,
                end_line=edge.end_line,
                extra_metadata={"derived_from": "calls"},
            )
        )

    return derived
