# RepoMind — Technology Stack

Status: **Planning stage** for Phase 2 onward. Decisions below are the
recommended stack for Phase 1 onward; the Phase 1 choices (FastAPI,
SQLAlchemy/Alembic, Postgres, React/Vite/TypeScript, Docker Compose) are
now implemented as described — see [`README.md`](../README.md). Each
choice is accompanied by the alternatives considered and why it was or
wasn't chosen. Nothing is adopted "because the prompt suggested it" — each
line is justified against RepoMind's actual requirements.

## Guiding Criterion

Pick the simplest technology that can correctly support the *current* phase
without foreclosing the *later* phases. Defer a technology if its benefit
only materializes at a scale or feature set we don't have yet (e.g. Neo4j,
Celery/Redis) — but design the seam so swapping it in later doesn't require
a rewrite.

## Backend

**Python 3.12+, FastAPI, Pydantic v2 — selected.**

- Why: the static-analysis ecosystem we depend on (Python's own `ast`
  module, `tree-sitter` Python bindings, GitPython) is Python-first. Using
  the same language for the analysis engine and the API avoids a
  serialization boundary between "the thing that understands code" and "the
  thing that serves it." FastAPI gives us async I/O (needed for LLM calls
  and git operations without blocking), automatic OpenAPI schema generation
  (useful for the knowledge-pack and Q&A API contracts being genuinely
  documented), and first-class Pydantic integration — which we rely on
  structurally, not cosmetically: every LLM output in the semantic engine is
  validated against a Pydantic schema before being trusted (see
  `ARCHITECTURE.md` §Semantic Understanding Engine).
- Alternatives considered: Node/TypeScript end-to-end (rejected — weaker
  static-analysis tooling for Python source, and we'd still want Python for
  `ast`-based introspection, creating a split anyway); Go (rejected — fast
  and good for the ingestion/worker path, but the AI/analysis ecosystem
  (embeddings, LLM SDKs, tree-sitter bindings, data science tooling) is
  meaningfully weaker, and the team cost of two backend languages isn't
  justified yet).

## Source Analysis

**Python `ast` module for Python source (MVP); `tree-sitter` reserved for
Phase 2+ multi-language support — selected.**

- Why: the MVP analyzes Python repositories only. Python's built-in `ast`
  module parses Python source without executing it, requires no extra
  dependency, and gives a fully-typed syntax tree with line numbers for
  free — sufficient for symbol extraction, docstring extraction, import
  resolution, and best-effort static call-edge detection. Introducing
  tree-sitter for a Python-only MVP would add a grammar dependency and a
  second parsing abstraction with no present payoff.
- Tree-sitter is still the correct choice *once* multi-language support is
  in scope (Phase 2 follow-on): it is incremental, polyglot, and
  execution-free (an important safety property — see `ARCHITECTURE.md`
  §Security), and has mature grammars for JS/TS, Go, Java, C/C++, Rust. The
  symbol-extraction layer should be written behind an internal interface
  (`LanguageAnalyzer`) from day one so adding tree-sitter-backed analyzers
  later doesn't require touching the semantic engine above it.
- Alternatives considered: Jedi/other Python-specific introspection
  libraries that actually *import* target code for richer type inference —
  rejected outright: RepoMind must never execute analyzed code (NFR1,
  security-critical, not just a style preference).

**Git CLI via subprocess (argument arrays, no shell) — selected**, wrapped
by a thin Python layer rather than a full GitPython dependency initially,
to keep the trusted-command surface small and auditable. GitPython can be
adopted later if the wrapper grows unwieldy.

## Database and Storage

**PostgreSQL + `pgvector` for both relational data and the knowledge graph
— selected for MVP and the foreseeable roadmap. No Neo4j at this time.**

