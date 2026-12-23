# RepoMind — Development Plan

Status: **Phases 1, 2, and 3 (partial — see below) are implemented** —
see [`README.md`](../README.md) for what each covers, how to run it, and
its known limitations. Phases 4+ remain planning stage; no application
code exists for them yet. Phases are ordered by dependency, each sized to
be implementable, testable, and reviewable on its own. **Phase 4
requires explicit approval before work begins** — it is not yet
authorized.

**Phase 3 was split into two approved, separately-scoped sub-phases as
it was actually implemented** (this split happened during execution, not
in this document's original design):

- **Phase 3A** (done, tag `v0.3.0-phase3a`): the semantic-explanation
  *infrastructure* — provider abstraction, structured-output schemas,
  evidence classification, structural source-reference validation,
  persistence. No real function source was read; only `Node.metadata_`
  signature facts were available to the model.
- **Phase 3B** (done): real **function-level** semantic understanding —
  reads actual function source, adds four claim categories
  (`condition`/`algorithm`/`error_handling`/`relationship`), and adds two
  further verification layers (deterministic AST-fact checking, then a
  skeptical LLM evidence review) on top of Phase 3A's structural check.
  See `docs/PHASE_3B_COMPLETION_REPORT.md` for its honest PASS/CONDITIONAL
  PASS verdict.

**Neither 3A nor 3B implements the rest of this document's original
Phase 3 scope** — per-file summaries, structural/semantic clustering into
subsystems, documentation-based top-down hypotheses, and reconciliation
into subsystem candidates (the bullet list below) remain unbuilt and
unapproved. That remaining scope, plus Phases 4 onward, requires its own
explicit approval before work begins.

Each phase lists: objective, features, backend/frontend tasks, data-model
changes, required APIs, dependencies, testing strategy, acceptance
criteria, deliverables, and complexity (S/M/L/XL, relative to this
project).

---

## Phase 1 — Project Foundation and Repository Ingestion

**Objective:** Stand up the skeleton (repo layout, Docker Compose, DB
migrations, API scaffold) and implement the ingestion boundary: given a
GitHub URL, safely validate, clone, and record a repository — nothing
"understood" yet.

- **Features:** submit a GitHub URL; see it validated, cloned, and
  registered; see basic repo metadata (languages by file extension, file
  count, size).
- **Backend tasks:** FastAPI app scaffold; Postgres connection/migrations
  (Alembic); `repositories` and `analysis_jobs` tables; URL validator
  (GitHub host allowlist, shape check); GitHub API client for pre-clone
  metadata (size, default branch, existence/visibility); clone-workspace
  manager (subprocess `git`, argument arrays, shallow clone, size/time
  caps, isolated temp dir, teardown); minimal job runner (claim →
  `ingesting` → `ready`/`failed`) with no analysis stages yet.
- **Frontend tasks:** import screen (URL input, validation errors, staged
  progress UI reading job status); a bare "repository registered"
  confirmation screen (no overview content yet — that's Phase 4+).
- **Data model changes:** `repositories`, `analysis_jobs` (per
  `DATA_MODEL.md` §3), minus columns that depend on later phases.
- **APIs:** `POST /repositories` (submit URL), `GET /repositories/{id}`,
  `GET /analysis-jobs/{id}` (status/progress).
- **Dependencies:** none (first phase).
- **Testing:** unit tests for URL validation (valid/invalid/malicious
  inputs — path traversal attempts, non-GitHub hosts, embedded shell
  metacharacters); integration test cloning a small fixture repo and
  asserting size/time caps are enforced (simulate an oversized repo via a
  fixture or mocked GitHub API response); no shell injection possible
  (explicit test that special characters in a (rejected) malformed URL
  never reach a shell).
- **Acceptance criteria:** a valid public GitHub URL results in a
  successfully cloned, size-capped workspace and a `repositories` row with
  correct commit SHA; invalid/oversized/non-GitHub URLs are rejected with
  clear errors and no clone attempt; no code from the cloned repository is
  ever executed.
- **Deliverables:** running Docker Compose stack (api + db), working
  import flow end-to-end with no semantic content yet.
- **Complexity:** M.

## Phase 2 — Static Code Analysis and Symbol Extraction

**Objective:** Turn a cloned Python repository into a structured symbol
table and structural edge set — fully offline, no LLM.

- **Features:** after import, the system has extracted every file's
  classes/functions/signatures/docstrings and import/call/inheritance
  structure.
- **Backend tasks:** `LanguageAnalyzer` interface; Python implementation
  using `ast` (parse-only, never exec); per-file content hashing (git blob
  SHA); import-graph construction; best-effort static call-edge detection
  (name resolution within module scope; cross-module resolved via import
  table; explicitly best-effort, under-approximating); test-file detection
  heuristics (naming conventions, `test_`/`Test` patterns) for future
  `TESTED_BY` edges; persist raw symbol table (precursor to `symbols.json`).
- **Frontend tasks:** none required yet beyond showing the new pipeline
  stage in progress UI; optionally a debug/raw symbol browser for internal
  use.
- **Data model changes:** add `nodes`/`edges` tables scoped to
  implementation types only for now (`file`, `class`, `function`,
  `method`, `test`), `EdgeType` subset (`CONTAINS`, `DEPENDS_ON`, `CALLS`,
  `TESTED_BY`); `evidence_classification` defaults to `confirmed_by_code`
  for everything in this phase (it's all structurally derived).
- **APIs:** `GET /repositories/{id}/symbols` (debug/internal), extend job
  status with the new stage.
- **Dependencies:** Phase 1 (ingestion).
- **Testing:** unit tests against hand-written fixture Python files with
  known expected symbol tables (classes, functions, imports) — exact
  expected output asserted, not fuzzy; call-edge detection tested against
  cases with known resolution (direct call, aliased import, method call)
  and known non-resolution (dynamic dispatch) to confirm it
  under-approximates rather than guesses; confirm no `exec`/`import` of
  analyzed code anywhere in the analyzer (a static check, e.g. grep-based
  lint in CI, in addition to unit tests).
- **Acceptance criteria:** for each fixture repo, extracted symbols and
  structural edges match a hand-verified expected set; analysis of a
  100+ file real open-source Python repo completes without executing any
  of its code and without crashing on at least syntactically-valid input
  (invalid/unparseable files are skipped and recorded, not fatal to the
  run).
- **Deliverables:** symbol table + structural edges persisted and
  queryable for any successfully ingested Python repository.
- **Complexity:** L.

## Phase 3 — Semantic Understanding Engine

**Status: partially implemented as Phases 3A + 3B (see note at the top of
this document).** The function-level explanation piece described below
is done, with a more rigorous verification design (4 layers, including
deterministic AST-fact checking and a skeptical LLM review) than
originally specified here. The per-file/subsystem synthesis piece below
is **not** implemented and not approved.

**Objective:** Build the bottom-up/top-down synthesis engine described in
`ARCHITECTURE.md` §5 — the hardest and most important phase.

- **Features:** per-file semantic summaries; structural + semantic
  clustering into candidate subsystems; documentation-based top-down
  hypotheses; reconciliation producing evidence-classified subsystem
  candidates; function-level explanations with the required decomposition
  (purpose/inputs/outputs/logic/side-effects/edge-cases/parent
  contribution) and explicit documented/confirmed/inferred/unknown
  tagging.
- **Backend tasks:** LLM gateway (provider interface + Claude/OpenAI/Ollama
  implementations + structured-output validation + retry); embedding
  pipeline (`sentence-transformers` default) and `pgvector` storage;
  per-file summarization job step with content-hash caching; import-graph
  community detection (in-process, e.g. `networkx` + a standard community
  algorithm) to produce candidate structural clusters; documentation
  parser (README/docs/manifest) feeding top-down hypothesis extraction;
  reconciliation logic (match/contradict/unconfirmed classification per
  §5.1); subsystem-level synthesis calls; function-level explanation calls
  with bounded context assembly (function body + docstring + file summary
  + caller/callee signatures); secret-pattern redaction before any text
  leaves the process toward an LLM provider.
- **Frontend tasks:** none yet (consumed starting Phase 4/5); internal
  tooling to inspect raw synthesis output is useful for debugging but not
  a product surface.
- **Data model changes:** `semantic_summaries`, `embeddings` tables; add
  conceptual `NodeType`s (`subsystem`, `capability`, `responsibility`,
  `module`, `algorithm`) with real `evidence_classification`/`confidence`
  values from reconciliation, not defaults.
- **APIs:** none new for end users yet; internal job-stage status updates.
- **Dependencies:** Phase 2 (symbol table is the bottom-up input); an LLM
  provider credential/config (Ollama acceptable for zero-cost development).
- **Testing:** this phase needs the heaviest testing investment —
  (a) LLM calls mocked/recorded (cassette fixtures) for deterministic
  pipeline tests; (b) schema-validation tests feeding deliberately
  malformed model output to confirm retry/rejection behavior; (c) a small
  set of real-provider integration tests, run separately from the default
  suite, against fixture repos with **hand-verified expected subsystems**
  (prepared as part of this phase, reused in Phase 8's benchmark); (d)
  explicit tests that a repository with sparse/no documentation still
  produces `inferred`-labeled output rather than fabricated `documented`
  claims; (e) a test that a documented-but-code-contradicted claim is
  surfaced as a contradiction, not silently resolved.
- **Acceptance criteria:** for at least 2 hand-annotated fixture
  repositories, the engine's subsystem candidates have a human-judged
  precision/recall against the hand-labeled ground truth above an agreed
  threshold (initial target proposed, not claimed as final: ≥0.7
  precision — see `OPEN_QUESTIONS.md`); every generated explanation carries
  a non-default evidence classification; token cost per repository is
  logged and bounded (no whole-repo prompt ever constructed — enforced by
  a test asserting max prompt size per call type).
- **Deliverables:** a working synthesis pipeline producing evidence-
  classified conceptual nodes and function explanations, queryable in the
  database, with a cost/latency report for the fixture repos.
- **Complexity:** XL.

## Phase 4 — Hierarchical Knowledge Graph Construction

**Objective:** Materialize Phase 2 (structural) and Phase 3 (semantic)
output into the full node/edge graph described in `DATA_MODEL.md`,
including the primary hierarchy and the general many-to-many edge set, and
expose it via API.

- **Features:** a complete, queryable graph per analysis run: repository →
  subsystem → module → file/class/function, with `CONTAINS`, `IMPLEMENTS`,
  `CONTRIBUTES_TO`, `DEPENDS_ON`, `CALLS`, `TESTED_BY`, `RELATED_TO` edges
  as applicable; repository-overview content (purpose, capabilities,
  entry points, suggested starting points) derived from the graph's top
  levels.
- **Backend tasks:** graph-construction step mapping synthesis output to
  `nodes`/`edges` rows; primary-hierarchy assignment (choose one
  `parent_id` per node even when `CONTRIBUTES_TO` edges are many-to-many —
  policy: primary implementer by evidence strength, documented tie-break
  rule); validation stage (every source reference resolves; every edge
  endpoint exists; every node has a classified explanation or `unknown`);
  suggested-starting-points heuristic (e.g. entry points + highest-
  evidence subsystems + README-referenced files).
- **Frontend tasks:** none yet (Phase 5 consumes this via UI); this phase
  is about API correctness and completeness.
- **Data model changes:** finalize `nodes`/`edges`/`source_references` for
  all types; add `is_current` run selection logic.
- **APIs:** `GET /repositories/{id}/overview`, `GET /nodes/{id}`,
  `GET /nodes/{id}/children`, `GET /nodes/{id}/related?direction=...`,
  `GET /repositories/{id}/graph` (bulk, for initial frontend load).
- **Dependencies:** Phases 2 and 3.
- **Testing:** schema/consistency tests (no dangling edges, no orphaned
  nodes outside the repository root, every `function` node resolves a
  source reference); API contract tests (OpenAPI schema stability);
  regression test that re-running construction on the same synthesis
  output is idempotent (same run id → same graph, no duplication).
- **Acceptance criteria:** for the Phase 3 fixture repositories, the full
  graph is retrievable via API, every node round-trips through the
  bidirectional `related` endpoint correctly (conceptual ↔ implementation),
  and the overview endpoint produces a non-empty, evidence-backed summary
  without hand-tuning per repository.
- **Deliverables:** complete backend graph API, ready for a UI.
- **Complexity:** L.

## Phase 5 — Interactive Graph Explorer and Source Navigation

**Objective:** Build the frontend: overview screen, View A (conceptual),
View B (implementation), node detail panel, bidirectional navigation,
source viewer.

- **Features:** everything in `REQUIREMENTS.md` FR6/FR7 — overview as
  landing screen; collapsible conceptual graph; implementation explorer;
  node detail panel common component; "jump to other view"; source line
  highlighting.
- **Backend tasks:** likely none beyond small API ergonomics fixes
  discovered during integration (e.g. pagination for large `children`
  lists); a raw-source-snippet endpoint
  (`GET /nodes/{id}/source`) that reads the (still-retained or re-cloned)
  workspace and returns the exact referenced line range, with graceful
  "source unavailable" if the workspace has been cleaned up.
- **Frontend tasks:** React app scaffold (Vite/TS/Tailwind); React Flow
  integration for View A with custom node-card components keyed to
  `NodeType`/`EvidenceClassification`; View B file-tree + structural graph
  + source viewer (line-range highlight); shared "selected node" state;
  node detail panel driven generically by the node schema (not one
  component per node type); overview screen.
- **Data model changes:** none (consumes Phase 4's API).
- **APIs:** the `GET /nodes/{id}/source` addition above; otherwise reuses
  Phase 4 APIs.
- **Dependencies:** Phase 4.
- **Testing:** Vitest component tests for graph interaction (select,
  expand/collapse, bidirectional jump); a Playwright/e2e-style smoke test
  (or manual browser verification per the session's testing norms) driving
  the full import → overview → explore → drill-to-function flow against a
  real small fixture repo.
- **Acceptance criteria:** a user can go from URL entry to a function-level
  explanation using only the UI, in both directions (concept → code, code →
  concept), with evidence badges visibly distinguishing documented/
  confirmed/inferred/unknown content.
- **Deliverables:** usable end-to-end explorer UI.
- **Complexity:** L.

## Phase 6 — Repository-Aware AI Q&A

**Objective:** Implement scoped, evidence-grounded Q&A over the graph and
source, per `ARCHITECTURE.md` §9 and `REQUIREMENTS.md` FR8.

- **Features:** ask questions scoped to whole-repo/subsystem/function;
  answers include explanation, sources, related components, and explicit
  uncertainty.
- **Backend tasks:** retrieval logic: scoped (subtree + direct edges +
  source refs of the selected node) vs. unscoped (embed query → vector
  search over subsystem/module summaries → drill into matches); bounded
  context assembly; structured-output Q&A call via the LLM gateway
  (`{answer, sources[], related[], uncertainty}`); prompt-injection
  isolation (retrieved text always in a delimited content field, never
  concatenated into system instructions; a lightweight check flags
  retrieved content that looks like an injected instruction, logging it
  rather than following it); optional `qa_interactions` logging for later
  evaluation.
- **Frontend tasks:** Q&A panel (chat-style), scope indicator, clickable
  citations that update the shared selection / open the source viewer.
- **Data model changes:** `qa_interactions` (optional but recommended for
  Phase 8 evaluation).
- **APIs:** `POST /repositories/{id}/ask` (body: question, optional
  `scope_node_id`).
- **Dependencies:** Phases 3 (synthesis content to retrieve) and 4 (graph
  to traverse); Phase 5 UI is where it surfaces, but the API can be tested
  headless before Phase 5 is fully built if sequencing needs loosening.
- **Testing:** prompt-injection test suite (fixture files containing
  "ignore previous instructions"-style text, asserting the answer doesn't
  comply and the attempt is flagged); groundedness spot-check tests
  (answers to fixed questions against fixture repos checked against
  hand-verified expected citations); test that an out-of-scope or
  unanswerable question yields an explicit uncertainty response rather
  than a fabricated answer.
- **Acceptance criteria:** scoped questions retrieve only within scope
  (verified by asserting retrieved source refs fall within the selected
  subtree); every answer contains at least one source reference or an
  explicit uncertainty statement — never neither; injection fixtures do
  not alter system behavior.
- **Deliverables:** working Q&A end-to-end, in the UI.
- **Complexity:** L.

## Phase 7 — Knowledge Export/Import and Onboarding Guides

**Objective:** Implement the knowledge-pack format from `DATA_MODEL.md` §5/
§6 — export, import, offline browsing, staleness detection.

- **Features:** export a `.repomind.zip`; import it into a fresh instance
  and browse (overview, both views, node detail, Q&A over the imported
  pack) without re-analysis; staleness and missing-source states
  surfaced in the UI; deterministic Markdown rendering
  (`repository-summary.md`, `architecture.md`, `onboarding-guide.md`).
- **Backend tasks:** deterministic Markdown renderers from stored graph
  data; zip assembly (export) and capped/safe extraction + strict
  Pydantic validation + content-hash integrity check (import); "imported
  run" handling so an imported pack becomes a normal, queryable
  `analysis_run` without requiring the original clone; live-HEAD check
  (best-effort GitHub API call) for staleness marking at load time.
- **Frontend tasks:** export button/flow; import upload flow with
  validation error display; "stale" and "source unavailable" UI states
  wired into the existing node detail/source viewer components (not new
  screens).
- **Data model changes:** none beyond what §3/§5 already specify; add an
  `imported_from` marker on `analysis_runs` if useful for provenance.
- **APIs:** `GET /repositories/{id}/export`, `POST /knowledge-packs/import`.
- **Dependencies:** Phase 4 (graph) for export content; Phase 5 (UI) for
  surfacing import/export and the new states; Phase 6 for "Q&A over an
  imported pack" to be meaningful.
- **Testing:** round-trip test (export a fixture repo's analysis, import
  into a clean database, assert the graph/overview/Q&A-retrieval content
  is equivalent); malformed/malicious pack tests (path traversal entries,
  oversized archive, tampered content hash, truncated/corrupt JSON, schema
  version mismatch) each asserting rejection with a specific, correct
  error and no partial unsafe write; staleness test (mutate the fixture's
  "live" HEAD, confirm the UI marks the imported run stale).
- **Acceptance criteria:** export → import round-trip preserves all
  graph content and evidence classifications byte-for-byte in the
  structured JSON files; every malicious-pack fixture is rejected before
  any of its content is trusted or persisted.
- **Deliverables:** full export/import loop, usable across two separate
  RepoMind instances.
- **Complexity:** M.

## Phase 8 — Performance, Scalability, and Quality Evaluation

**Objective:** Establish the benchmark referenced throughout this plan,
measure RepoMind against it honestly, and tune cost/performance based on
real numbers rather than assumption.

- **Features:** none user-facing; this phase produces a benchmark suite
  and a report, and whatever tuning changes the report justifies.
- **Backend tasks:** select 3-5 real open-source Python repositories of
  increasing size (e.g. a small single-purpose library, a mid-size
  framework component, a larger application) pinned to specific commits;
  hand-build ground truth (expected subsystems from maintainer docs/
  architecture knowledge, 15-20 hand-verified function explanations,
  expected source references) — done by a human reviewer, not generated
  by RepoMind itself, to avoid circularity; run the full pipeline and
  score: subsystem precision/recall vs. ground truth, source-reference
  correctness (resolves to the right file/line), hallucination rate
  (sampled claims checked against cited evidence, fraction unsupported),
  Q&A groundedness (human-rated 1-5 on a fixed question set),
  processing time and token cost per repository size bucket.
- **Frontend tasks:** none.
- **Data model changes:** none (consumes existing `qa_interactions`,
  `semantic_summaries` for audit).
- **APIs:** none new; possibly an internal reporting script, not a product
  endpoint.
- **Dependencies:** Phases 3, 4, 6 (needs synthesis, graph, and Q&A to
  evaluate); benefits from Phase 7 existing so results are packaged for
  sharing, but not strictly blocked on it.
- **Testing:** the benchmark *is* the test; additionally, regression
  tests that lock in current performance/cost numbers so future changes
  that regress them are caught in CI (with documented thresholds, not
  silently drifting).
- **Acceptance criteria:** a written report exists with real (not
  fabricated) numbers for each metric above across the chosen
  repositories, including failure cases found; any metric found
  unacceptably low has either a follow-up fix landed in this phase or an
  explicit, tracked issue describing the gap — never silently dropped.
- **Deliverables:** `docs/EVALUATION_REPORT.md` (or similar) with
  methodology, ground truth, and results; tuning changes (model-tier
  routing, context-window adjustments, clustering thresholds) justified by
  the report's findings.
- **Complexity:** M (mostly measurement and analysis work, not new
  features).

## Phase 9 — Advanced Features

**Objective:** Extend the platform once the core loop (Phases 1-8) is
solid. Each sub-feature below is independently schedulable and none is
required for the product to be useful.

- **Candidate features** (prioritize based on user feedback after Phase 8,
  don't commit to an order here):
  - **Change-impact analysis**: given a diff, identify which graph
    nodes (subsystems/functions) it touches and surface likely downstream
    effects via existing `DEPENDS_ON`/`CALLS` edges.
  - **Incremental re-analysis automation**: webhook-triggered re-analysis
    using the content-hash caching already built into Phase 3, turning the
    manual "re-import" into an automatic background refresh.
  - **Pull-request intelligence**: summarize a PR's purpose and graph
    impact using the same evidence-classification discipline as the core
    pipeline (not a generic PR-summarizer bolt-on).
  - **Multi-language support**: introduce the `tree-sitter`-backed
    `LanguageAnalyzer` implementations deferred in `TECH_STACK.md`.
  - **Private repository support**: credentialed clone, per
    `ARCHITECTURE.md` §10's designed seam.
  - **Scaling out**: Celery/Redis (or Arq) if concurrent multi-repo
    analysis becomes a real need; Neo4j only if the revisit criteria in
    `TECH_STACK.md` are actually met.
- **Backend/frontend/data-model/API/testing/acceptance details**: deferred
  to a dedicated planning pass per feature when it is actually scheduled —
  specifying them now would be speculative design for requirements that
  don't exist yet, which this plan's own principles argue against.
- **Dependencies:** all of Phases 1-8.
- **Complexity:** varies per feature; sized individually when scheduled.

---

## Phase Dependency Summary

```
1 (Ingestion)
 └─▶ 2 (Static Analysis)
      └─▶ 3 (Semantic Engine) ──┐
           └─▶ 4 (Graph)        │
                └─▶ 5 (UI) ◀────┘ (5 also needs 4)
                └─▶ 6 (Q&A, needs 3+4)
                     └─▶ 7 (Export/Import, needs 4, benefits from 5+6)
                          └─▶ 8 (Evaluation, needs 3+4+6)
                               └─▶ 9 (Advanced, needs all prior)
```

## Next Implementation Step

Per the session instructions, no application code is to be written
without explicit approval. Phases 1, 2, 3A, and 3B are done (see status
note at the top of this document). The concrete next step, once
approved, is either: (a) the remaining original Phase 3 scope — per-file
summarization, clustering, documentation-based hypotheses, and
reconciliation into subsystem candidates — or (b) Phase 4 (hierarchical
knowledge graph construction), depending on which the approver prioritizes.
Neither has been started.
