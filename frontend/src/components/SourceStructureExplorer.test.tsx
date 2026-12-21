import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import * as apiClient from "../api/client";
import type {
  AnalysisSummary,
  IncidentEdge,
  NodeDetailResponse,
  NodeSummary,
  PaginatedNodes,
  PaginatedStructuralFacts,
  StructuralFactSummary,
} from "../types";
import { SourceStructureExplorer } from "./SourceStructureExplorer";

const REPOSITORY_ID = "11111111-1111-1111-1111-111111111111";

function node(overrides: Partial<NodeSummary> = {}): NodeSummary {
  return {
    id: "22222222-2222-2222-2222-222222222222",
    analysis_job_id: "33333333-3333-3333-3333-333333333333",
    repository_id: REPOSITORY_ID,
    type: "file",
    name: "mod.py",
    parent_id: null,
    relative_path: null,
    evidence_classification: "confirmed_by_code",
    verification_status: "unverified",
    created_at: "2026-01-01T00:00:00Z",
    ...overrides,
  };
}

function incidentEdge(overrides: Partial<IncidentEdge> = {}): IncidentEdge {
  return {
    id: "edge-1",
    analysis_job_id: "job-1",
    repository_id: REPOSITORY_ID,
    src_node_id: "method-1",
    dst_node_id: null,
    type: "depends_on",
    evidence_classification: "confirmed_by_code",
    confidence: null,
    resolution_status: "unresolved",
    start_line: 10,
    end_line: 10,
    metadata: { target_reference: "os" },
    created_at: "2026-01-01T00:00:00Z",
    direction: "outgoing",
    other_node_name: null,
    other_node_type: null,
    ...overrides,
  };
}

function detail(overrides: Partial<NodeDetailResponse> = {}): NodeDetailResponse {
  const base = node();
  return {
    ...base,
    purpose: null,
    responsibilities: [],
    explanation: null,
    confidence: null,
    metadata: {},
    updated_at: "2026-01-01T00:00:00Z",
    parent_chain: [],
    structural_fact_count: 0,
    edges: [],
    ...overrides,
  };
}

function paginatedNodes(items: NodeSummary[], overrides: Partial<PaginatedNodes> = {}): PaginatedNodes {
  return { items, total: items.length, limit: 200, offset: 0, analysis_available: true, ...overrides };
}

function availableSummary(overrides: Partial<AnalysisSummary> = {}): AnalysisSummary {
  return {
    analysis_available: true,
    job_id: "33333333-3333-3333-3333-333333333333",
    commit_sha: "a".repeat(40),
    analyzer_version: "ast-v1",
    started_at: "2026-01-01T00:00:00Z",
    completed_at: "2026-01-01T00:01:00Z",
    node_counts_by_type: {},
    edge_counts_by_type: {},
    edge_counts_by_resolution_status: {},
    structural_fact_count: 0,
    files_with_parse_errors: 0,
    ...overrides,
  };
}

