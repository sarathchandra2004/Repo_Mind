# RepoMind

> Understand any codebase, from its purpose to its deepest logic.

**Status: Phase 1 implemented.** RepoMind can take a public GitHub repository
URL, validate it, clone it into an isolated workspace, and track that as a
job through a Postgres-backed API and worker — with a React UI to submit
URLs and watch job status. Everything past that (semantic understanding,
the knowledge graph, Q&A, export/import, advanced visualization) is **not
implemented** and is still planning-stage; see the Scope section below and
`docs/DEVELOPMENT_PLAN.md`.

## What RepoMind Is (end goal)

RepoMind is an AI-assisted platform for turning an unfamiliar GitHub
repository into an interactive, hierarchical, evidence-based explanation
of itself: what it does, why it exists, what each subsystem is
responsible for, and how the actual code implements that responsibility —
down to individual functions, with every claim traceable to source. See
`docs/PROJECT_VISION.md` for the full problem statement and product
principles, and `docs/DEVELOPMENT_PLAN.md` for the phased plan toward it.

**Phase 2 (semantic analysis) has not been started and requires explicit
approval before work begins.**

## What Phase 1 Actually Does

- Accepts a public GitHub repository URL via the UI or API.
- Validates the URL (host allowlist — `github.com` only; shape check).
- Looks up repository metadata via the GitHub REST API before cloning
  (existence, visibility, default branch, reported size) and rejects
  private repositories and repositories over the configured size limit
  up front.
- Clones the repository with `git` into an isolated, per-job workspace
  directory, enforcing a wall-clock timeout and a size/file-count cap
  that is checked **while the clone is in progress**, not only after.
- Records the repository and the job's state transitions
  (`queued → ingesting → ready` or `failed`) in Postgres.
- A separate worker process polls for queued jobs, claims them, runs the
  clone, and reaps jobs that were claimed but abandoned (e.g. a crashed
  worker) after a configurable timeout.
- The frontend lets you submit a URL, see the job's stage progress update
  live (polling), and see prior repositories/jobs.

It does **not** parse, analyze, explain, or answer questions about the
code it clones — it only validates, fetches metadata, clones, and tracks
job state. That is intentional: Phase 1's scope is the ingestion
boundary, not understanding.

## Architecture

```
frontend (React/Vite, served by nginx)
    │  /api/* reverse-proxied to:
    ▼
api (FastAPI)  ───────────────┐
    │                         │
    ▼                         ▼
Postgres (repositories,   worker (same backend image,
          analysis_jobs)      polls + claims + clones)
                               │
                               ▼
                         isolated workspace dir per job
                         (Docker volume `workspaces`)
```

`api` only ever reads/writes job and repository rows and never executes a
clone itself; `worker` is the only process that runs `git` and touches the
filesystem workspace. Both share the same Docker image
(`backend/Dockerfile`) and differ only in their Compose `command:`.

## Security Protections Implemented

- **No shell execution.** Every subprocess call (`git`, in
  `backend/app/services/git_clone.py`) is invoked with an explicit
  argument list and `shell=False` (the subprocess default) — never a
  shell string, so there is no shell-injection surface from a
  user-supplied URL.
- **Host allowlist.** Only `github.com` URLs are accepted
  (`REPOMIND_ALLOWED_REPOSITORY_HOSTS`); anything else is rejected before
  any network call is made.
- **No code execution.** RepoMind clones source, it never imports,
  `eval`s, or runs anything from the cloned repository.
- **Isolated per-job workspace.** Each job gets its own directory under
  `REPOMIND_WORKSPACE_ROOT`; workspaces are removed on job failure and are
  eligible for retention-based cleanup (`REPOMIND_WORKSPACE_RETENTION_HOURS`).
- **Explicit timeouts everywhere network/subprocess-bound:**
  `REPOMIND_CLONE_TIMEOUT_SECONDS`, `REPOMIND_GITHUB_API_TIMEOUT_SECONDS`.
  A clone that exceeds its timeout is killed, not left running.
