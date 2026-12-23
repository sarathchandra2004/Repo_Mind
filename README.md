# RepoMind

> Understand any codebase, from its purpose to its deepest logic.

**Status: Phases 1, 2, 3A, and 3B implemented.** RepoMind can take a
public GitHub repository URL, validate it, clone it, run static analysis
to build a symbol-level graph with structural facts, and generate real
function-level semantic explanations — read from actual function source,
not just signature metadata — for individual functions/methods via a
configurable local/hosted LLM, with every claim run through a four-layer
verification pipeline (structural reference validation, deterministic
AST-fact checking, skeptical LLM claim review, and a merge step that can
only ever downgrade a claim, never upgrade one) before being persisted
and surfaced via API and an "Explain Function" UI — all tracked through a
Postgres-backed API and worker. Phase 3B is still scoped to **single
functions/methods**: it does not synthesize file-, subsystem-, or
repo-level understanding, build a knowledge graph, or answer free-form
questions about a repository. See the Scope section below,
`docs/DEVELOPMENT_PLAN.md`, and
[`docs/PHASE_3B_COMPLETION_REPORT.md`](docs/PHASE_3B_COMPLETION_REPORT.md)
for the honest verdict on what was and wasn't validated.

## What RepoMind Is (end goal)

RepoMind is an AI-assisted platform for turning an unfamiliar GitHub
repository into an interactive, hierarchical, evidence-based explanation
of itself: what it does, why it exists, what each subsystem is
responsible for, and how the actual code implements that responsibility —
down to individual functions, with every claim traceable to source. See
`docs/PROJECT_VISION.md` for the full problem statement and product
principles, and `docs/DEVELOPMENT_PLAN.md` for the phased plan toward it.