- Why not a dedicated graph database now: Neo4j earns its keep when queries
  are deep, variable-length multi-hop traversals over a graph with high
  average branching and no natural hierarchy (e.g. "find all paths of
  length ≤5 between any two services across 50k microservice call edges").
  RepoMind's graph is, by design, a **bounded-depth hierarchy** (repository
  → subsystem → module → file → function, typically 4-6 levels) with a
  moderate number of nodes per repository (low thousands, not millions) and
  a small, closed set of relationship types. Every query we actually need —
  "children of this node," "nodes that implement this subsystem," "parent
  responsibility of this function," "shortest documented path between two
  nodes for Q&A context assembly" — is expressible as a recursive CTE or a
  two/three-hop join in PostgreSQL, and at this node count performs well
  within interactive latency budgets.
- `pgvector` lets embeddings (for subsystem clustering and Q&A retrieval)
  live in the same transactional store as the graph and relational metadata,
  avoiding a second system to keep consistent during incremental
  re-analysis.
- Revisit criterion (stated plainly so this isn't re-litigated without
  cause): if/when RepoMind needs cross-repository graph analytics, graph
  algorithms beyond simple traversal (centrality, community detection *at
  query time* rather than as an offline batch step), or node counts in the
  hundreds of thousands+ per instance, re-evaluate Neo4j. None of those are
  true for the MVP or the immediately following phases.
- Alternatives considered: SQLite (rejected — no native vector extension
  comparable to pgvector at the time of writing, weaker concurrent-write
  story for a background-worker + API split); Neo4j now (rejected per
  above, re-evaluate later); a pure in-memory graph library (networkx) as
  the system of record (rejected — not durable, not queryable by the API
  layer independent of the analysis process; networkx remains useful as an
  *in-process* tool during analysis, e.g. for community detection over the
  import graph, feeding results back into Postgres).

## Frontend

**React + TypeScript + Vite + Tailwind CSS — selected.** Standard, well
supported, no disagreement with the proposal.

**React Flow for the knowledge graph, not Cytoscape.js — selected.**

- Why: our graph is intentionally **hierarchical and progressively
  disclosed** (collapse/expand subsystem → module → file → function), not a
  force-directed "hairball" that needs layout algorithms or graph-theoretic
  analytics (centrality, clustering) rendered client-side. React Flow is a
  React-native library with first-class custom node components, which we
  need because every node must render a rich card (type, purpose snippet,
  evidence badge) rather than a plain circle/label — that's materially
  easier in React Flow's component model than bridging into Cytoscape's
  imperative canvas API from React. Cytoscape.js remains the better tool
  for large, non-hierarchical graphs with built-in layout/analysis
  algorithms; that is not our shape.
- Alternatives considered: Cytoscape.js (rejected per above, revisit only
  if a future feature genuinely needs force-directed layout over a large
  flat graph, e.g. a full cross-repo call graph view); D3 from scratch
  (rejected — more control than needed, higher build cost for the
  node-card-heavy UI we require).

## AI / LLM Integration

**Provider-agnostic LLM gateway behind a single internal interface —
selected.** Concretely: a small abstraction (`LLMClient.complete(...)`,
`LLMClient.complete_structured(schema, ...)`) implemented against:
- A hosted provider (Anthropic Claude as the reference/primary integration,
  given structured-output and long-context support suited to subsystem
  synthesis and Q&A),
- OpenAI as a second supported hosted provider (keeps the abstraction
  honest — if only one provider is ever implemented, the "abstraction" is
  fictional),
- Ollama for local/offline model use, primarily for cost-sensitive users and
  for development without hitting paid APIs repeatedly.