- **Size and file-count enforcement during the clone**, not just as a
  post-hoc check: the clone subprocess's output directory is polled every
  `REPOMIND_SIZE_POLL_INTERVAL_SECONDS` while it runs, and the clone is
  killed immediately if `REPOMIND_MAX_REPOSITORY_SIZE_MB` or
  `REPOMIND_MAX_ANALYZED_FILES` is exceeded, rather than waiting for the
  clone to finish and checking afterward.
- **Pre-clone size rejection.** The GitHub API's reported repository size
  is checked before cloning starts at all, so an obviously-oversized
  repository never reaches the clone step.
- **Private repositories are rejected**, consistent with the "public
  GitHub only" requirement — RepoMind never attempts to clone a repo it
  can't already see is public via the GitHub API.
- **`--quiet` on `git clone`.** Without it, a long clone's continuous
  stderr progress output could fill the OS pipe buffer and deadlock,
  since the clone-monitoring loop only reads subprocess output after
  polling, not continuously. (See the docstring in `git_clone.py`.)

**Known gap, documented rather than hidden:** the GitHub metadata lookup
and the `git clone` both still depend on GitHub's availability and
unauthenticated rate limit (60 req/hour per IP) — see Known Limitations.

## API Endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | Liveness — process is up. |
| `GET` | `/health/ready` | Readiness — process is up *and* can reach Postgres. |
| `POST` | `/api/v1/repositories` | Submit a GitHub URL; creates (or reuses) a `repositories` row and a new `analysis_jobs` row; returns `202 Accepted`. |
| `GET` | `/api/v1/repositories` | List known repositories with their latest job. |
| `GET` | `/api/v1/repositories/{repository_id}` | Get one repository's detail + latest job. |
| `GET` | `/api/v1/analysis-jobs/{job_id}` | Get a single job's status, stage progress, and error (if failed). |

All error responses use a consistent JSON schema: `{"error_code": "...",
"message": "..."}` (see `app/core/errors.py`), with codes including
`invalid_url`, `unsupported_host`, `repository_unavailable`,
`repository_too_large`, `job_not_found`, `repository_not_found`.

## Database Tables

Defined in `backend/alembic/versions/0001_initial_schema.py` (authoritative
DDL) and `backend/app/models/`:

- **`repositories`** — one row per distinct repo URL/slug: `id`, `url`,
  `owner`, `name`, `slug` (unique), `default_branch`,
  `reported_size_kb`, `is_private`, `resolved_commit_sha`,
  `workspace_path`, timestamps.
- **`analysis_jobs`** — one row per ingestion attempt: `id`,
  `repository_id` (FK, cascade delete), `status` (native Postgres enum:
  `queued`, `ingesting`, `analyzing_structure`, `analyzing_docs`,
  `synthesizing`, `constructing_graph`, `validating`, `ready`, `failed` —
  Phase 1 only ever produces `queued`/`ingesting`/`ready`/`failed`; the
  rest are reserved for later phases so the enum doesn't need a migration
  then), `stage_progress` (JSONB — stage name → timestamp entered),
  `error_code`, `error_message`, `claimed_by`, `claimed_at`, `started_at`,
  `completed_at`, timestamps.

## Prerequisites

- Docker and Docker Compose (v2 CLI plugin — `docker compose`, not
  `docker-compose`).
- For local (non-Docker) backend development/tests: Python 3.12, a
  disposable Postgres instance (schema uses Postgres-native JSONB and
  enum types, so SQLite will not work).
- For local (non-Docker) frontend development: Node.js 18+.

## Running It

```sh
cp .env.example .env     # edit if you need non-default ports/credentials
docker compose up -d --build
```

This starts four containers: `db` (Postgres), `api` (FastAPI, runs
`alembic upgrade head` on startup), `worker` (polls and processes
ingestion jobs), `frontend` (nginx serving the built React app, proxying
`/api/*` to `api` internally).

- Frontend: http://localhost:5173
- API directly: http://localhost:8001 (mapped from the container's
  internal port 8000 — 8000 is left unmapped on the host by default since
  it's a common conflict with other local services; override with
  `REPOMIND_API_HOST_PORT` in `.env` if you need a different host port)
