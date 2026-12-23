/** Mirrors backend/app/models/analysis_job.py AnalysisJobStatus. Phase 1 only
 * ever produces queued/ingesting/ready/failed; the rest are reserved for
 * later phases and rendered generically if they ever appear. */
export type AnalysisJobStatus =
  | "queued"
  | "ingesting"
  | "analyzing_structure"
  | "analyzing_docs"
  | "synthesizing"
  | "constructing_graph"
  | "validating"
  | "ready"
  | "failed";

/** Jobs in these statuses will never change again, so polling can stop. */
export const TERMINAL_JOB_STATUSES: readonly AnalysisJobStatus[] = ["ready", "failed"];

export function isTerminalJobStatus(status: AnalysisJobStatus): boolean {
  return TERMINAL_JOB_STATUSES.includes(status);
}

export interface AnalysisJobSummary {
  id: string;
  repository_id: string;
  status: AnalysisJobStatus;
  stage_progress: Record<string, string>;
  error_code: string | null;
  error_message: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface RepositoryListItem {
  id: string;
  url: string;
  owner: string;
  name: string;
  default_branch: string | null;
  reported_size_kb: number | null;
  resolved_commit_sha: string | null;
  created_at: string;
  latest_job: AnalysisJobSummary | null;
}

export type RepositoryDetail = RepositoryListItem;

export interface RepositoryCreateResponse {
  repository_id: string;
  job_id: string;
  status: AnalysisJobStatus;
}

/** Mirrors backend/app/models/enums.py NodeType. Phase 2 only ever
 * produces file/class/function/method/test; the rest are reserved for
 * Phase 3+ conceptual nodes. */
export type NodeType =
  | "repository"
  | "subsystem"
  | "capability"
  | "responsibility"
  | "module"
  | "algorithm"
  | "directory"
  | "file"
  | "class"
  | "function"
  | "method"
  | "config"
  | "test";

export type EdgeType =
  | "contains"
  | "implements"
  | "contributes_to"
  | "depends_on"
  | "calls"
  | "configures"
  | "tested_by"
  | "related_to";

export type ResolutionStatus = "resolved" | "unresolved" | "ambiguous";

export interface NodeSummary {
  id: string;
  analysis_job_id: string;
  repository_id: string;
  type: NodeType;
  name: string;
  parent_id: string | null;
  /** Repository-relative path of the file this node belongs to. Present
   * for every node type — lets callers disambiguate same-named
   * files/symbols in different directories (e.g. two `__init__.py`). */
  relative_path: string | null;
  evidence_classification: string;
  verification_status: string;
  created_at: string;
}

/** Always null/empty in Phase 2 (purpose/explanation/responsibilities are
 * populated by Phase 3 synthesis) — present here only because the backend
 * schema always includes them. `metadata` carries everything Phase 2
 * actually produces: qualified_name, relative_path, start_line, end_line,
 * parameters, return_annotation, decorators, base_classes, is_async,
 * docstring, and (for files) parse_status/parse_error_message/
 * parse_error_line. */
export interface NodeDetail extends NodeSummary {
  purpose: string | null;
  responsibilities: string[];
  explanation: string | null;
  confidence: number | null;
  metadata: Record<string, unknown>;
  updated_at: string;
}

export interface EdgeSummary {
  id: string;
  analysis_job_id: string;
  repository_id: string;
  src_node_id: string;
  dst_node_id: string | null;
  type: EdgeType;
  evidence_classification: string;
  confidence: number | null;
  resolution_status: ResolutionStatus;
  start_line: number | null;
  end_line: number | null;
  metadata: Record<string, unknown>;
  created_at: string;
}

export interface StructuralFactSummary {
  id: string;
  analysis_job_id: string;
  repository_id: string;
  node_id: string | null;
  fact_type: string;
  start_line: number;
  end_line: number;
  expression: string | null;
  metadata: Record<string, unknown>;
  created_at: string;
}

/** An edge incident to the node being displayed, enriched with the
 * *other* endpoint's identity. `metadata.target_reference` is the raw
 * syntactic reference text the analyzer saw (e.g. "session.run") —
 * prefer `other_node_name` when it's set (resolved/ambiguous edges);
 * target_reference remains the only identifying text for unresolved
 * edges, where no real other node exists. */
export interface IncidentEdge extends EdgeSummary {
  direction: "incoming" | "outgoing";
  other_node_name: string | null;
  other_node_type: NodeType | null;
}

export interface NodeDetailResponse extends NodeDetail {
  parent_chain: NodeSummary[];
  structural_fact_count: number;
  edges: IncidentEdge[];
}

export interface PaginatedNodes {
  items: NodeSummary[];
  total: number;
  limit: number;
  offset: number;
  analysis_available: boolean;
}

export interface PaginatedEdges {
  items: EdgeSummary[];
  total: number;
  limit: number;
  offset: number;
  analysis_available: boolean;
}

export interface PaginatedStructuralFacts {
  items: StructuralFactSummary[];
  total: number;
  limit: number;
  offset: number;
  analysis_available: boolean;
}

export interface AnalysisSummary {
  analysis_available: boolean;
  job_id: string | null;
  commit_sha: string | null;
  analyzer_version: string | null;
  started_at: string | null;
  completed_at: string | null;
  node_counts_by_type: Record<string, number>;
  edge_counts_by_type: Record<string, number>;
  edge_counts_by_resolution_status: Record<string, number>;
  structural_fact_count: number;
  files_with_parse_errors: number;
}

/** Mirrors backend/app/models/enums.py ClaimCategory. */
export type ClaimCategory =
  | "purpose"
  | "responsibility"
  | "behavior"
  | "input"
  | "output"
  | "side_effect"
  | "edge_case"
  | "implementation_logic"
  | "condition"
  | "algorithm"
  | "error_handling"
  | "relationship";

export type EvidenceClassification = "documented" | "confirmed_by_code" | "inferred" | "unknown";

/** Mirrors backend/app/models/enums.py VerificationStatus — Phase 3B's
 * Layer 2 (deterministic) + Layer 3 (LLM evidence review) merged outcome
 * for one claim. */
export type VerificationStatus = "unverified" | "auto_validated" | "contradicted" | "stale";

export type SemanticValidationStatus =
  | "valid"
  | "rejected_schema"
  | "rejected_evidence"
  | "rejected_source_reference"
  | "provider_error";

/** Mirrors backend/app/models/enums.py SemanticGenerationJobStatus. */
export type SemanticGenerationJobStatus = "queued" | "running" | "succeeded" | "failed";

export interface EvidenceReference {
  file_path: string;
  start_line: number | null;
  end_line: number | null;
  symbol: string | null;
}

export interface SemanticExplanationClaim {
  id: string;
  category: ClaimCategory;
  text: string;
  evidence_classification: EvidenceClassification;
  evidence_references: EvidenceReference[];
  /** Present only when Phase 3B's verification layers downgraded
   * evidence_classification from this original, model-emitted value. */
  llm_evidence_classification: EvidenceClassification | null;
  verification_status: VerificationStatus;
  verification_notes: string[];
}

export interface SemanticExplanation {
  id: string;
  target_node_id: string;
  repository_id: string;
  analysis_job_id: string;
  commit_sha: string;
  claims: SemanticExplanationClaim[];
  provider: string;
  model: string;
  validation_status: SemanticValidationStatus;
  validation_errors: string[];
  is_current: boolean;
  generated_at: string;
  input_tokens: number | null;
  output_tokens: number | null;
  estimated_cost_usd: number | null;
}

export interface SemanticGenerationJob {
  id: string;
  target_node_id: string;
  repository_id: string;
  analysis_job_id: string;
  requested_commit_sha: string;
  status: SemanticGenerationJobStatus;
  resulting_explanation_id: string | null;
  error_code: string | null;
  error_message: string | null;
  requested_at: string;
  started_at: string | null;
  completed_at: string | null;
}

export const TERMINAL_SEMANTIC_JOB_STATUSES: readonly SemanticGenerationJobStatus[] = [
  "succeeded",
  "failed",
];

export function isTerminalSemanticJobStatus(status: SemanticGenerationJobStatus): boolean {
  return TERMINAL_SEMANTIC_JOB_STATUSES.includes(status);
}

export interface ApiErrorBody {
  error: {
    code: string;
    message: string;
    details: Record<string, unknown>;
  };
}

export class ApiError extends Error {
  code: string;
  details: Record<string, unknown>;
  status: number;

  constructor(status: number, body: ApiErrorBody) {
    super(body.error.message);
    this.status = status;
    this.code = body.error.code;
    this.details = body.error.details;
  }
}
