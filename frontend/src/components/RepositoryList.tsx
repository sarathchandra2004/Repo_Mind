import { useEffect, useState } from "react";

import { listRepositories } from "../api/client";
import { isTerminalJobStatus, type RepositoryListItem } from "../types";

const POLL_INTERVAL_MS = 2000;

function hasActiveJob(repositories: RepositoryListItem[]): boolean {
  return repositories.some((repo) => repo.latest_job && !isTerminalJobStatus(repo.latest_job.status));
}

interface Props {
  refreshKey: number;
  onExplore?: (repositoryId: string) => void;
}

export function RepositoryList({ refreshKey, onExplore }: Props) {
  const [repositories, setRepositories] = useState<RepositoryListItem[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;

    // Re-fetches on a fixed interval, chained strictly sequentially (the next
    // fetch is only scheduled after the previous one resolves), so there is
    // never more than one in-flight request and therefore no risk of an
    // older response overwriting a newer one. Polling stops once every known
    // repository's latest job is in a terminal state — this is what keeps
    // "previously submitted repositories" in sync with an in-progress job
    // (e.g. one being watched by JobStatusView) without a manual page reload.
    async function poll() {
      try {
        const result = await listRepositories();
        if (cancelled) return;
        setRepositories(result);
        setError(null);
        if (hasActiveJob(result)) {
          timer = setTimeout(poll, POLL_INTERVAL_MS);
        }
      } catch {
        if (cancelled) return;
        setError("Could not load previously submitted repositories.");
        timer = setTimeout(poll, POLL_INTERVAL_MS);
      }
    }

    poll();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [refreshKey]);

  if (error) {
    return <p className="text-sm text-red-600">{error}</p>;
  }

  if (repositories.length === 0) {
    return <p className="text-sm text-slate-500">No repositories submitted yet.</p>;
  }

  return (
    <ul className="flex flex-col gap-2">
      {repositories.map((repo) => (
        <li
          key={repo.id}
          className="flex items-center justify-between rounded-md border border-slate-200 bg-white px-3 py-2 text-sm"
        >
          <div>
            <p className="font-medium text-slate-800">
              {repo.owner}/{repo.name}
            </p>
            <p className="text-xs text-slate-500">{repo.url}</p>
          </div>
          <div className="flex items-center gap-3">
            {repo.latest_job && (
              <span className="text-xs font-medium text-slate-500">{repo.latest_job.status}</span>
            )}
            {onExplore && repo.latest_job?.status === "ready" && (
              <button
                type="button"
                onClick={() => onExplore(repo.id)}
                className="rounded-md border border-slate-300 px-2 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                Explore source structure
              </button>
            )}
          </div>
        </li>
      ))}
    </ul>
  );
}