- Health: `curl http://localhost:8001/health/ready`

To raise GitHub's unauthenticated rate limit (60 requests/hour per
source IP, shared across every container using the same host egress —
see Known Limitations), set `REPOMIND_GITHUB_TOKEN` in `.env` to a GitHub
personal access token with no special scopes needed (only public,
unauthenticated-equivalent read access is used).

Stop everything with `docker compose down` (add `-v` to also drop the
Postgres volume and cloned-repo workspace volume).

## Running Tests

### Backend

Tests require a disposable Postgres instance (not the same one Compose
uses for the app) — the suite drops and recreates the `public` schema at
the start of every run, so do not point it at a database you care about:

```sh
docker run -d --name repomind-test-db -p 55432:5432 \
  -e POSTGRES_USER=repomind -e POSTGRES_PASSWORD=repomind -e POSTGRES_DB=repomind_test \
  postgres:16-alpine

cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest            # 67 passed, 1 skipped — see "Tests Executed" below
```

The skipped test is an opt-in **real-network** integration test
(`tests/integration/test_real_github_clone.py`) that clones an actual
public GitHub repository. It is skipped by default so the normal suite
never depends on network availability. Run it explicitly with:

```sh
REPOMIND_RUN_NETWORK_TESTS=1 python -m pytest -m network
```

All other tests mock network/subprocess boundaries (`respx` for the
GitHub API, a fake `git` binary at `tests/fixtures/fake_git.py` for clone
scenarios — success, oversized, slow/timeout, failure) and run against
the real Alembic-migrated schema (not `Base.metadata.create_all()`, which
can silently diverge from the actual migration DDL).

When you're done, `docker rm -f repomind-test-db` — it's scratch, not a
project dependency.

### Frontend

```sh
cd frontend
npm install
npm run typecheck
npm run lint
npm run build
```

## Configuration Reference

See `backend/.env.example` for every `REPOMIND_*` setting (resource
limits, timeouts, workspace paths, GitHub token, allowed hosts, CORS
origins, worker polling interval) and the root `.env.example` for the
Compose-level `POSTGRES_*`/`REPOMIND_*` values.

## Known Limitations

- **GitHub unauthenticated rate limit.** Without `REPOMIND_GITHUB_TOKEN`
  set, GitHub allows 60 unauthenticated REST API requests/hour **per
  source IP** — shared by every container on a given host's egress
  address. During end-to-end testing of this phase, the limit was
  exhausted and a live submission of `github.com/octocat/Hello-World`
  correctly failed with `error_code: "repository_unavailable"` and the
  job transitioned to `failed` — this is RepoMind behaving correctly
  (fail-closed, correct error surfaced to the job record), not a defect.
  Set `REPOMIND_GITHUB_TOKEN` to raise the limit to 5,000/hour for any
  real or sustained usage.
- **No semantic understanding, knowledge graph, Q&A, or export/import.**
  Out of scope for this phase by design — see `docs/DEVELOPMENT_PLAN.md`.
- **Single-tenant, local/Compose deployment only.** No auth, no
  multi-user isolation, no distributed job queue (one `worker` process,
  polling-based claiming).
- **Size/file-count defaults are conservative** (100 MB, 5,000 files,
  2 MB/file) and not yet tuned against real-world repository
  distributions — raise via `.env` if needed for testing.
- **Host port 8000 is intentionally unmapped by default** — remap with
  `REPOMIND_API_HOST_PORT` if port 8001 also conflicts in your
  environment.
- **UI was verified via build/typecheck/lint and live HTTP checks against
  the running container (index HTML, bundled JS/CSS assets, and the
  `/api/*` proxy all confirmed served correctly) but not interactively
  exercised in a graphical browser**, since this environment has no
  display.

## Tests Executed

