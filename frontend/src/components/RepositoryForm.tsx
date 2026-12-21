import { useState, type FormEvent } from "react";

import { createRepository } from "../api/client";
import { ApiError, type RepositoryCreateResponse } from "../types";

interface Props {
  onSubmitted: (result: RepositoryCreateResponse) => void;
}

export function RepositoryForm({ onSubmitted }: Props) {
  const [url, setUrl] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);

    const trimmed = url.trim();
    if (!trimmed) {
      setError("Enter a GitHub repository URL.");
      return;
    }

    setSubmitting(true);
    try {
      const result = await createRepository(trimmed);
      setUrl("");
      onSubmitted(result);
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError("Could not reach the RepoMind API. Is the backend running?");
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <form onSubmit={handleSubmit} className="flex flex-col gap-3 rounded-lg border border-slate-200 bg-white p-4 shadow-sm">
      <label htmlFor="repo-url" className="text-sm font-medium text-slate-700">
        Public GitHub repository URL
      </label>
      <div className="flex gap-2">
        <input
          id="repo-url"
          type="text"
          value={url}
          onChange={(event) => setUrl(event.target.value)}
          placeholder="https://github.com/owner/repo"
          className="flex-1 rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-indigo-500 focus:outline-none focus:ring-1 focus:ring-indigo-500"
          disabled={submitting}
        />
        <button
          type="submit"
          disabled={submitting}
          className="rounded-md bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-500 disabled:cursor-not-allowed disabled:bg-indigo-300"
        >
          {submitting ? "Submitting…" : "Analyze"}
        </button>
      </div>
      {error && (
        <p role="alert" className="text-sm text-red-600">
          {error}
        </p>
      )}
      <p className="text-xs text-slate-500">
        Only public GitHub repositories are supported in this phase. Large repositories (over the
        configured size/file limits) will be rejected.
      </p>
    </form>
  );
}
