import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import * as apiClient from "../api/client";
import type { RepositoryListItem } from "../types";
import { RepositoryList } from "./RepositoryList";

function repo(overrides: Partial<RepositoryListItem> = {}): RepositoryListItem {
  return {
    id: "11111111-1111-1111-1111-111111111111",
    url: "https://github.com/octocat/Hello-World",
    owner: "octocat",
    name: "Hello-World",
    default_branch: "main",
    reported_size_kb: 10,
    resolved_commit_sha: "abc123",
    created_at: "2026-01-01T00:00:00Z",
    latest_job: {
      id: "22222222-2222-2222-2222-222222222222",
      repository_id: "11111111-1111-1111-1111-111111111111",
      status: "queued",
      stage_progress: {},
      error_code: null,
      error_message: null,
      created_at: "2026-01-01T00:00:00Z",
      started_at: null,
      completed_at: null,
    },
    ...overrides,
  };
}

// Helper: flush the microtask queue (pending promise resolutions) without
// advancing fake timers, wrapped in `act` so the resulting React state
// updates are applied before the next assertion.
async function flushMicrotasks() {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });
}

async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

describe("RepositoryList", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("re-fetches and reflects a job reaching 'ready' without a page reload", async () => {
    const queued = repo({ latest_job: { ...repo().latest_job!, status: "queued" } });
    const ready = repo({ latest_job: { ...repo().latest_job!, status: "ready" } });

    const listSpy = vi
      .spyOn(apiClient, "listRepositories")
      .mockResolvedValueOnce([queued])
      .mockResolvedValueOnce([ready]);

    render(<RepositoryList refreshKey={0} />);
    await flushMicrotasks();

    expect(screen.getByText("queued")).toBeInTheDocument();
    expect(listSpy).toHaveBeenCalledTimes(1);

    // Advance past the poll interval; the stale "queued" entry should become
    // "ready" automatically, with no action taken from outside this component
    // (no page reload, no parent re-render).
    await advance(2000);

    expect(screen.getByText("ready")).toBeInTheDocument();
    expect(listSpy).toHaveBeenCalledTimes(2);
  });

  it("stops polling once every repository's latest job is terminal", async () => {
    const ready = repo({ latest_job: { ...repo().latest_job!, status: "ready" } });
    const listSpy = vi.spyOn(apiClient, "listRepositories").mockResolvedValue([ready]);

    render(<RepositoryList refreshKey={0} />);
    await flushMicrotasks();
    expect(listSpy).toHaveBeenCalledTimes(1);

    await advance(10_000);

    // No further polling once the only known job is terminal.
    expect(listSpy).toHaveBeenCalledTimes(1);
  });

  it("keeps polling across a failed request instead of giving up permanently", async () => {
    const queued = repo({ latest_job: { ...repo().latest_job!, status: "queued" } });
    const ready = repo({ latest_job: { ...repo().latest_job!, status: "ready" } });

    const listSpy = vi
      .spyOn(apiClient, "listRepositories")
      .mockResolvedValueOnce([queued])
      .mockRejectedValueOnce(new Error("network error"))
      .mockResolvedValueOnce([ready]);

    render(<RepositoryList refreshKey={0} />);
    await flushMicrotasks();
    expect(screen.getByText("queued")).toBeInTheDocument();

    await advance(2000);
    expect(screen.getByText("Could not load previously submitted repositories.")).toBeInTheDocument();

    await advance(2000);
    expect(screen.getByText("ready")).toBeInTheDocument();
    expect(listSpy).toHaveBeenCalledTimes(3);
  });

  it("stops polling and does not update state after unmount", async () => {
    const queued = repo({ latest_job: { ...repo().latest_job!, status: "queued" } });
    const listSpy = vi.spyOn(apiClient, "listRepositories").mockResolvedValue([queued]);

    const { unmount } = render(<RepositoryList refreshKey={0} />);
    await flushMicrotasks();
    expect(listSpy).toHaveBeenCalledTimes(1);

    unmount();

    await advance(10_000);

    // Only the initial fetch happened; the pending timer was cleared on unmount.
    expect(listSpy).toHaveBeenCalledTimes(1);
  });

  it("restarts cleanly on repeated submissions (refreshKey change) without duplicate polling loops", async () => {
    const ready = repo({ latest_job: { ...repo().latest_job!, status: "ready" } });
    const queuedAgain = repo({
      id: "33333333-3333-3333-3333-333333333333",
      latest_job: { ...repo().latest_job!, id: "44444444-4444-4444-4444-444444444444", status: "queued" },
    });

    const listSpy = vi
      .spyOn(apiClient, "listRepositories")
      .mockResolvedValueOnce([ready])
      .mockResolvedValueOnce([ready, queuedAgain])
      .mockResolvedValue([ready, queuedAgain]);

    const { rerender } = render(<RepositoryList refreshKey={0} />);
    await flushMicrotasks();
    expect(listSpy).toHaveBeenCalledTimes(1);

    // A second submission bumps refreshKey — the old (now-terminal, non-polling)
    // effect must be torn down and a fresh fetch issued, not left stale or
    // duplicated into two concurrent polling loops.
    rerender(<RepositoryList refreshKey={1} />);
    await flushMicrotasks();

    expect(listSpy).toHaveBeenCalledTimes(2);
    expect(screen.getAllByText("queued")).toHaveLength(1);

    // Only one polling loop should be active: advancing time once should
    // trigger exactly one more fetch, not two.
    await advance(2000);
    expect(listSpy).toHaveBeenCalledTimes(3);
  });
});