**File/repo-level synthesis, subsystem discovery, the knowledge graph,
and Q&A (beyond Phase 3B's single-function scope) have not been started
and require explicit approval before work begins.**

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
or knowledge export/import. Those remain out of scope through Phase 3B
and require separate approval.

## What Phase 3B Actually Does

Phase 3B turns Phase 3A's infrastructure into real **function-level**
semantic understanding, still deliberately capped at single functions/
methods — no file/subsystem/repo synthesis, no Q&A, no knowledge graph.

- **Real source, not just signatures.** `collect_function_context()`
  (`backend/app/services/semantic/function_context.py`) reads the actual
  function body, its containing file's module docstring, parent-class
  facts (for methods), and resolved/unresolved outgoing and incoming
  `CALLS` edges. Source is read from the still-on-disk job workspace when
  available, or re-fetched at the **exact** recorded commit SHA via a new
  `fetch_exact_commit()` helper (`app/services/git_clone.py`, mirroring
  `clone_repository`'s subprocess-safety properties) and verified to
  match that SHA before use — it never silently substitutes content from
  a different commit. If neither source is available, generation fails
  explicitly (`SourceSnapshotUnavailableError`) rather than guessing.
- **Four claim categories added** to the original eight: `condition`,
  `algorithm`, `error_handling`, `relationship` — covering branches/loops,
  algorithmic approach, exception behavior, and caller/callee
  relationships.
- **Four verification layers, each able only to downgrade a claim, never
  upgrade one:**
  1. Phase 3A's structural source-reference validation (unchanged).
  2. **Deterministic fact-checking**
     (`app/services/semantic/deterministic_checks.py`) — narrow,
     explainable per-category rules against real AST facts: an
     `error_handling` claim naming an exception absent from any in-range
     `raise` fact is contradicted; a `relationship` claim naming a callee
     outside the function's actual outgoing calls is flagged; a
     `condition` claim is contradicted if no in-range `if`/`while`/`try`/
     `match` fact exists; an `input` claim naming a nonexistent parameter
     is flagged. Claims with no applicable rule stay `unverified` — never
     marked passed by omission.
  3. **Skeptical LLM claim review**
     (`app/services/semantic/claim_verification.py`) — one additional
     structured-output call per explanation, with a prompt instructing
     the model to try to *refute* each claim against the same bounded
     function context, producing a per-claim `supported`/`unsupported`/
     `contradicted` verdict. Best-effort: a provider failure here leaves
     affected claims `unverified` and never blocks persisting the
     underlying explanation.
  4. **Orchestration merge** (extended `generation.py`) combines Layers
     2 and 3 per claim index: evidence classification can only be held or
     downgraded (`confirmed_by_code`/`documented` → `inferred` →
     `unknown`), never upgraded. When downgraded, the model's original
     classification is preserved separately in
     `llm_evidence_classification` so the discrepancy itself is
     auditable, alongside `verification_status` and human-readable
     `verification_notes`.
- **A background job queue** (`app/services/semantic/jobs.py`,
  `semantic_generation_jobs` table) — `POST /api/v1/nodes/{id}/explanations`
  enqueues (deduping in-flight requests and short-circuiting if a current
  valid explanation already exists for that exact commit, unless
  `force=true`), the same single Postgres-polling worker loop
  (`app/worker/runner.py`) now drains both the ingestion queue and this
  one in each `run_once()` call, and `GET .../explanations/jobs/{job_id}`
  polls status. `GET .../explanation` returns the current valid
  explanation with full per-claim verification fields; `GET
  .../explanations` returns the paginated history, including rejected/
  superseded rows, so nothing is silently hidden.
- **"Explain Function" UI** in the existing Source Structure Explorer: a
  button on function/method node detail panels that enqueues, polls, and
  renders claims grouped by category with evidence-classification and
  verification-status badges, visibly flagging `contradicted`/
  `unsupported` claims rather than hiding them.
- New Alembic migration `0004_phase3b_function_semantics.py` (migrations
  `0001`–`0003` untouched): four new `claim_category` enum values,
  `verification_status` and `semantic_generation_job_status` enums,
  verification columns on `semantic_explanation_claims`, and the new
  `semantic_generation_jobs` table.

**What Phase 3B does *not* claim:** Layers 2 and 3 are bounded heuristics
over AST facts and one skeptical LLM pass — not a proof of semantic
correctness. A claim that survives all four layers is better-evidenced
than an unverified one, not guaranteed correct. See
[`docs/PHASE_3B_COMPLETION_REPORT.md`](docs/PHASE_3B_COMPLETION_REPORT.md)
for exactly what was and wasn't validated, including a real limitation
in this environment around real-LLM-provider validation.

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
| `POST` | `/api/v1/nodes/{node_id}/explanations` | Enqueue (or dedupe/short-circuit) a function-level explanation generation job. |
| `GET` | `/api/v1/nodes/{node_id}/explanations/jobs/{job_id}` | Poll a generation job's status. |
| `GET` | `/api/v1/nodes/{node_id}/explanation` | Get the current valid explanation (with per-claim verification fields); 404 if none. |
| `GET` | `/api/v1/nodes/{node_id}/explanations` | Paginated explanation history, including superseded/rejected rows. |

All error responses use a consistent JSON schema: `{"error_code": "...",
"message": "..."}` (see `app/core/errors.py`), with codes including
`invalid_url`, `unsupported_host`, `repository_unavailable`,
`repository_too_large`, `job_not_found`, `repository_not_found`,
`node_not_found`, `unsupported_node_type`,
`semantic_generation_job_not_found`, `semantic_explanation_not_found`.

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

By default, `docker compose up` starts **four** containers (`db`, `api`,
`worker`, `frontend`) and does **not** start a local LLM — the default
`REPOMIND_LLM_PROVIDER=ollama` just won't have anything to talk to until
you either start the bundled optional service or point it elsewhere. See
"LLM provider configuration" below before generating any semantic
explanations.

## Running Tests

### Backend

Tests require a disposable Postgres instance (not the same one Compose
uses for the app) — the suite drops and recreates the `public` schema at
the start of every run, so do not point it at a database you care about.

**Never run `pytest` inside the `api`/`worker` containers.** They have
`REPOMIND_DATABASE_URL` pre-set by Compose to the real `db` service
(`db:5432/repomind`). Tests read a **separate** variable,
`REPOMIND_TEST_DATABASE_URL`, and `conftest.py` forces
`REPOMIND_DATABASE_URL` from it — it never defers to whatever the ambient
environment already has set, so the test process cannot inherit
production credentials no matter where pytest is invoked from. On top of
that, `conftest.py` also hard-refuses to run its schema-dropping fixture
at all unless the resolved database name ends in `_test`, its host isn't
the Compose `db` service, and its port isn't production's published 5432
— a second, independent guard. Both defenses exist because a weaker,
`setdefault`-only version of this is exactly what wiped the production
database on 2026-12-20/21 when pytest was run inside the `api` container.
The only correct way to run the suite is still from the host (or a
throwaway container) against `repomind-test-db` below, never inside
`api`/`worker`.

```sh
# Prefer dedicated test-only credentials (not the production repomind/repomind
# pair) so a misdirected connection string can't authenticate against prod.
docker run -d --name repomind-test-db -p 55432:5432 \
  -e POSTGRES_USER=repomind_test -e POSTGRES_PASSWORD=repomind_test -e POSTGRES_DB=repomind_test \
  postgres:16-alpine

cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
export REPOMIND_TEST_DATABASE_URL="postgresql+psycopg://repomind_test:repomind_test@localhost:55432/repomind_test"
python -m pytest            # 282 passed, 1 skipped — see "Tests Executed" below
```

`REPOMIND_TEST_DATABASE_URL` defaults to
`postgresql+psycopg://repomind:repomind@localhost:55432/repomind_test` if
unset (matching an already-running `repomind-test-db` created with the
older `repomind`/`repomind` credentials); set it explicitly once you
recreate that container with the dedicated `repomind_test` user above.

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

When you're done, `docker rm -fv repomind-test-db` (the `-v` matters: a
plain `docker rm -f` removes the container but leaves its anonymous data
volume behind on disk — several such orphaned volumes from past test runs
were found accumulating on this host during the 2026-12-22 database
investigation).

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

## LLM provider configuration

Phase 3B's semantic explanations are generated by whichever provider
`REPOMIND_LLM_PROVIDER` selects (`app/services/llm/factory.py`) — this is
the only thing that decides where a function's source gets sent. No
application code change is needed to switch between any of the four
modes below; only `.env` changes. All variable names are the existing
`REPOMIND_*` settings already read by `app/core/config.py` — there are no
provider-specific duplicates.

### Mode A — bundled Ollama (Docker Compose, default)

An optional `ollama` service is defined in `docker-compose.yml`, gated
behind a Compose profile so it never starts unless asked for and `api`/
`worker` never `depends_on` it:

```sh
docker compose --profile local-llm up -d ollama
docker compose exec ollama ollama pull llama3.1:8b   # one-time, ~4-5 GB
docker compose exec ollama ollama list                 # confirm it's present
```

`.env` defaults already point at it: `REPOMIND_LLM_PROVIDER=ollama`,
`REPOMIND_OLLAMA_BASE_URL=http://ollama:11434` (the Compose service name
— only resolvable from other containers on the same Compose network, not
from your host), `REPOMIND_LLM_MODEL=llama3.1:8b`. If `api`/`worker` were
already running before you started `ollama`, recreate them once so
their env is current: `docker compose up -d --force-recreate api worker`.

Model weights persist in `REPOMIND_OLLAMA_MODELS_DIR` (default: a
repo-relative `./ollama-models/`, gitignored). Override it in `.env` to
an absolute path on a disk with several GB free — model weights should
not land on a small root filesystem:

```
REPOMIND_OLLAMA_MODELS_DIR=/path/with/space/to/spare/ollama-models
```

This path is read only by the `ollama` Compose service itself (as a bind
mount source); the application never reads it and has no idea where the
weights physically live. Inference is CPU-only unless the host exposes a
GPU to Docker — see Known Limitations for measured CPU latency.

### Mode B — Ollama running on your host machine (not in Docker)

If you'd rather run `ollama serve` directly on the host instead of the
bundled container, don't start the Compose `ollama` service at all. From
inside the `api`/`worker` containers, `localhost` refers to the
container itself, not your host, so point at the Docker host-gateway
alias instead:

```
REPOMIND_OLLAMA_BASE_URL=http://host.docker.internal:11434
```

This alias only resolves if the `api`/`worker` services declare it. Add
an override file (e.g. `docker-compose.override.yml`, picked up
automatically by `docker compose` alongside `docker-compose.yml`) rather
than editing the committed base file:

```yaml
services:
  api:
    extra_hosts: ["host.docker.internal:host-gateway"]
  worker:
    extra_hosts: ["host.docker.internal:host-gateway"]
```

(On Docker Desktop for Mac/Windows this alias already resolves without
the `extra_hosts` entry; it's required on Linux hosts.) If you're running
the backend directly on the host too (no Docker at all), `backend/.env.example`'s
default `REPOMIND_OLLAMA_BASE_URL=http://localhost:11434` is already
correct as-is.

### Mode C — Ollama (or another Ollama-compatible server) on a remote trusted machine

```
REPOMIND_OLLAMA_BASE_URL=http://<reachable-host-or-ip>:11434
```

**Security — remote LLM endpoints.** `OllamaProvider` sends this
endpoint the function's real source text and structural facts with every
request. Only point this at a host you trust and control, reached over a
network you trust (e.g. a private VPN/LAN) — Ollama's `/api/chat`
endpoint has no built-in authentication, so anything that can reach the
port can both read what's sent and influence what comes back. Do not
point this at a public or shared-tenant host, and do not expose your own
bundled `ollama` service (Mode A) to the public internet — it is not
published on a host port by default specifically to prevent this. There
is no code-level allowlist on `REPOMIND_OLLAMA_BASE_URL` (unlike the
GitHub-host allowlist used for repository URLs); choosing a safe
destination here is an operator responsibility, not something RepoMind
enforces for you.

### Mode D — Claude via the Anthropic API

Does not require Ollama to be installed or running in any form:

```
REPOMIND_LLM_PROVIDER=claude
REPOMIND_ANTHROPIC_API_KEY=sk-ant-...   # your own key; never commit a real value
```

**This must be a key you provision yourself for RepoMind** (e.g. from
your own Anthropic Console account) — never the credential/session that
Claude Code itself uses to run. Using Mode D sends repository source
text to Anthropic's API under your own account and API terms, and will
incur normal API usage cost; it does not go through Claude Code at all.
Treat it the same as Mode C's warning: don't send source you're not
authorized to share with a third party.

### Troubleshooting provider connectivity

- **`LLMProviderError: Could not reach Ollama...` / connection
  refused** — the target in `REPOMIND_OLLAMA_BASE_URL` isn't running, or
  isn't reachable from inside the container. For Mode A, confirm
  `docker compose --profile local-llm ps ollama` shows it healthy. For
  Mode B, confirm the `extra_hosts` override is in effect
  (`docker compose config` should show it under the `api`/`worker`
  entries) and that `ollama serve` is actually listening on the host.
- **`LLMProviderError: ... not found` (HTTP 404)** — the model named in
  `REPOMIND_LLM_MODEL` hasn't been pulled on whichever Ollama instance
  you're pointed at. Run `ollama pull <model>` against that instance
  (inside the container for Mode A: `docker compose exec ollama ollama
  pull <model>`).
- **`LLMTimeoutError`** — generation exceeded
  `REPOMIND_LLM_REQUEST_TIMEOUT_SECONDS` (default 60s). CPU-only
  inference of an 8B model routinely takes 25-40+ seconds per call (see
  Known Limitations for measured numbers); raise the timeout before
  assuming something is broken.
- **Changing providers has no effect** — if `api`/`worker` were already
  running when you edited `.env`, Compose bakes env values in at
  container creation and won't pick up the change live. Run
  `docker compose up -d --force-recreate api worker`.
- **Mode D fails immediately with a configuration error** — confirm
  `REPOMIND_ANTHROPIC_API_KEY` is actually set (non-empty) in the `.env`
  the containers were started with, and that `REPOMIND_LLM_PROVIDER` is
  exactly `claude`, not `ollama`.

## Data Persistence, Backup, and Moving to Another Machine

RepoMind's state lives in four independent places, each with its own
recovery story:

1. **Source code** — recoverable from Git at any time; RepoMind never
   auto-pushes or auto-commits anything on its own.
2. **Postgres (`repositories`, `analysis_jobs`, graph nodes/edges,
   semantic explanations)** — the only state that needs an explicit
   backup procedure (below); everything else is either reconstructible
   or intentionally ephemeral.
3. **Ollama model weights** (Mode A's `REPOMIND_OLLAMA_MODELS_DIR`) —
   deliberately **not** backed up; they're a few GB of re-downloadable
   cache, not unique data. Record the model identifier you used
   (`REPOMIND_LLM_MODEL`, e.g. `llama3.1:8b`) and re-pull it on a new
   machine instead of trying to move the weights directory.
4. **Per-job clone workspaces** (`workspaces` Docker volume /
   `REPOMIND_WORKSPACE_ROOT`) — explicitly **not** permanent storage;
   they're cleaned up on failure and are retention-bounded
   (`REPOMIND_WORKSPACE_RETENTION_HOURS`) even on success. The commit
   actually analyzed is preserved durably in Postgres
   (`repositories.resolved_commit_sha` / each job's recorded commit),
   and Phase 3B's `fetch_exact_commit()` helper re-fetches that exact SHA
   on demand if a workspace has already been cleaned up — it verifies
   the re-fetched HEAD matches before using it, and fails explicitly
   rather than silently substituting different content if the remote no
   longer exposes that commit.

### Postgres backup (`pg_dump`)

Run against the live `db` Compose service; safe to run anytime, does not
interrupt `api`/`worker`:

```sh
docker compose exec -T db pg_dump -U repomind -d repomind -Fc > repomind_backup_$(date +%Y%m%d).dump
```

(`-Fc` is Postgres's custom compressed format, required for the
selective/parallel `pg_restore` options below; keep the resulting
`.dump` file out of version control.)

### Postgres restore (`pg_restore`) — destructive, confirm the target first

`pg_restore` can overwrite existing data. Before running it against
anything other than a throwaway database, **stop and confirm**:
double-check `-d` names the database you actually intend to overwrite,
confirm you have a recent backup of whatever is there now if it matters,
and confirm no one is relying on the current contents.

Restoring into a **fresh, empty** database (recommended — e.g. setting
up a new machine) does not require overwriting anything:

```sh
docker compose exec -T db createdb -U repomind repomind_restored
cat repomind_backup_YYYYMMDD.dump | docker compose exec -T db pg_restore -U repomind -d repomind_restored
# once verified, point REPOMIND_DATABASE_URL at repomind_restored and recreate api/worker
```

Restoring **over** the database Compose already uses is destructive and
should only be done deliberately:

```sh
docker compose stop api worker   # avoid writes racing the restore
docker compose exec -T db dropdb -U repomind repomind      # <-- irreversible; confirm first
docker compose exec -T db createdb -U repomind repomind
cat repomind_backup_YYYYMMDD.dump | docker compose exec -T db pg_restore -U repomind -d repomind
docker compose up -d api worker
```

RepoMind does not ship an automated restore script that performs the
`dropdb` step for you — this is intentional, so a destructive restore
always requires a human to type out and confirm the exact commands above
rather than running a script with a flag.

### Moving RepoMind to another machine

1. Clone the repo fresh on the new machine; do not copy over the old
   machine's `.env` — build a new one from `.env.example` /
   `backend/.env.example` so you don't carry over host-specific values
   (ports already in use, absolute paths that don't exist on the new
   machine, etc.).
2. Restore Postgres from a `pg_dump` backup (above), or start fresh if
   you don't need the old data — either way, nothing about RepoMind's
   code or Compose config assumes a particular machine, hostname,
   username, or directory layout.
3. If using Mode A, re-pull the model (`docker compose exec ollama ollama
   pull llama3.1:8b` after `docker compose --profile local-llm up -d
   ollama`) — do not try to copy `ollama-models/` between machines; a
   clean pull is simpler and guaranteed consistent.
4. If using Mode B/C, update `REPOMIND_OLLAMA_BASE_URL` for whatever is
   reachable from the new machine; if using Mode D, set
   `REPOMIND_ANTHROPIC_API_KEY` in the new `.env` (never copy a committed
   or logged copy of a real key between machines — issue/paste it fresh).
5. `docker compose up -d --build` and recheck `/health/ready`.

The original development VM used to validate Phase 3B is not, and must
never become, a dependency of any of the above.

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
  Q&A, or export/import.** Phase 3B is still capped at single functions/
  methods; the rest is out of scope until a future phase — see
  `docs/DEVELOPMENT_PLAN.md`.
- **No functions have been explained automatically by default.**
  Explanation generation is enqueued per-node via
  `POST /api/v1/nodes/{id}/explanations` (or the UI's "Explain Function"
  button) — nothing calls it automatically for every function today.
- **Layers 2/3 verification are bounded heuristics, not proof.**
  Deterministic AST-fact checks and one skeptical LLM pass can catch
  claims that are provably contradicted by structural facts, but a claim
  surviving all four layers is better-evidenced, not semantically
  guaranteed correct. See
  [`docs/PHASE_3B_COMPLETION_REPORT.md`](docs/PHASE_3B_COMPLETION_REPORT.md).
- **Exact-commit refetch depends on the remote still exposing that SHA.**
  If a job's workspace has been cleaned up and the upstream remote has
  since rewritten history such that the exact commit is no longer
  fetchable, generation fails explicitly
  (`SourceSnapshotUnavailableError`) rather than substituting different
  content.
- **A bundled, opt-in local LLM is now available** (`docker compose
  --profile local-llm up -d ollama` — see "LLM provider configuration"
  above); no provider requires any source-code change to configure, and
  the `claude` provider needs no Ollama at all. Using `claude` requires
  your own `REPOMIND_ANTHROPIC_API_KEY` and will incur real API cost.
- **Real-LLM-provider semantic-quality validation was performed against
  a live, locally-hosted `llama3.1:8b` model** (no mocks) for all three
  Phase 3B target functions in `pypa/sampleproject`
  (`add_one`, `build_and_check_dists`, `tests`). The explanations
  themselves were largely accurate against the actual source, but **all
  three were rejected at Layer 1 (structural citation validation)**
  before Layers 2-4 (deterministic checks, skeptical LLM verification,
  conservative merge) ever ran. Root cause: `validation.py`'s
  `SnapshotIndex` only matches a claim's cited `symbol` against parsed
  AST `Node.metadata_.qualified_name` values (functions/classes/
  methods) — it has no concept of sub-expressions, parameters, or
  method-call targets as citable symbols. A real model's citations are
  frequently fine-grained (e.g. `"number + 1"`, `"session.install"`,
  `"os.listdir"`) rather than a registered qualified name, so they're
  rejected before any deeper check runs. One genuine inaccuracy (a
  fabricated `if`-style condition around `os.listdir("dist/")` that does
  not exist in the `tests` function's source) consequently was never
  caught or downgraded by Layer 2/3, since the pipeline never reached
  them. **This is a real, currently-unaddressed limitation of the
  verification pipeline, not a fixed issue** — per scope, the existing
  semantic infrastructure was not redesigned to fix it. Full
  measurements and findings: see
  [`docs/PHASE_3B_COMPLETION_REPORT.md`](docs/PHASE_3B_COMPLETION_REPORT.md).
  A successful Layer-1 validation and a clean API round-trip are **not**
  evidence that a claim is semantically correct.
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

- Backend, full suite including Phase 3B and the local-LLM/portability
  work: `pytest` — **282 passed, 1 skipped**, zero regressions,
  re-confirmed against the real Alembic-migrated schema (migration
  `0004` applied cleanly on top of `0003` against both the disposable
  test Postgres and the live dev Postgres — `alembic current` reports
  `0004 (head)`). Phase 3B coverage includes: `function_context`,
  `deterministic_checks`, `claim_verification`, the orchestration-merge
  Layer-4 behavior in `generation.py`, `jobs.py` (enqueue dedupe/
  short-circuit, claim, reap, `process_semantic_job` success/failure),
  the dual-queue behavior in `worker/runner.py::run_once()`, and the
  full `api/routes/semantic.py` HTTP surface (`test_api_semantic.py`).
  Every Layer-3 test queues two `MockLLMProvider` responses (generation
  call + verification call as separate `generate_structured()`
  invocations). Local-LLM/portability coverage added after Phase 3B
  (`test_ollama_provider.py`, `test_docker_compose_portability.py`):
  configurable endpoints, unreachable/missing Ollama service, missing
  model, malformed response envelope, the `ollama` Compose service's
  profile gating / no forced `depends_on` / env-driven non-hardcoded
  storage path / no published host port / healthcheck presence / the
  `db` service and `db-data` volume left untouched — all mocked or
  static-YAML, no real network or Docker daemon required, so the normal
  suite never depends on a real model being installed. One real-provider
  integration test exists under `tests/integration/`, gated the same way
  as `test_real_github_clone.py` (`REPOMIND_RUN_NETWORK_TESTS=1`) and
  kept optional per the requirement that the normal suite not require a
  real model.
- Frontend: `npm run test` — **22 passed** (2 files), `npm run typecheck`
  clean, `npm run lint` clean, `npm run build` clean. Phase 3B coverage
  in `SourceStructureExplorer.test.tsx` for the "Explain Function" button
  (shown only for function/method nodes), immediate-success rendering,
  polling a running job to a terminal status, job-level failure display,
  and request-failure fallback display.
- Docker Compose portability: `docker compose config --quiet` and
  `docker compose --profile local-llm config --quiet` both validate with
  exit 0. Live stack confirmed with all five containers running —
  `db`, `api`, `worker`, `frontend` (the default four) plus the optional
  `ollama` service started explicitly via
  `docker compose --profile local-llm up -d ollama` — `db` and `api`
  reporting Docker healthcheck status `healthy`, `ollama` also `healthy`
  via its `ollama list` healthcheck. `GET /health/ready` returned
  `{"status":"ok","database":"ok"}` and `GET /api/v1/repositories`
  returned previously-ingested repository data unchanged, confirming the
  `db-data` volume was not deleted or recreated by any of this phase's
  container recreations (`--force-recreate api worker` to pick up env
  changes).
- Real local-LLM provider connectivity: confirmed DNS/HTTP reachability
  from both `api` and `worker` containers to `ollama:11434`; confirmed
  that changing `REPOMIND_OLLAMA_BASE_URL` to a nonexistent host/port and
  to a real host with an unpulled model name produces the expected
  `LLMProviderError` ("Could not reach Ollama" / "not found") with zero
  code changes; confirmed the `claude` provider path builds and selects
  correctly via `build_provider()` with no Ollama service running at
  all.
- Real Phase 3B semantic generation (no mocks) against the local
  `llama3.1:8b` model: see the dedicated "Known Limitations" entry above
  and
  [`docs/PHASE_3B_COMPLETION_REPORT.md`](docs/PHASE_3B_COMPLETION_REPORT.md)
  for the full, honest results, including the Layer-1 citation-rejection
  finding and measured per-call latency (~25-41s CPU-bound per
  successful call, one timeout at the 60s limit, model resident at
  ~5.97 GiB RAM with all available CPU in use during generation).
- Phase 3B real-repository validation: executed against the real,
  already-ingested `pypa/sampleproject` repository (not a synthetic
  fixture) for `add_one`, `build_and_check_dists`, and `tests` — see
  [`docs/PHASE_3B_COMPLETION_REPORT.md`](docs/PHASE_3B_COMPLETION_REPORT.md)
  for the full, honest results, including the real-LLM-provider
  limitation.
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

Phase 1 (ingestion), Phase 2 (static analysis), Phase 3A (semantic
infrastructure), and Phase 3B (real function-level semantic
understanding with 4-layer claim verification, job-backed API, and UI)
are done. File/repo-level synthesis, subsystem discovery, the knowledge
graph, graph explorer, Q&A, export/import, performance hardening, and
advanced features are planned but not started, and **none of that work
begins without explicit approval.** Full detail in
[`docs/DEVELOPMENT_PLAN.md`](docs/DEVELOPMENT_PLAN.md); Phase 3B's honest
PASS/CONDITIONAL PASS verdict is in
[`docs/PHASE_3B_COMPLETION_REPORT.md`](docs/PHASE_3B_COMPLETION_REPORT.md).