describe("SourceStructureExplorer", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("shows a message instead of the file list when no analysis is available", async () => {
    vi.spyOn(apiClient, "getAnalysisSummary").mockResolvedValue(
      availableSummary({ analysis_available: false, job_id: null, commit_sha: null, analyzer_version: null }),
    );
    vi.spyOn(apiClient, "listNodes").mockResolvedValue(paginatedNodes([], { analysis_available: false }));

    render(<SourceStructureExplorer repositoryId={REPOSITORY_ID} onClose={vi.fn()} />);

    expect(
      await screen.findByText("No analysis results are available for this repository yet."),
    ).toBeInTheDocument();
    expect(screen.queryByPlaceholderText("Filter files…")).not.toBeInTheDocument();
  });

  it("always shows the static-analysis-only disclaimer banner", async () => {
    vi.spyOn(apiClient, "getAnalysisSummary").mockResolvedValue(availableSummary());
    vi.spyOn(apiClient, "listNodes").mockResolvedValue(paginatedNodes([node()]));

    render(<SourceStructureExplorer repositoryId={REPOSITORY_ID} onClose={vi.fn()} />);

    expect(
      await screen.findByText(
        "Static code analysis only — not a semantic explanation of what this code does.",
      ),
    ).toBeInTheDocument();
  });

  it("lists files and filters them by name", async () => {
    const modNode = node({ id: "file-1", name: "mod.py" });
    const otherNode = node({ id: "file-2", name: "util.py" });
    vi.spyOn(apiClient, "getAnalysisSummary").mockResolvedValue(availableSummary());
    vi.spyOn(apiClient, "listNodes").mockResolvedValue(paginatedNodes([modNode, otherNode]));

    render(<SourceStructureExplorer repositoryId={REPOSITORY_ID} onClose={vi.fn()} />);

    expect(await screen.findByText("mod.py")).toBeInTheDocument();
    expect(screen.getByText("util.py")).toBeInTheDocument();

    fireEvent.change(screen.getByPlaceholderText("Filter files…"), { target: { value: "util" } });

    expect(screen.queryByText("mod.py")).not.toBeInTheDocument();
    expect(screen.getByText("util.py")).toBeInTheDocument();
  });

  it("notes when the file list is truncated", async () => {
    vi.spyOn(apiClient, "getAnalysisSummary").mockResolvedValue(availableSummary());
    vi.spyOn(apiClient, "listNodes").mockResolvedValue(
      paginatedNodes([node()], { total: 5 }),
    );

    render(<SourceStructureExplorer repositoryId={REPOSITORY_ID} onClose={vi.fn()} />);

    expect(await screen.findByText("Showing 1 of 5 files.")).toBeInTheDocument();
  });

  it("expands a file to show its top-level symbols, fetching children only once", async () => {
    const fileNode = node({ id: "file-1", type: "file", name: "mod.py" });
    const classNode = node({ id: "class-1", type: "class", name: "Foo", parent_id: "file-1" });
    const listNodesSpy = vi.spyOn(apiClient, "listNodes").mockImplementation((_repositoryId, params) => {
      if (params?.parentId === "file-1") {
        return Promise.resolve(paginatedNodes([classNode]));
      }
      return Promise.resolve(paginatedNodes([fileNode]));
    });
    vi.spyOn(apiClient, "getAnalysisSummary").mockResolvedValue(availableSummary());

    render(<SourceStructureExplorer repositoryId={REPOSITORY_ID} onClose={vi.fn()} />);

    await screen.findByText("mod.py");
    expect(listNodesSpy).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByLabelText("Expand"));
    expect(await screen.findByText("Foo")).toBeInTheDocument();
    expect(listNodesSpy).toHaveBeenCalledTimes(2);

    // Collapsing and re-expanding should not re-fetch already-loaded children.
    fireEvent.click(screen.getByLabelText("Collapse"));
    expect(screen.queryByText("Foo")).not.toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("Expand"));
    expect(await screen.findByText("Foo")).toBeInTheDocument();
    expect(listNodesSpy).toHaveBeenCalledTimes(2);
  });

  it("does not show an expand toggle for leaf symbol types", async () => {
    const functionNode = node({ id: "fn-1", type: "function", name: "helper" });
    vi.spyOn(apiClient, "getAnalysisSummary").mockResolvedValue(availableSummary());
    vi.spyOn(apiClient, "listNodes").mockResolvedValue(paginatedNodes([functionNode]));

    render(<SourceStructureExplorer repositoryId={REPOSITORY_ID} onClose={vi.fn()} />);

    await screen.findByText("helper");
    expect(screen.queryByLabelText("Expand")).not.toBeInTheDocument();
  });

  it("shows node detail — metadata, structural facts, and relationships — on selection", async () => {
    const methodNode = node({ id: "method-1", type: "method", name: "run" });
    const classAncestor = node({ id: "class-1", type: "class", name: "Foo" });
    const edge = incidentEdge();
    const fact: StructuralFactSummary = {
      id: "fact-1",
      analysis_job_id: "job-1",
      repository_id: REPOSITORY_ID,
      node_id: "method-1",
      fact_type: "if",
      start_line: 11,
      end_line: 12,
      expression: "x > 0",
      metadata: {},
      created_at: "2026-01-01T00:00:00Z",
    };
    const nodeDetail = detail({
      id: "method-1",
      type: "method",
      name: "run",
      metadata: {
        relative_path: "pkg/mod.py",
        start_line: 10,
        end_line: 15,
        parameters: ["self", "count"],
        docstring: "Runs the thing.",
      },
      parent_chain: [classAncestor],
      structural_fact_count: 1,
      edges: [edge],
    });

    vi.spyOn(apiClient, "getAnalysisSummary").mockResolvedValue(availableSummary());
    vi.spyOn(apiClient, "listNodes").mockResolvedValue(paginatedNodes([methodNode]));
    vi.spyOn(apiClient, "getNode").mockResolvedValue(nodeDetail);
    const factsResult: PaginatedStructuralFacts = {
      items: [fact],
      total: 1,
      limit: 200,
      offset: 0,
      analysis_available: true,
    };
    vi.spyOn(apiClient, "listStructuralFacts").mockResolvedValue(factsResult);

    render(<SourceStructureExplorer repositoryId={REPOSITORY_ID} onClose={vi.fn()} />);

    fireEvent.click(await screen.findByText("run"));

    expect(await screen.findByText("pkg/mod.py (lines 10-15)")).toBeInTheDocument();
    expect(screen.getByText("Parameters: self, count")).toBeInTheDocument();
    expect(screen.getByText("Runs the thing.")).toBeInTheDocument();
    expect(screen.getByText("Foo / run")).toBeInTheDocument();
    expect(screen.getByText("Structural facts (1)")).toBeInTheDocument();
    expect(screen.getByText("if (line 11-12): x > 0")).toBeInTheDocument();
    expect(screen.getByText("Relationships (1)")).toBeInTheDocument();
    expect(screen.getByText("→ depends_on (unresolved): os [line 10]")).toBeInTheDocument();
  });

  it("shows duplicate basenames disambiguated by repository-relative path", async () => {
    const first = node({
      id: "file-1",
      name: "__init__.py",
      relative_path: "src/pkg_a/__init__.py",
    });
    const second = node({
      id: "file-2",
      name: "__init__.py",
      relative_path: "src/pkg_b/__init__.py",
    });
    vi.spyOn(apiClient, "getAnalysisSummary").mockResolvedValue(availableSummary());
    vi.spyOn(apiClient, "listNodes").mockResolvedValue(paginatedNodes([first, second]));

    render(<SourceStructureExplorer repositoryId={REPOSITORY_ID} onClose={vi.fn()} />);

    expect(await screen.findByText("src/pkg_a/__init__.py")).toBeInTheDocument();
    expect(screen.getByText("src/pkg_b/__init__.py")).toBeInTheDocument();
    // The two files must not render as indistinguishable "__init__.py" entries.
    expect(screen.queryAllByText("__init__.py")).toHaveLength(0);

    fireEvent.change(screen.getByPlaceholderText("Filter files…"), { target: { value: "pkg_b" } });
    expect(screen.queryByText("src/pkg_a/__init__.py")).not.toBeInTheDocument();
    expect(screen.getByText("src/pkg_b/__init__.py")).toBeInTheDocument();
  });

  it("renders a resolved call edge using the other node's real name, not the raw call text (regression: recursive-looking self-call)", async () => {
    // Mirrors the noxfile.py `tests` -> `build_and_check_dists` call: the
    // literal call-site text inside `tests` is `build_and_check_dists`,
    // which is also this node's own name — rendering target_reference
    // verbatim made it look like a self-reference, even though the
    // persisted edge correctly points from `tests` to this node.
    const targetNode = node({ id: "fn-1", type: "function", name: "build_and_check_dists" });
    const incomingCall = incidentEdge({
      id: "edge-call",
      src_node_id: "test-node-1",
      dst_node_id: "fn-1",
      type: "calls",
      resolution_status: "resolved",
      start_line: 46,
      end_line: 46,
      metadata: { target_reference: "build_and_check_dists" },
      direction: "incoming",
      other_node_name: "tests",
      other_node_type: "function",
    });
    const nodeDetail = detail({
      id: "fn-1",
      type: "function",
      name: "build_and_check_dists",
      edges: [incomingCall],
    });

    vi.spyOn(apiClient, "getAnalysisSummary").mockResolvedValue(availableSummary());
    vi.spyOn(apiClient, "listNodes").mockResolvedValue(paginatedNodes([targetNode]));
    vi.spyOn(apiClient, "getNode").mockResolvedValue(nodeDetail);
    vi.spyOn(apiClient, "listStructuralFacts").mockResolvedValue({
      items: [],
      total: 0,
      limit: 200,
      offset: 0,
      analysis_available: true,
    });

    render(<SourceStructureExplorer repositoryId={REPOSITORY_ID} onClose={vi.fn()} />);

    fireEvent.click(await screen.findByText("build_and_check_dists"));

    expect(await screen.findByText("← calls (resolved): tests [line 46]")).toBeInTheDocument();
    expect(screen.queryByText("← calls (resolved): build_and_check_dists [line 46]")).not.toBeInTheDocument();
  });

  it("keeps repeated calls to the same unresolved target distinguishable by line number", async () => {
    // Mirrors noxfile.py's three `session.run(...)` call sites at lines
    // 38-40: all share type=calls, resolution_status=unresolved, and the
    // same target_reference, so line number is the only thing that tells
    // them apart in the UI without dropping any call-site evidence.
    const sessionCalls = [38, 39, 40].map((line) =>
      incidentEdge({
        id: `edge-session-run-${line}`,
        type: "calls",
        resolution_status: "unresolved",
        start_line: line,
        end_line: line,
        metadata: { target_reference: "session.run" },
        direction: "outgoing",
      }),
    );
    const nodeDetail = detail({ edges: sessionCalls });

    vi.spyOn(apiClient, "getAnalysisSummary").mockResolvedValue(availableSummary());
    vi.spyOn(apiClient, "listNodes").mockResolvedValue(paginatedNodes([node()]));
    vi.spyOn(apiClient, "getNode").mockResolvedValue(nodeDetail);
    vi.spyOn(apiClient, "listStructuralFacts").mockResolvedValue({
      items: [],
      total: 0,
      limit: 200,
      offset: 0,
      analysis_available: true,
    });

    render(<SourceStructureExplorer repositoryId={REPOSITORY_ID} onClose={vi.fn()} />);

    fireEvent.click(await screen.findByText("mod.py"));

    expect(await screen.findByText("→ calls (unresolved): session.run [line 38]")).toBeInTheDocument();
    expect(screen.getByText("→ calls (unresolved): session.run [line 39]")).toBeInTheDocument();
    expect(screen.getByText("→ calls (unresolved): session.run [line 40]")).toBeInTheDocument();
  });

  it("shows an error message when loading fails, and calls onClose when closed", async () => {
    vi.spyOn(apiClient, "getAnalysisSummary").mockRejectedValue(new Error("network error"));
    vi.spyOn(apiClient, "listNodes").mockRejectedValue(new Error("network error"));
    const onClose = vi.fn();

    render(<SourceStructureExplorer repositoryId={REPOSITORY_ID} onClose={onClose} />);

    expect(
      await screen.findByText("Could not load the source structure for this repository."),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByText("Close"));
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
