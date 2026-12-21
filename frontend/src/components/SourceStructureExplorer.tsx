import { useEffect, useState } from "react";

import { getAnalysisSummary, getNode, listNodes, listStructuralFacts } from "../api/client";
import type {
  AnalysisSummary,
  NodeDetailResponse,
  NodeSummary,
  StructuralFactSummary,
} from "../types";

const FILES_LIMIT = 200;
const CHILDREN_LIMIT = 200;

interface Props {
  repositoryId: string;
  onClose: () => void;
}

export function SourceStructureExplorer({ repositoryId, onClose }: Props) {
  const [summary, setSummary] = useState<AnalysisSummary | null>(null);
  const [files, setFiles] = useState<NodeSummary[]>([]);
  const [filesTotal, setFilesTotal] = useState(0);
  const [filterText, setFilterText] = useState("");
  const [loadError, setLoadError] = useState<string | null>(null);
  const [childrenByParent, setChildrenByParent] = useState<Record<string, NodeSummary[]>>({});
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [selectedDetail, setSelectedDetail] = useState<NodeDetailResponse | null>(null);
  const [selectedFacts, setSelectedFacts] = useState<StructuralFactSummary[]>([]);
  const [detailError, setDetailError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;

    async function load() {
      try {
        const [summaryResult, nodesResult] = await Promise.all([
          getAnalysisSummary(repositoryId),
          listNodes(repositoryId, { type: "file", limit: FILES_LIMIT }),
        ]);
        if (cancelled) return;
        setSummary(summaryResult);
        setFiles(nodesResult.items);
        setFilesTotal(nodesResult.total);
        setLoadError(null);
      } catch {
        if (cancelled) return;
        setLoadError("Could not load the source structure for this repository.");
      }
    }

    load();
    return () => {
      cancelled = true;
    };
  }, [repositoryId]);

  async function toggleExpand(node: NodeSummary) {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(node.id)) {
        next.delete(node.id);
      } else {
        next.add(node.id);
      }
      return next;
    });

    if (!childrenByParent[node.id]) {
      try {
        const result = await listNodes(repositoryId, { parentId: node.id, limit: CHILDREN_LIMIT });
        setChildrenByParent((prev) => ({ ...prev, [node.id]: result.items }));
      } catch {
        setChildrenByParent((prev) => ({ ...prev, [node.id]: [] }));
      }
    }
  }

  async function selectNode(node: NodeSummary) {
    setSelectedNodeId(node.id);
    setSelectedDetail(null);
    setSelectedFacts([]);
    setDetailError(null);

    try {
      const detail = await getNode(node.id);
      setSelectedDetail(detail);
      if (detail.structural_fact_count > 0) {
        const facts = await listStructuralFacts(node.id, { limit: CHILDREN_LIMIT });
        setSelectedFacts(facts.items);
      }
    } catch {
      setDetailError("Could not load details for this symbol.");
    }
  }

  const filteredFiles = filterText
    ? files.filter((file) =>
        (file.relative_path ?? file.name).toLowerCase().includes(filterText.toLowerCase()),
      )
    : files;

  return (
    <div className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm">
      <div className="mb-3 flex items-center justify-between">
        <h3 className="text-sm font-semibold text-slate-700">Source structure</h3>
        <button
          type="button"
          onClick={onClose}
          className="text-xs font-medium text-slate-500 hover:text-slate-700"
        >
          Close
        </button>
      </div>

      <p className="mb-3 rounded-md bg-amber-50 p-2 text-xs text-amber-800">
        Static code analysis only — not a semantic explanation of what this code does.
      </p>

      {loadError && <p className="text-sm text-red-600">{loadError}</p>}

      {summary && !summary.analysis_available && !loadError && (
        <p className="text-sm text-slate-500">No analysis results are available for this repository yet.</p>
      )}

      {summary?.analysis_available && (
        <>
          <input
            type="text"
            placeholder="Filter files…"
            value={filterText}
            onChange={(event) => setFilterText(event.target.value)}
            className="mb-3 w-full rounded-md border border-slate-300 px-2 py-1 text-sm"
          />

          {filesTotal > files.length && (
            <p className="mb-2 text-xs text-slate-400">
              Showing {files.length} of {filesTotal} files.
            </p>
          )}

          <div className="flex gap-4">
            <ul className="flex flex-1 flex-col gap-1 text-sm">
              {filteredFiles.map((file) => (
                <FileTreeNode
                  key={file.id}
                  node={file}
                  depth={0}
                  expanded={expanded}
                  childrenByParent={childrenByParent}
                  selectedNodeId={selectedNodeId}
                  onToggle={toggleExpand}
                  onSelect={selectNode}
                />
              ))}
              {filteredFiles.length === 0 && (
                <li className="text-xs text-slate-400">No files match this filter.</li>
              )}
            </ul>

            <div className="flex-1">
              {detailError && <p className="text-sm text-red-600">{detailError}</p>}
              {selectedNodeId && !selectedDetail && !detailError && (
                <p className="text-sm text-slate-500">Loading…</p>
              )}
              {selectedDetail && <NodeDetailPanel detail={selectedDetail} facts={selectedFacts} />}
              {!selectedNodeId && (
                <p className="text-sm text-slate-500">Select a file or symbol to see its details.</p>
              )}
            </div>
          </div>
        </>
      )}
    </div>
  );
}

