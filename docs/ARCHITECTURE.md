# RepoMind — Architecture

Status: **Planning stage**, except the Phase 1 ingestion boundary (API,
worker, clone/validation services, `repositories`/`analysis_jobs` tables),
which is implemented as described — see [`README.md`](../README.md).
Everything else below (semantic understanding, knowledge graph, Q&A,
export/import) remains planning. See `TECH_STACK.md` for technology
choices and their justification, and `DATA_MODEL.md` for schema detail.

## 1. High-Level Architecture

```
                         ┌─────────────────────────┐
                         │        Frontend          │
                         │  React + TS + ReactFlow  │
                         │  View A (concept) /      │
                         │  View B (implementation) │
                         └────────────┬─────────────┘
                                      │ REST/JSON (OpenAPI)
                         ┌────────────▼─────────────┐
                         │         API Layer          │
                         │   FastAPI + Pydantic        │
                         │  - repos, analysis jobs     │
                         │  - graph query endpoints    │
                         │  - Q&A endpoint              │
                         │  - export/import endpoints   │
                         └──┬────────────────────┬────┘
                            │                    │
              enqueue job   │                    │ read/write
                            ▼                    ▼
                 ┌─────────────────────┐   ┌───────────────────┐
                 │   Analysis Worker     │   │   PostgreSQL        │
                 │ (async, Postgres-     │──▶│   + pgvector         │
                 │  backed job table)    │   │  (graph, metadata,  │
                 │                       │   │   embeddings, jobs) │
                 │  Stages:              │   └───────────────────┘
                 │  1. Ingest            │
                 │  2. Static Analysis   │        ┌───────────────┐
                 │  3. Doc Analysis      │───────▶│  LLM Gateway   │
                 │  4. Semantic Synth    │        │ (Claude/OpenAI/│
                 │  5. Graph Construct   │◀───────│   Ollama)      │
                 │  6. Validation        │        └───────────────┘
                 └──────────┬────────────┘
                            │ ephemeral, sandboxed
                            ▼
                 ┌───────────────────────┐
                 │  Isolated clone        │
                 │  workspace (per job)   │
                 │  - shallow git clone   │
                 │  - size/time capped    │
                 └───────────────────────┘
```

The system has five cooperating parts: the **API layer**, the **analysis
worker**, the **semantic understanding engine** (a set of stages inside the
worker, important enough to own its own section below), the **storage
layer** (PostgreSQL/pgvector), and the **frontend**. An **LLM gateway** is a
cross-cutting dependency used by both the worker (synthesis) and the API
(Q&A).

## 2. Backend Components

- **API service (FastAPI).** Stateless. Responsibilities: validate and
  accept repository-import requests; enqueue analysis jobs; expose job
  status/progress for the UI's staged progress display; serve graph query
  endpoints (node detail, children, related-by-direction, search); serve
  the Q&A endpoint; serve export (stream a knowledge pack) and import
  (validate and ingest a knowledge pack) endpoints.
- **Analysis worker.** One or more async worker processes that poll the
  `analysis_jobs` table, claim a job, and run the pipeline stages in
  §4/§5 below, writing progress after each stage so the API can report it
  without polling the worker directly. Workers are stateless between jobs;
  all durable state is in Postgres.
- **LLM Gateway.** A single internal interface
  (`complete`, `complete_structured`, `embed`) implemented per provider
  (Claude, OpenAI, Ollama). Owns: provider selection (config-driven),
  retry/backoff, token accounting (for cost visibility), and the
  prompt-injection isolation boundary (system instructions are always
  constructed by RepoMind code; repository-derived text is only ever
  injected as clearly delimited *data* inside the user/content portion of a
  request, never concatenated into system instructions).
- **Static analysis layer.** A `LanguageAnalyzer` interface with a Python
  implementation (`ast`-based) for MVP. Produces a per-file, per-symbol
  table plus structural edges (imports, best-effort calls, inheritance,
  test discovery) entirely offline, no LLM involved.
- **Clone/workspace manager.** Creates an isolated directory per job,
  performs the shallow clone via `git` CLI with strict argument-array
  invocation, enforces size/time/file-count caps during clone, and tears
  the workspace down (or retains it briefly for debugging, per retention
  policy) after the job completes.

## 3. Frontend Components

- **Import screen**: URL input, validation feedback, staged progress
  display driven by polling (or SSE/WebSocket, see Open Questions) the job
  status endpoint.
