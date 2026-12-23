import {
  ApiError,
  type AnalysisJobSummary,
  type AnalysisSummary,
  type ApiErrorBody,
  type EdgeType,
  type NodeDetailResponse,
  type NodeType,
  type PaginatedEdges,
  type PaginatedNodes,
  type PaginatedStructuralFacts,
  type RepositoryCreateResponse,
  type RepositoryDetail,
  type RepositoryListItem,
  type ResolutionStatus,
  type SemanticExplanation,
  type SemanticGenerationJob,
} from "../types";

const BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${BASE_URL}${path}`, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });

  if (!response.ok) {
    let body: ApiErrorBody;
    try {
      body = (await response.json()) as ApiErrorBody;
    } catch {
      throw new ApiError(response.status, {
        error: { code: "unknown_error", message: response.statusText, details: {} },
      });
    }
    throw new ApiError(response.status, body);
  }

  return (await response.json()) as T;
}

export function createRepository(url: string): Promise<RepositoryCreateResponse> {
  return request<RepositoryCreateResponse>("/api/v1/repositories", {
    method: "POST",
    body: JSON.stringify({ url }),
  });
}

export function listRepositories(): Promise<RepositoryListItem[]> {
  return request<RepositoryListItem[]>("/api/v1/repositories");
}

export function getRepository(repositoryId: string): Promise<RepositoryDetail> {
  return request<RepositoryDetail>(`/api/v1/repositories/${repositoryId}`);
}

export function getAnalysisJob(jobId: string): Promise<AnalysisJobSummary> {
  return request<AnalysisJobSummary>(`/api/v1/analysis-jobs/${jobId}`);
}

export function listNodes(
  repositoryId: string,
  params: { type?: NodeType; parentId?: string; jobId?: string; limit?: number; offset?: number } = {},
): Promise<PaginatedNodes> {
  const query = new URLSearchParams();
  if (params.type) query.set("type", params.type);
  if (params.parentId) query.set("parent_id", params.parentId);
  if (params.jobId) query.set("job_id", params.jobId);
  query.set("limit", String(params.limit ?? 50));
  query.set("offset", String(params.offset ?? 0));
  return request<PaginatedNodes>(`/api/v1/repositories/${repositoryId}/nodes?${query.toString()}`);
}

export function getNode(nodeId: string): Promise<NodeDetailResponse> {
  return request<NodeDetailResponse>(`/api/v1/nodes/${nodeId}`);
}

export function listStructuralFacts(
  nodeId: string,
  params: { limit?: number; offset?: number } = {},
): Promise<PaginatedStructuralFacts> {
  const query = new URLSearchParams();
  query.set("limit", String(params.limit ?? 50));
  query.set("offset", String(params.offset ?? 0));
  return request<PaginatedStructuralFacts>(
    `/api/v1/nodes/${nodeId}/structural-facts?${query.toString()}`,
  );
}

export function listEdges(
  repositoryId: string,
  params: {
    type?: EdgeType;
    resolutionStatus?: ResolutionStatus;
    srcNodeId?: string;
    dstNodeId?: string;
    jobId?: string;
    limit?: number;
    offset?: number;
  } = {},
): Promise<PaginatedEdges> {
  const query = new URLSearchParams();
  if (params.type) query.set("type", params.type);
  if (params.resolutionStatus) query.set("resolution_status", params.resolutionStatus);
  if (params.srcNodeId) query.set("src_node_id", params.srcNodeId);
  if (params.dstNodeId) query.set("dst_node_id", params.dstNodeId);
  if (params.jobId) query.set("job_id", params.jobId);
  query.set("limit", String(params.limit ?? 50));
  query.set("offset", String(params.offset ?? 0));
  return request<PaginatedEdges>(`/api/v1/repositories/${repositoryId}/edges?${query.toString()}`);
}

export function listParseErrors(repositoryId: string): Promise<PaginatedNodes> {
  return request<PaginatedNodes>(`/api/v1/repositories/${repositoryId}/parse-errors`);
}

export function getAnalysisSummary(repositoryId: string): Promise<AnalysisSummary> {
  return request<AnalysisSummary>(`/api/v1/repositories/${repositoryId}/analysis-summary`);
}

export function requestExplanation(nodeId: string, force = false): Promise<SemanticGenerationJob> {
  return request<SemanticGenerationJob>(`/api/v1/nodes/${nodeId}/explanations`, {
    method: "POST",
    body: JSON.stringify({ force }),
  });
}

export function getExplanationJob(nodeId: string, jobId: string): Promise<SemanticGenerationJob> {
  return request<SemanticGenerationJob>(`/api/v1/nodes/${nodeId}/explanations/jobs/${jobId}`);
}

export function getCurrentExplanation(nodeId: string): Promise<SemanticExplanation> {
  return request<SemanticExplanation>(`/api/v1/nodes/${nodeId}/explanation`);
}