interface FileTreeNodeProps {
  node: NodeSummary;
  depth: number;
  expanded: Set<string>;
  childrenByParent: Record<string, NodeSummary[]>;
  selectedNodeId: string | null;
  onToggle: (node: NodeSummary) => void;
  onSelect: (node: NodeSummary) => void;
}

// Only files and classes can have children in Phase 2's model (file -> top-level
// symbols, class -> methods), so only those two types get an expand toggle.
function FileTreeNode({
  node,
  depth,
  expanded,
  childrenByParent,
  selectedNodeId,
  onToggle,
  onSelect,
}: FileTreeNodeProps) {
  const expandable = node.type === "file" || node.type === "class";
  const isExpanded = expanded.has(node.id);
  const children = childrenByParent[node.id] ?? [];

  return (
    <li>
      <div
        className={`flex items-center gap-1 rounded px-1 py-0.5 ${
          selectedNodeId === node.id ? "bg-indigo-50 text-indigo-800" : "hover:bg-slate-50"
        }`}
        style={{ paddingLeft: `${depth * 12}px` }}
      >
        {expandable ? (
          <button
            type="button"
            onClick={() => onToggle(node)}
            className="w-4 text-xs text-slate-400"
            aria-label={isExpanded ? "Collapse" : "Expand"}
          >
            {isExpanded ? "▾" : "▸"}
          </button>
        ) : (
          <span className="w-4" />
        )}
        <button type="button" onClick={() => onSelect(node)} className="flex-1 text-left">
          <span className="text-slate-400">{node.type}</span>{" "}
          <span className="font-medium text-slate-800">
            {node.type === "file" && node.relative_path ? node.relative_path : node.name}
          </span>
        </button>
      </div>
      {isExpanded && (
        <ul>
          {children.map((child) => (
            <FileTreeNode
              key={child.id}
              node={child}
              depth={depth + 1}
              expanded={expanded}
              childrenByParent={childrenByParent}
              selectedNodeId={selectedNodeId}
              onToggle={onToggle}
              onSelect={onSelect}
            />
          ))}
          {children.length === 0 && (
            <li
              className="text-xs text-slate-400"
              style={{ paddingLeft: `${(depth + 1) * 12}px` }}
            >
              No symbols found.
            </li>
          )}
        </ul>
      )}
    </li>
  );
}

