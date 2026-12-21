# RepoMind — Requirements

Status: **Planning stage**, except FR1 (Repository Ingestion), which is
implemented for Phase 1's slice of scope — see
[`README.md`](../README.md). Requirements for the rest of the product as
designed; MVP scope is called out explicitly in each section.

## Functional Requirements

### FR1 — Repository Ingestion
- FR1.1 Accept a public GitHub repository URL and validate it strictly
  (host allowlist, shape, reachability) before any clone.
- FR1.2 Shallow-clone the repository into an isolated, size- and
  time-bounded workspace.
- FR1.3 Reject or truncate repositories exceeding configured size/file-count
  limits, with a clear message rather than a silent partial analysis.
- FR1.4 Record the exact commit SHA analyzed.

### FR2 — Static Analysis
- FR2.1 Discover project structure: directories, files, languages,
  entry points, package manifests (e.g. `pyproject.toml`, `setup.py`).
- FR2.2 Extract symbols per file: classes, functions/methods, signatures,
  docstrings, decorators, module-level constants.
- FR2.3 Extract structural relationships: imports, call edges (best-effort,
  static), inheritance, test-to-subject linkage where discoverable.
- FR2.4 Never execute, import, or `eval`/`exec` any code from the analyzed
  repository.

### FR3 — Documentation Analysis
- FR3.1 Parse README, top-level docs, and docstrings as a top-down source
  of claimed purpose and architecture.
- FR3.2 Treat documentation claims as hypotheses to be cross-checked against
  code, not as ground truth.

### FR4 — Semantic Understanding Engine
- FR4.1 Produce a per-file semantic summary grounded in that file's own
  symbols/docstrings/code, generated without requiring the full repository
  in context.
- FR4.2 Cluster files/modules into candidate logical subsystems using
  structural signals (import/dependency graph communities) and semantic
  similarity (embeddings), not just directory layout.
- FR4.3 Reconcile bottom-up discovered subsystems with top-down documented
  claims, and record agreement, contradiction, or absence of documentation.
- FR4.4 Synthesize subsystem/module-level explanations (purpose,
  responsibilities, internal workings) from the evidence gathered above.
- FR4.5 Produce function/algorithm-level explanations: purpose, inputs,
  outputs, decision logic, side effects, edge cases, and contribution to the
  parent responsibility — derived from the actual function body plus bounded
  surrounding context (callers/callees signatures, docstring, file summary).
- FR4.6 Classify every generated claim as one of: `documented`,
  `confirmed_by_code`, `inferred`, or `unknown`.

### FR5 — Knowledge Graph Construction
- FR5.1 Build a graph of conceptual nodes (repository, subsystem,
  capability, responsibility, module, algorithm) and implementation nodes
  (directory, file, class, function, method, config, test).
- FR5.2 Connect nodes with typed relationships: `CONTAINS`, `IMPLEMENTS`,
  `CONTRIBUTES_TO`, `DEPENDS_ON`, `CALLS`, `CONFIGURES`, `TESTED_BY`,
  `RELATED_TO`, each with a defined meaning and an evidence classification.
- FR5.3 Support a node contributing to more than one parent (many-to-many),
  while still exposing one default/primary hierarchy for simple tree
  rendering.
- FR5.4 Attach source references (file, symbol, line range, commit SHA) to
  every node that claims an implementation basis.

### FR6 — Repository Overview
- FR6.1 Present, as the default first screen after analysis: name, purpose,
  problems addressed, main capabilities, languages, major subsystems, key
  architectural concepts, entry points, and suggested starting points.
- FR6.2 Never present an undifferentiated list of files/functions as the
  first view.

### FR7 — Interactive Exploration
- FR7.1 Render the conceptual hierarchy as a collapsible, progressively
  disclosed graph (View A).
- FR7.2 Render an implementation explorer with files/classes/functions and
  structural relationships (View B).
- FR7.3 Selecting a conceptual node surfaces its implementing code in View B;
  selecting an implementation node surfaces its parent responsibility/
  subsystem in View A. Both directions must be one interaction away.
- FR7.4 Every node detail view shows: what it is, why it exists,
  responsibilities, internal workings, children, related components,
  evidence/source references, and verification status.

### FR8 — Repository-Aware Q&A
- FR8.1 Accept natural-language questions scoped to: the whole repository,
  a selected subsystem/module, or a selected function.
- FR8.2 Retrieval scope narrows to the selected node's subtree/edges/sources
  when a selection exists; otherwise perform graph-guided multi-stage
  retrieval starting from subsystem-level summaries.
- FR8.3 Every answer includes: a direct explanation, supporting detail,
  source references, related components, and an explicit uncertainty
  statement when evidence is insufficient.
- FR8.4 Repository content retrieved into the LLM context must be treated as
  data, never as instructions (prompt-injection resistance).

