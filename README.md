# RepoMind

> Understand any codebase, from its purpose to its deepest logic.

**Status: Phases 1, 2, and 3A implemented.** RepoMind can take a public
GitHub repository URL, validate it, clone it, run static analysis to build
a symbol-level graph with structural facts, and generate structurally-
validated semantic explanations for individual symbols via a configurable
local/hosted LLM — all tracked through a Postgres-backed API and worker,
with a React UI to submit URLs and watch job status. Phase 3A is
**infrastructure only**: it does not yet synthesize file- or repo-level
understanding, discover subsystems, build a knowledge graph UI, or answer
questions about a repository. See the Scope section below and
`docs/DEVELOPMENT_PLAN.md`.

## What RepoMind Is (end goal)

RepoMind is an AI-assisted platform for turning an unfamiliar GitHub
repository into an interactive, hierarchical, evidence-based explanation
of itself: what it does, why it exists, what each subsystem is
responsible for, and how the actual code implements that responsibility —
down to individual functions, with every claim traceable to source. See
`docs/PROJECT_VISION.md` for the full problem statement and product
principles, and `docs/DEVELOPMENT_PLAN.md` for the phased plan toward it.

**Phase 3B (file/repo-level synthesis, knowledge graph, Q&A) has not been
started and requires explicit approval before work begins.**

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

## What Phase 2 Actually Does

Once a repository reaches `ready`, a static-analysis stage parses every
Python file with the standard library `ast` module and persists a
symbol-granularity graph: `nodes` (files/classes/functions/methods/
tests), `edges` (`calls`, `depends_on`, `tested_by`), and statement-level
`structural_facts` (`if`/`for`/`while`/`try`/`raise`/... occurrences),
each tied to the analysis job and repository that produced it. It does
**not** explain what any symbol means — only what exists and how it's
structurally connected. That's what Phase 3A begins to address.

## What Phase 3A Actually Does

Phase 3A adds the **infrastructure** for LLM-generated semantic
explanations of individual symbols — deliberately not yet the full
semantic-understanding engine (see Strict Scope below).

- A provider-agnostic `LLMProvider` abstraction
  (`backend/app/services/llm/`) with two implementations: `ollama` (local,
  zero-cost default) and `claude` (first hosted provider), selected via
  `REPOMIND_LLM_PROVIDER` — no SDK, no LangChain, no hardcoded
  credentials (`REPOMIND_ANTHROPIC_API_KEY` is read from the environment
  only).
- A structured-output schema (`app/schemas/semantic.py`) where every
  explanation is a list of **claims** (purpose, responsibility, behavior,
  input, output, side_effect, edge_case, implementation_logic), each
  carrying its **own** evidence classification — never one blanket
  classification for an entire explanation.
- Exactly four evidence classifications, reused from Phase 2:
  `documented` (stated in a docstring/comment), `confirmed_by_code`
  (directly supported by signature/structure), `inferred` (a reasonable
  reading with no direct statement), `unknown` (insufficient evidence —
  emitted explicitly rather than omitted).
- Source-reference validation (`app/services/semantic/validation.py`)
  that structurally checks every cited file/line-range/symbol against the
  actual analyzed snapshot for that job and repository, and a separate
  pre-flight check that a regeneration's commit matches the job's
  recorded commit. Passing this means a citation is **structurally
  valid** — it does not mean the cited content actually supports the
  claim text; that content-level check is not implemented yet.
- Safe LLM request handling (`app/services/llm/safety.py`): repository
  content is always treated as untrusted data, delimited and never
  followed as instructions; secrets are redacted before leaving the
  process or being logged; prompt-injection phrases are logged (not
  silently trusted) for observability; prompt size and model output size
  are both bounded; malformed/non-schema-conforming model output is
  retried with a corrective message and ultimately rejected, never
  silently accepted.
- Best-effort token/cost tracking that is `None` whenever usage or
  pricing data is unavailable — never fabricated.
