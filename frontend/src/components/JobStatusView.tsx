import { useEffect, useState } from "react";

import { getAnalysisJob } from "../api/client";
import { isTerminalJobStatus, type AnalysisJobStatus, type AnalysisJobSummary } from "../types";

const STAGE_LABELS: Record<string, string> = {
  "ingesting:started": "Starting ingestion",
  "ingesting:fetching_metadata": "Fetching repository metadata from GitHub",
  "ingesting:cloning": "Cloning repository",
  "ingesting:completed": "Ingestion complete",
  "analyzing_structure:started": "Analyzing source structure",
  "analyzing_structure:completed": "Source structure analysis complete",
};

function stageLabel(key: string): string {
  return STAGE_LABELS[key] ?? key;
}

interface Props {
  jobId: string;
  pollIntervalMs?: number;
}

export function JobStatusView({ jobId, pollIntervalMs = 1500 }: Props) {
  const [job, setJob] = useState<AnalysisJobSummary | null>(null);
  const [pollError, setPollError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;

    async function poll() {
      try {
        const result = await getAnalysisJob(jobId);
        if (cancelled) return;
        setJob(result);
        setPollError(null);
        if (!isTerminalJobStatus(result.status)) {
          timer = setTimeout(poll, pollIntervalMs);
        }
      } catch {
        if (cancelled) return;
        setPollError("Lost contact with the RepoMind API while checking job status.");
        timer = setTimeout(poll, pollIntervalMs);
      }
    }

    poll();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [jobId, pollIntervalMs]);

  if (!job) {
    return <p className="text-sm text-slate-500">Loading job status…</p>;
  }

  const stages = Object.entries(job.stage_progress).sort(([, a], [, b]) => a.localeCompare(b));

  return (
    <div className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm">
      <div className="mb-3 flex items-center justify-between">
        <h3 className="text-sm font-semibold text-slate-700">Job {job.id.slice(0, 8)}</h3>
        <StatusBadge status={job.status} />
      </div>

      {stages.length > 0 && (
        <ol className="mb-3 flex flex-col gap-1 border-l-2 border-slate-200 pl-3">
          {stages.map(([stage, timestamp]) => (
            <li key={stage} className="text-xs text-slate-600">
              <span className="font-medium">{stageLabel(stage)}</span>{" "}
              <span className="text-slate-400">— {new Date(timestamp).toLocaleTimeString()}</span>
            </li>
          ))}
        </ol>
      )}

      {job.status === "ready" && (
        <p className="text-sm text-emerald-700">
          Repository ingested successfully. Semantic analysis and the knowledge graph are not
          implemented yet in this phase.
        </p>
      )}

      {job.status === "failed" && (
        <div className="rounded-md bg-red-50 p-3 text-sm text-red-700">
          <p className="font-medium">Ingestion failed{job.error_code ? ` (${job.error_code})` : ""}</p>
          {job.error_message && <p className="mt-1">{job.error_message}</p>}
        </div>
      )}

      {pollError && <p className="mt-2 text-xs text-amber-600">{pollError}</p>}
    </div>
  );
}

function StatusBadge({ status }: { status: AnalysisJobStatus }) {
  const styles: Record<string, string> = {
    queued: "bg-slate-100 text-slate-700",
    ingesting: "bg-amber-100 text-amber-700",
    analyzing_structure: "bg-amber-100 text-amber-700",
    ready: "bg-emerald-100 text-emerald-700",
    failed: "bg-red-100 text-red-700",
  };
  const style = styles[status] ?? "bg-slate-100 text-slate-700";

  return <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${style}`}>{status}</span>;
}