Every call that must produce structured data (subsystem synthesis, function
explanations, Q&A answers, evidence classification) goes through
`complete_structured` with a Pydantic schema and automatic validation +
bounded retry on schema-violating output. Free-text explanations still flow
through a schema wrapper (`{explanation: str, evidence: EvidenceLevel,
sources: [...]})` so evidence classification is structurally enforced, not
left to prompt-following.

**Embeddings:** configurable, defaulting to a local
`sentence-transformers` model for MVP (no additional API cost or external
call for the highest-volume operation — per-file/per-chunk embedding), with
hosted embedding APIs (OpenAI, Voyage) as swappable alternatives through the
same gateway pattern. Stored in `pgvector`.

- Alternatives considered: LangChain/LlamaIndex as an off-the-shelf
  orchestration layer (rejected for the core pipeline — RepoMind's retrieval
  and context-assembly logic is specific enough, and its correctness
  properties important enough (grounding, evidence classification,
  prompt-injection isolation), that a thin, fully-understood, custom
  abstraction is preferable to a large general-purpose framework whose
  defaults would have to be fought or audited anyway. A narrowly-scoped
  library primitive, e.g. for text chunking, may still be used where it
  doesn't carry this risk.)

## Background Jobs

**Lightweight durable worker backed by a PostgreSQL job table — selected
for MVP. No Celery/Redis yet.**

- Why: the MVP processes one analysis at a time, triggered by a user
  action, with multi-minute runtime and clear staged progress reporting — a
  job *queue* in the Celery sense (many concurrent tasks, multiple worker
  processes, retry topologies) is not yet a real requirement. A single
  Postgres-backed table (`analysis_jobs`: id, repo, status, stage, progress,
  error, timestamps) polled by one or a few async worker processes gives us
  durability (a restart doesn't lose job state) and progress visibility
  (FR/UX requirement: "Fetching repository... Parsing... Analyzing logic...")
  without a second infrastructure dependency (Redis) or a heavier framework.
- Revisit criterion: adopt Celery/Redis (or an equivalent, e.g. Arq, which
  is Redis-based but much lighter than Celery) when we need concurrent
  analysis of multiple repositories across multiple worker machines, or
  fine-grained per-task retry/rate-limit policies that the simple table
  can't express cleanly.
- Alternatives considered: Celery+Redis now (rejected — operational
  overhead disproportionate to current concurrency needs); pure in-process
  `asyncio` background tasks with no persistence (rejected — a process
  restart mid-analysis would silently lose a user's multi-minute job with
  no record of what happened).

## Deployment

**Docker Compose — selected**, with services: `api` (FastAPI), `worker`
(analysis pipeline), `db` (Postgres + pgvector), `web` (built frontend
served statically or via a small Node/Caddy container), and `ollama` as an
optional profile for local-model users. No orchestration platform
(Kubernetes etc.) is justified at this stage — this is correctly a
single-host, single-tenant deployment for the MVP and near-term roadmap.

## Testing

- **pytest** for backend/unit/integration tests, including fixture
  repositories (small, checked-in or synthetically generated Python
  packages) for deterministic analysis-pipeline tests that don't depend on
  live GitHub access or live LLM calls (LLM calls mocked/recorded via
  cassette-style fixtures for the semantic-engine tests; a smaller set of
  explicitly-marked tests may hit a real provider for integration
  confidence, run separately from the default fast suite).
- **Vitest** for frontend unit tests; component tests for graph
  interaction (selection, drill-down, bidirectional navigation) are a
  priority given how central that interaction is to the product.
- **Integration tests** that run the full pipeline against 2-3 small real
  open-source Python repositories pinned to a specific commit SHA, checked
  against hand-verified ground truth (see `DEVELOPMENT_PLAN.md` Phase 8 and
  the evaluation approach referenced there).

## Summary Table

| Concern | Choice | Deferred alternative | Trigger to revisit |
|---|---|---|---|
| Backend language/framework | Python, FastAPI, Pydantic | — | — |
| Python analysis | `ast` module | — | — |
| Multi-language analysis | — | `tree-sitter` | Non-Python repo support becomes in-scope |
| Git access | `git` CLI via subprocess | GitPython | Wrapper complexity outgrows thin layer |
| Graph + relational storage | PostgreSQL + pgvector | Neo4j | Cross-repo graph analytics or 100k+ node graphs per instance |
| Frontend graph viz | React Flow | Cytoscape.js | A flat, large, force-directed graph becomes a real feature |
| LLM access | Custom provider-agnostic gateway | LangChain/LlamaIndex | Orchestration needs outgrow a thin custom layer |
| Embeddings | Local `sentence-transformers` (default) | Hosted embedding API | Local model quality/latency insufficient |
| Background jobs | Postgres-backed worker | Celery + Redis | Multi-repo concurrent analysis at scale |
| Deployment | Docker Compose | Kubernetes | Multi-host/multi-tenant need |