- Backend: `pytest` — **67 passed, 1 skipped**, run twice consecutively
  against the same persistent test database to confirm rerun stability.
  Covers: URL validation (valid/invalid/unsupported host/malformed),
  GitHub metadata service (mocked HTTP — success, not found, forbidden,
  rate-limited, timeout, malformed response), clone subprocess monitoring
  (success, oversized-during-clone kill, timeout kill, non-zero exit),
  workspace lifecycle, job pipeline state transitions (claim, ingest,
  success, failure, abandoned-job reaping), all API routes and error
  schemas, and health checks.
- Backend: opt-in real-network integration test — passed when run earlier
  in this environment (`REPOMIND_RUN_NETWORK_TESTS=1`), before the
  container egress IP's GitHub rate limit was exhausted by later live
  Docker testing (see Known Limitations). Not re-run after exhaustion to
  avoid depending on the rate-limit window resetting.
- Frontend: `npm run typecheck`, `npm run lint`, `npm run build` — all
  pass.
- Docker Compose: `docker compose config` validated; full stack brought
  up with `docker compose up -d --build` — all four containers reached a
  stable/healthy state (`db`, `api` healthy via healthcheck; `worker` and
  `frontend` stable with no restarts).
- API connectivity: `GET /health` and `GET /health/ready` both return
  `200` against the live stack; `GET /api/v1/repositories` confirmed
  reachable both directly (port 8001) and through the frontend's nginx
  proxy (port 5173, `/api/*`).
- End-to-end ingestion, failure path: submitted
  `https://github.com/octocat/Hello-World` through the live stack; job
  correctly transitioned `queued → ingesting → failed` with
  `error_code: "repository_unavailable"`, matching a confirmed real
  GitHub rate-limit response from the container's egress IP (verified by
  comparing `curl`/`httpx` requests made from inside the running `api`
  container).
- End-to-end ingestion, success path: **not demonstrated live** in this
  session due to the rate-limit exhaustion above; covered instead by the
  mocked `test_job_pipeline.py::test_process_ingestion_job_success` test
  and by the real-network integration test's earlier passing run (see
  above).
- A real, production-only bug was found and fixed during this
  verification: the `analysis_jobs.status` column bound Python enum
  members by name (`"INGESTING"`) instead of by their lowercase `.value`
  (`"ingesting"`), which matches what the actual migration creates —
  masked by the test suite previously using `Base.metadata.create_all()`
  instead of the real Alembic migration. Fixed in
  `backend/app/models/analysis_job.py` (`values_callable=...`) and the
  test fixture was changed to run the real migration, closing the gap
  that hid it. A second, related test-infra bug (the schema-reset
  fixture leaving Alembic's version table stamped after a drop, causing
  a second test run to silently skip recreating tables) was found and
  fixed the same way — by resetting the whole `public` schema instead of
  relying on `Base.metadata.drop_all()`.

## Planning Documents

| Document | Contents |
|---|---|
| [`docs/PROJECT_VISION.md`](docs/PROJECT_VISION.md) | Problem statement, target users, value proposition, product principles |
| [`docs/REQUIREMENTS.md`](docs/REQUIREMENTS.md) | Functional/nonfunctional requirements, MVP and future scope |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | System architecture, analysis pipeline, semantic understanding engine, security boundaries |
| [`docs/DATA_MODEL.md`](docs/DATA_MODEL.md) | Graph schema, evidence classification, knowledge-pack format |
| [`docs/TECH_STACK.md`](docs/TECH_STACK.md) | Selected technologies, alternatives considered, and why |
| [`docs/DEVELOPMENT_PLAN.md`](docs/DEVELOPMENT_PLAN.md) | Phased implementation plan (9 phases, dependency-ordered) |
| [`docs/OPEN_QUESTIONS.md`](docs/OPEN_QUESTIONS.md) | Decisions pending approval, technical risks, assumptions |

## Roadmap

Phase 1 (this README) is done. Phases 2–9 (static analysis, semantic
understanding, knowledge graph, graph explorer, Q&A, export/import,
performance hardening, advanced features) are planned but not started,
and **Phase 2 requires explicit approval before work begins.** Full
detail in [`docs/DEVELOPMENT_PLAN.md`](docs/DEVELOPMENT_PLAN.md).
