import { useState } from "react";

import { JobStatusView } from "./components/JobStatusView";
import { RepositoryForm } from "./components/RepositoryForm";
import { RepositoryList } from "./components/RepositoryList";
import { SourceStructureExplorer } from "./components/SourceStructureExplorer";
import type { RepositoryCreateResponse } from "./types";

export default function App() {
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [listRefreshKey, setListRefreshKey] = useState(0);
  const [exploringRepositoryId, setExploringRepositoryId] = useState<string | null>(null);

  function handleSubmitted(result: RepositoryCreateResponse) {
    setActiveJobId(result.job_id);
    setListRefreshKey((key) => key + 1);
  }

  return (
    <div className="mx-auto flex min-h-screen max-w-4xl flex-col gap-6 px-4 py-10">
      <header>
        <h1 className="text-2xl font-bold text-slate-900">RepoMind</h1>
        <p className="text-sm text-slate-500">
          Phase 1: repository ingestion. Submit a public GitHub repository to clone and register
          it. Semantic analysis, the knowledge graph, and Q&amp;A are not implemented yet.
        </p>
      </header>

      <RepositoryForm onSubmitted={handleSubmitted} />

      {activeJobId && <JobStatusView jobId={activeJobId} />}

      {exploringRepositoryId && (
        <SourceStructureExplorer
          repositoryId={exploringRepositoryId}
          onClose={() => setExploringRepositoryId(null)}
        />
      )}

      <section>
        <h2 className="mb-2 text-sm font-semibold text-slate-700">Previously submitted repositories</h2>
        <RepositoryList refreshKey={listRefreshKey} onExplore={setExploringRepositoryId} />
      </section>
    </div>
  );
}