- **Overview screen**: renders the repository-level summary node — purpose,
  capabilities, subsystems, languages, entry points, suggested starting
  points. This is the landing screen after analysis, never the raw graph.
- **View A — Conceptual Explorer**: React Flow tree/graph of conceptual
  nodes (repository → subsystem → module → responsibility/algorithm),
  collapsible, with node cards summarizing type/purpose/evidence badge.
- **View B — Implementation Explorer**: file-tree-oriented navigator plus a
  structural graph (files, classes, functions, with `CALLS`/`DEPENDS_ON`
  edges) and a source viewer that highlights the specific referenced line
  range.
- **Bidirectional bridge**: a persistent "linked selection" — selecting a
  node in either view updates a shared selection state; each view renders
  a "jump to the other view" affordance resolved via the API's
  related-nodes-by-direction endpoint (§7).
- **Node detail panel**: common component used by both views — what/why/
  responsibilities/internal workings/children/related/evidence/source
  refs/verification status, rendered from the same node schema regardless
  of node type.
- **Q&A panel**: chat-style, always shows current scope (whole repo / this
  subsystem / this function), renders citations as clickable links back
  into the graph/source viewer.
- **Export/Import screens**: trigger export download; upload+validate a
  knowledge pack, with explicit UI for "this pack is stale relative to the
  live repo" / "source unavailable, browsing pack-only" states.

## 4. Analysis Pipeline (Orchestration)

Each stage persists its output and status before the next begins, so a
failure is attributable to a specific stage and partial results remain
queryable:

1. **Ingest** — validate URL, shallow clone, enforce caps, record commit
   SHA and repo metadata.
2. **Static Analysis** — run the `LanguageAnalyzer` over all source files;
   persist the symbol table and structural edges; compute per-file content
   hashes (git blob SHAs) for later incremental re-analysis.
3. **Documentation Analysis** — parse README/docs/manifests; extract
   top-down claims (claimed purpose, claimed subsystems/components) as
   *hypotheses*, tagged `documented` pending reconciliation.
4. **Semantic Synthesis** (the core engine — detailed in §5) — bottom-up
   per-file/per-cluster summarization, subsystem discovery, reconciliation
   with top-down hypotheses, function/algorithm explanations.
5. **Graph Construction** — materialize conceptual and implementation
   nodes, typed edges, source references, and evidence classifications into
   the schema described in `DATA_MODEL.md`.
6. **Validation** — structural self-checks (every source reference resolves
   to a real line range at the recorded commit; every edge references
   existing nodes; every node has at least one evidence-classified
   explanation or is explicitly marked `unknown`) before the job is marked
   ready for the UI.

## 5. Semantic Understanding Engine

This is the part of the system that justifies RepoMind's existence, so its
design gets the most scrutiny. The core problem: **produce accurate,
hierarchical, evidence-backed explanations of a repository without ever
sending the whole repository to an LLM**, and without assuming the LLM can
correctly guess intent from code alone.

### 5.1 Two directions, reconciled rather than trusted independently

**Bottom-up** (code → meaning):

```
Per-file symbol extraction (static, no LLM)
      -> Per-file semantic summary (small, cheap LLM call;
         input = that file's symbols + docstrings + full source,
         nothing else)
      -> Structural clustering: build the import/dependency graph across
         files, run community detection (e.g. label propagation /
         Louvain, computed in-process, not by the LLM) to produce
         candidate module/subsystem groupings
      -> Semantic clustering: embed each file summary, cluster by
         similarity, cross-check against structural clusters
      -> Subsystem-level synthesis (LLM call; input = the cluster's file
         summaries + representative symbol signatures, not raw source of
         every file) -> candidate subsystem purpose + responsibilities
```

**Top-down** (claimed intent → expectation):

```
README / docs / manifest parsing (static)
      -> LLM extraction of claimed purpose and claimed component list
         (tagged as a hypothesis, not fact)
      -> Expected responsibilities per claimed component
```

**Reconciliation** (the step that prevents "invented" subsystems — directly
answering the brief's warning not to assume subsystems because they're
*typical* of a domain):

- A bottom-up cluster that matches a top-down claim (by name/content
  similarity) is labeled with evidence `documented` for its *existence* and
  `confirmed_by_code` for the specific responsibilities the code cluster
  actually substantiates.
- A bottom-up cluster with **no** matching documentation is labeled
  `inferred` — it exists because the code structure/semantics support it,
  not because anyone wrote it down.