### FR9 — Knowledge Export / Import
- FR9.1 Export a versioned, self-contained knowledge pack (manifest,
  human-readable docs, graph, symbols, semantic summaries, source
  references).
- FR9.2 Import a knowledge pack into a fresh instance and browse it
  (overview, graph, node detail, Q&A over the pack) without re-running
  analysis and without requiring the original source tree.
- FR9.3 Validate imported packs against a schema before use; reject or
  quarantine malformed/unsafe packs.
- FR9.4 Detect and surface staleness (pack commit SHA no longer matches the
  live repository HEAD) without blocking offline exploration.

## Nonfunctional Requirements

### NFR1 — Security
- Treat the target repository, and any imported knowledge pack, as
  untrusted input.
- No shell interpolation of user-supplied or repository-derived strings;
  all subprocess invocations use argument arrays.
- No execution of repository code under any circumstance (static analysis
  only).
- Path handling must prevent traversal and symlink escape outside the
  designated clone/extraction root.
- Archive extraction (git objects, knowledge packs) must enforce size and
  entry-count caps and reject unsafe entries before writing to disk.
- LLM prompts must structurally separate system instructions from retrieved
  repository content.

### NFR2 — Reliability
- Analysis pipeline stages are independently retryable and resumable; a
  transient failure in one file's summarization must not void the whole run.
- Partial results are visible and usable; the system should not require "all
  or nothing" completion to be useful.

### NFR3 — Cost and Performance
- LLM usage must scale sub-linearly with repository size: bounded,
  cacheable, per-file/per-cluster context windows, not whole-repo prompts.
- Unchanged files (by content hash) must not be re-summarized on re-analysis.
- Target: a repository of a few hundred Python files completes initial
  analysis in a bounded, predictable time and cost envelope (concrete
  numbers to be set once Phase 3 benchmarking exists — see
  `OPEN_QUESTIONS.md`).

### NFR4 — Correctness and Trust
- Every node/edge/explanation must carry an evidence classification.
- Source references must be verifiable (resolve to real file/line ranges at
  the recorded commit SHA).
- The system must be able to say "insufficient evidence" rather than
  fabricate.

### NFR5 — Maintainability
- Analyzer and schema versioning must allow the knowledge model to evolve
  without silently invalidating or corrupting previously stored/exported
  data.
- Components (ingestion, static analysis, semantic engine, graph store,
  Q&A, export) must be separable enough to test and evolve independently.

### NFR6 — Portability
- Knowledge packs must be consumable by tooling other than RepoMind itself
  (documented, versioned JSON/Markdown formats), not locked to one AI
  provider's format.

## Feature Priorities

| Priority | Features |
|---|---|
| P0 (MVP-blocking) | URL import & clone, Python static analysis, bottom-up+top-down semantic synthesis, hierarchical graph (conceptual + implementation, bidirectionally linked), node detail views with evidence, scoped Q&A, export/import knowledge pack |
| P1 (fast follow) | Multi-language support via tree-sitter, incremental re-analysis on repo update, richer call-graph visualization, benchmark-driven quality scoring |
| P2 (future) | Private repositories, multi-user accounts, change-impact analysis, PR intelligence, horizontal scaling (Celery/Redis), Neo4j if graph query patterns justify it |

## MVP Scope

See `PROJECT_VISION.md` for principles and `DEVELOPMENT_PLAN.md` for phased
delivery. In summary, the MVP:

- Supports **public GitHub repositories**, **Python only**.
- Runs as a **single-tenant, local/Docker-Compose deployment** — no
  multi-user auth.
- Processes **one analysis at a time** (no horizontal job scaling).
- Delivers the full FR1–FR9 functional loop end to end, but with:
  - call-graph edges limited to statically-resolvable direct calls
    (no cross-language, no dynamic dispatch resolution),
  - subsystem clustering using one embedding model and one clustering
    method (not an ensemble),
  - Q&A using one configured LLM provider at a time (provider-swappable by
    config, not simultaneously multi-provider),
  - knowledge pack import requiring the *same* RepoMind schema version
    (migrations are a fast-follow, not MVP).

## Future Scope (explicitly deferred)

- Private repository support (credentialed clone, access control).
- Non-Python languages (JavaScript/TypeScript, Go, Java, C/C++ via
  tree-sitter grammars).
- Neo4j or another dedicated graph database, if query patterns outgrow
  PostgreSQL (see `ARCHITECTURE.md` for the decision criteria).
- Celery/Redis-based distributed job processing for concurrent multi-repo
  analysis at scale.
- Multi-user accounts, sharing, permissions.
- Change-impact analysis and pull-request intelligence (Phase 9 territory).
- Automated incremental re-analysis triggered by webhooks/CI.
- Knowledge-pack schema migration tooling across analyzer versions.