function NodeDetailPanel({
  detail,
  facts,
}: {
  detail: NodeDetailResponse;
  facts: StructuralFactSummary[];
}) {
  const metadata = detail.metadata;
  const relativePath = typeof metadata.relative_path === "string" ? metadata.relative_path : null;
  const startLine = typeof metadata.start_line === "number" ? metadata.start_line : null;
  const endLine = typeof metadata.end_line === "number" ? metadata.end_line : null;
  const parameters = Array.isArray(metadata.parameters) ? (metadata.parameters as string[]) : [];
  const decorators = Array.isArray(metadata.decorators) ? (metadata.decorators as string[]) : [];
  const baseClasses = Array.isArray(metadata.base_classes) ? (metadata.base_classes as string[]) : [];
  const docstring = typeof metadata.docstring === "string" ? metadata.docstring : null;
  const returnAnnotation =
    typeof metadata.return_annotation === "string" ? metadata.return_annotation : null;
  const parseStatus = typeof metadata.parse_status === "string" ? metadata.parse_status : null;
  const parseErrorMessage =
    typeof metadata.parse_error_message === "string" ? metadata.parse_error_message : null;

  const breadcrumb = detail.parent_chain
    .slice()
    .reverse()
    .map((ancestor) => ancestor.name)
    .concat(detail.name)
    .join(" / ");

  return (
    <div className="rounded-md border border-slate-200 p-3 text-sm">
      <p className="text-xs text-slate-400">{breadcrumb}</p>
      <h4 className="mt-1 font-semibold text-slate-800">
        {detail.type} {detail.name}
      </h4>

      {relativePath && (
        <p className="text-xs text-slate-500">
          {relativePath}
          {startLine && endLine ? ` (lines ${startLine}-${endLine})` : ""}
        </p>
      )}

      {parseStatus === "error" && (
        <p className="mt-2 rounded-md bg-red-50 p-2 text-xs text-red-700">
          Parse error{parseErrorMessage ? `: ${parseErrorMessage}` : ""}
        </p>
      )}

      {baseClasses.length > 0 && (
        <p className="mt-2 text-xs text-slate-600">Inherits from: {baseClasses.join(", ")}</p>
      )}
      {decorators.length > 0 && <p className="text-xs text-slate-600">Decorators: {decorators.join(", ")}</p>}
      {parameters.length > 0 && <p className="text-xs text-slate-600">Parameters: {parameters.join(", ")}</p>}
      {returnAnnotation && <p className="text-xs text-slate-600">Returns: {returnAnnotation}</p>}
      {docstring && <p className="mt-2 whitespace-pre-wrap text-xs italic text-slate-600">{docstring}</p>}

      {facts.length > 0 && (
        <div className="mt-3">
          <p className="text-xs font-semibold text-slate-600">Structural facts ({facts.length})</p>
          <ul className="mt-1 flex flex-col gap-0.5">
            {facts.map((fact) => (
              <li key={fact.id} className="text-xs text-slate-500">
                {fact.fact_type} (line {fact.start_line}
                {fact.start_line !== fact.end_line ? `-${fact.end_line}` : ""})
                {fact.expression ? `: ${fact.expression}` : ""}
              </li>
            ))}
          </ul>
        </div>
      )}

      {detail.edges.length > 0 && (
        <div className="mt-3">
          <p className="text-xs font-semibold text-slate-600">Relationships ({detail.edges.length})</p>
          <ul className="mt-1 flex flex-col gap-0.5">
            {detail.edges.map((edge) => {
              // Prefer the real other-endpoint node's name (set whenever the
              // edge resolved to an actual node) over target_reference, the
              // raw call/import text — using target_reference here is what
              // made e.g. `tests` calling `build_and_check_dists` look like
              // a self-reference, since the literal call text in the
              // recursive-looking case is the current node's own name.
              // target_reference remains the only label available for
              // unresolved edges, where no other node exists.
              const label = edge.other_node_name ?? (
                edge.metadata.target_reference ? String(edge.metadata.target_reference) : null
              );
              const lineLabel =
                edge.start_line != null
                  ? ` [line ${edge.start_line}${
                      edge.end_line != null && edge.end_line !== edge.start_line
                        ? `-${edge.end_line}`
                        : ""
                    }]`
                  : "";
              return (
                <li key={edge.id} className="text-xs text-slate-500">
                  {edge.direction === "outgoing" ? "→" : "←"} {edge.type} ({edge.resolution_status})
                  {label ? `: ${label}` : ""}
                  {lineLabel}
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </div>
  );
}