- A top-down claim with **no** matching bottom-up cluster is surfaced, not
  silently dropped — flagged as `documented` but **unconfirmed by code**,
  which is itself useful information (e.g. aspirational docs, dead
  documentation).
- Contradictions (docs claim X does Y, code cluster for X shows
  responsibilities inconsistent with Y) are surfaced explicitly rather than
  resolved by picking one side silently.

This reconciliation is what makes the evidence classification in
`DATA_MODEL.md` meaningful rather than cosmetic.

### 5.2 Function-level explanation

Input context per function is deliberately bounded: the function's own
source, its docstring, the file-level summary it belongs to, and the
*signatures* (not bodies) of its direct callers and callees from the
structural edge table. The LLM is instructed (and the output schema
enforces) to separate:
- behavior **confirmed by code** (what the function body actually does),
- purpose **explicitly documented** (docstring/comment says so),
- purpose **inferred** (semantic judgment from naming/usage/context),
- what **cannot be determined** from available evidence.

The prompt explicitly forbids line-by-line paraphrase and explicitly
forbids inventing original-author intent beyond what's documented or
structurally inferable — this is enforced by instruction plus spot-checked
in the evaluation benchmark (`DEVELOPMENT_PLAN.md` Phase 8), not assumed to
be self-enforcing.

### 5.3 Managing LLM context limits and cost

- **Never whole-repo prompts.** Every LLM call's input is explicitly
  assembled from the graph/symbol table for exactly the node(s) in
  question — file summaries and cluster membership, not raw concatenated
  source.
- **Tiered model usage.** Many small, cheap calls (per-file summarization —
  high fan-out, low complexity per call) use a smaller/cheaper model tier;
  few, higher-value calls (subsystem synthesis, Q&A) use a stronger tier.
  The LLM gateway's config maps "call kind" to "model tier" so this is a
  policy, not scattered hardcoding.
- **Content-hash caching.** Per-file summaries are cached keyed by (file
  content hash, analyzer version, prompt version). Re-analysis after a
  commit only re-summarizes changed files, then re-runs clustering and
  re-synthesizes only the subsystems whose membership changed.
- **Structured output validation.** Every synthesis call targets a Pydantic
  schema; malformed output triggers a bounded retry rather than silent
  acceptance of unparseable text.

### 5.4 Known hard problems and how the design addresses them

- *Identifying logical subsystems without inventing them*: structural +
  semantic clustering cross-checked against documentation (§5.1); clusters
  below a confidence threshold are exposed as `inferred, low-confidence`
  rather than hidden or asserted.
- *Modules vs. directories*: directory layout is one structural *signal*
  into clustering, not the clustering itself — a module/subsystem is a
  graph construct that may span directories or split a directory, as
  required by the product principle "purpose > file structure."
- *Functions whose purpose can't be determined*: explicitly representable —
  a node can have evidence classification `unknown` for purpose while still
  having `confirmed_by_code` behavior facts.
- *Related functions across files*: the structural call-graph plus
  embedding similarity over function-level docstrings/summaries surfaces
  candidates for `RELATED_TO` edges; these are always `inferred`, never
  presented as confirmed structure.
- *Dynamic languages / dynamic dispatch*: static call-edge detection is
  best-effort and under-approximates by design (missing an edge is safer
  than asserting a wrong one); the UI and data model must represent call
  edges as possibly incomplete, not exhaustive.
- *Missing documentation*: top-down stage degrades gracefully — no
  documentation means fewer `documented` labels and more reliance on
  bottom-up `inferred` claims; the system does not fabricate documentation
  that doesn't exist.
- *Updating knowledge after code changes*: content-hash-scoped
  re-analysis (§5.3) plus `analysis_run` versioning (`DATA_MODEL.md`) so a
  new run doesn't require discarding or confusingly merging with the old
  one.

## 6. Knowledge Graph Architecture

The graph has a **primary hierarchy** (for simple tree rendering: every
node has at most one `parent_id`, used as the default View A/View B tree)
layered under a **general edge set** (many-to-many, typed, evidence-
classified) that captures the real relationships — including a file
contributing to multiple responsibilities, which the primary hierarchy
alone cannot express. See `DATA_MODEL.md` for the concrete schema. This is
implemented entirely in PostgreSQL (tables + recursive CTEs for subtree
queries); see `TECH_STACK.md` for why Neo4j is not adopted now and the
concrete criteria for revisiting that.