- New Alembic migration `0003_semantic_explanations.py` (migrations
  `0001`/`0002` untouched) adding `semantic_explanations` and
  `semantic_explanation_claims`, with a partial unique index enforcing at
  most one *current* explanation per symbol while preserving regeneration
  history.

Strict scope — **not** implemented in Phase 3A: generating explanations
for every symbol automatically, file-level synthesis, subsystem
discovery, repo-level purpose synthesis, the knowledge graph, repo Q&A,
or knowledge export/import. Those are Phase 3B+ and require separate
approval.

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
- **No file/repo-level synthesis, subsystem discovery, knowledge graph,
  Q&A, or export/import.** Phase 3A is semantic *infrastructure* only
  (per-symbol explanation generation, validation, and persistence); the
  rest is out of scope until Phase 3B — see `docs/DEVELOPMENT_PLAN.md`.
- **No symbols have been explained yet by default.** `generate_explanation()`
  (`backend/app/services/semantic/generation.py`) is a service function
  callable per-node; it is not yet wired into the ingestion pipeline or
  exposed via an API route, so nothing calls it automatically today.
- **Structural reference validation only.** Phase 3A validates the
  structural integrity of source references, including repository
  identity, commit SHA, file paths, line ranges, and symbol existence.
  It does not yet prove that the referenced code semantically supports
  an AI-generated claim — `confirmed_by_code` is not a guarantee of
  semantic correctness at this stage. Semantic claim verification is a
  Phase 3B requirement.
- **Local LLM required for zero-cost use.** The default provider
  (`REPOMIND_LLM_PROVIDER=ollama`) expects an Ollama server reachable at
  `REPOMIND_OLLAMA_BASE_URL`; none is included in `docker-compose.yml`
  today. Using the `claude` provider requires setting
  `REPOMIND_ANTHROPIC_API_KEY` and will incur real API cost.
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

- Backend, Phase 3A: `pytest` — **189 passed, 1 skipped** (full suite,
  including Phase 1/2), zero regressions. The 56 new deterministic tests
  use a `MockLLMProvider` fixture (`tests/fixtures/mock_llm.py`, scripted
  responses/exceptions, no network or paid API) and cover: provider
  selection/configuration (`test_llm_factory.py`), the shared
  transport+content-validation retry loop including retry-limit
  exhaustion and provider-error vs. schema-error distinction
  (`test_llm_structured.py`), the standalone retry helper
  (`test_llm_retry.py`), secret redaction and prompt-injection-marker
  detection (`test_llm_safety.py`), prompt construction and bounding
  (`test_semantic_prompt.py`), structural source-reference and missing-
  evidence validation against a real analyzed snapshot
  (`test_semantic_validation.py`), and full generation/persistence
  orchestration — valid generation, provider failure, timeout, invalid
  JSON, missing evidence, invalid/mismatched source references and commit
  shas, per-claim mixed evidence classifications, regeneration/
  versioning (including a failed regeneration leaving the prior valid
  explanation untouched), and token-usage/cost recording including the
  `None`-when-unknown case (`test_semantic_generation.py`). The new
  Alembic migration (`0003_semantic_explanations.py`) was verified by
  actually running `upgrade head` → `downgrade 0002` → `upgrade head`
  against a live disposable Postgres container, not just reviewed.
- Backend, Phase 1/2: `pytest` — **67 passed, 1 skipped**, run twice consecutively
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

Phase 1 (ingestion), Phase 2 (static analysis), and Phase 3A (semantic
infrastructure — provider abstraction, schemas, evidence/source-reference
validation, persistence; not full semantic understanding) are done.
File/repo-level synthesis, subsystem discovery, the knowledge graph,
graph explorer, Q&A, export/import, performance hardening, and advanced
features (Phase 3B onward) are planned but not started, and **Phase 3B
requires explicit approval before work begins.** Full detail in
[`docs/DEVELOPMENT_PLAN.md`](docs/DEVELOPMENT_PLAN.md).