## 7. Bidirectional View Linking

Both views query the same node/edge tables; the only difference is which
node *types* and edge *types* each view renders by default. The bridge is a
single API shape:

```
GET /nodes/{id}/related?direction=conceptual|implementation
```

- `direction=implementation` from a conceptual node: follow outgoing
  `IMPLEMENTS`/`CONTAINS` edges to implementation-typed nodes.
- `direction=conceptual` from an implementation node: follow incoming
  `IMPLEMENTS`/`CONTRIBUTES_TO`/`CONTAINS` edges to conceptual-typed nodes,
  falling back to the primary-hierarchy `parent_id` chain if no direct edge
  exists.

The frontend keeps a single "selected node id" in shared state; both views
subscribe to it, and the "jump to other view" action is just a call to this
endpoint followed by a selection update — no separate synchronization
protocol needed.

## 8. Storage Architecture

Single PostgreSQL database (see `DATA_MODEL.md` for full schema):
relational tables for repositories, analysis runs/jobs, graph nodes, graph
edges, source references, semantic summaries; `pgvector` columns/tables for
embeddings used in clustering and Q&A retrieval. One database serves both
the graph and conventional relational needs (job tracking, etc.) —
deliberately avoiding a second storage system for the MVP (see
`TECH_STACK.md`).

## 9. AI Integration

- **Synthesis-time** (worker side): LLM gateway calls described in §5,
  always structured-output, always bounded-context, always tagged with
  call kind for model-tier routing and cost accounting.
- **Query-time** (API side, Q&A): retrieval-augmented — see
  `DATA_MODEL.md`/`REQUIREMENTS.md` FR8 for behavior; mechanically, this is
  (a) resolve scope (selected node or whole repo), (b) vector + graph
  retrieval bounded to that scope, (c) assemble a bounded context including
  source references, (d) one structured LLM call producing
  `{answer, sources[], related[], uncertainty}`, (e) render with citations.
- **Isolation**: at both synthesis- and query-time, repository-derived text
  is inserted only into clearly delimited content fields of the prompt,
  never into the system/instruction portion, and the gateway strips/flags
  content that resembles an attempt to issue instructions (e.g. a code
  comment containing "ignore previous instructions") before display,
  logging it rather than silently complying with or silently dropping it.

## 10. Security Boundaries

- **Ingestion boundary**: URL validated against an allowlist (GitHub HTTPS
  URLs only, MVP); `git` invoked via subprocess with argument arrays (never
  a shell string); clone is shallow, depth-limited, submodule-disabled,
  time- and size-capped with the clone aborted mid-stream if it exceeds
  caps; clone target is a freshly created, uniquely named directory with
  restricted permissions.
  - **GitHub API correctness**: repository identity is resolved via the
    GitHub REST API (`GET /repos/{owner}/{repo}`), not by regex-parsing the
    URL alone — the API additionally returns the reported `size`, default
    branch, and existence/visibility, so an oversized or private repository
    can be rejected *before* a clone is attempted, not just after.
- **Filesystem boundary**: all paths touched during analysis are resolved
  (`realpath`) and checked to remain under the job's clone root before any
  read; symlinks that escape the root are refused, not followed.
- **Execution boundary**: static analysis only. Python source is parsed
  with `ast.parse`, never imported or `exec`'d. No analyzed repository code
  ever runs.
- **LLM boundary**: see §9 isolation; additionally, before any repository
  text is sent to an LLM provider, it passes a lightweight high-confidence
  secret-pattern scan (API keys, private key headers, common credential
  formats) and matches are redacted from the outgoing prompt and from
  anything persisted/logged.
- **Knowledge-pack boundary**: imported packs are schema-validated
  (Pydantic, strict mode — unknown/extra fields rejected or explicitly
  quarantined) before any value is used; archive extraction enforces a
  total-size cap, an entry-count cap, and rejects paths that would resolve
  outside the extraction root or any symlink entries; nothing in a pack is
  ever executed or `eval`'d.
- **Resource boundary**: per-job wall-clock timeout, memory ceiling, file-
  count/file-size caps (oversized individual files are truncated for
  analysis with that truncation recorded, not silently ignored), and a
  bounded worker concurrency so one job cannot starve others.
- **Private repositories**: explicitly out of scope for now (see
  `REQUIREMENTS.md`); the ingestion boundary above is designed so adding
  credentialed clone later is an additive change (a credential-resolution
  step before the existing clone step), not a redesign.
