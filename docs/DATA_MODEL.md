# RepoMind — Data Model

Status: **Planning stage** for the knowledge-graph/knowledge-pack portions
(Phase 4+). The `repositories` and `analysis_jobs` tables are implemented
— see the actual migration at
`backend/alembic/versions/0001_initial_schema.py` for exact DDL, which is
authoritative over the logical schema below where they differ. Field
lists are intentionally concrete so later-phase implementation has a
direct starting point, but names may be refined during implementation.

## 1. Design Notes

- The graph is stored relationally (see `ARCHITECTURE.md` §6/§8 for why).
- Every node and edge carries an **evidence classification** and a
  **verification status** — these are first-class columns, not metadata
  bolted on, because the product principle "evidence > AI assumptions"
  must be mechanically enforceable (e.g. "render documented/confirmed
  claims differently from inferred ones" has to be a `WHERE` clause, not a
  convention).
- `analysis_version` / `analyzer_version` / `schema_version` are tracked
  separately because they change independently: the analyzer's code can be
  upgraded without changing the stored schema shape, and the schema can
  evolve without necessarily meaning every prior analysis is invalid.

## 2. Enums

```
NodeType:
  repository | subsystem | capability | responsibility | module |
  algorithm |                                   -- conceptual
  directory | file | class | function | method | config | test  -- implementation

EdgeType:
  CONTAINS | IMPLEMENTS | CONTRIBUTES_TO | DEPENDS_ON | CALLS |
  CONFIGURES | TESTED_BY | RELATED_TO

EvidenceClassification:
  documented         -- explicitly stated in README/docstring/comment
  confirmed_by_code  -- structurally verifiable fact (call exists, import exists, test exists)
  inferred           -- LLM semantic judgment, not structurally guaranteed
  unknown            -- insufficient evidence to claim anything

VerificationStatus:
  unverified | auto_validated | contradicted | stale

AnalysisJobStatus:
  queued | ingesting | analyzing_structure | analyzing_docs |
  synthesizing | constructing_graph | validating | ready | failed
```

`EdgeType` meanings, fixed and non-overlapping:

| Edge | Meaning |
|---|---|
| `CONTAINS` | Structural/primary-hierarchy membership (A contains B as a direct child in the default tree) |
| `IMPLEMENTS` | An implementation node (file/class/function) realizes a conceptual node (subsystem/responsibility/algorithm) |
| `CONTRIBUTES_TO` | An implementation node partially supports a conceptual node without being its primary implementation (the "same file serves multiple responsibilities" case) |
| `DEPENDS_ON` | Structural dependency (import, config dependency) between nodes of any kind |
| `CALLS` | Static, best-effort function/method call edge |
| `CONFIGURES` | A config node affects the behavior of another node |
| `TESTED_BY` | A test node exercises another node |
| `RELATED_TO` | Non-structural, semantic relatedness (always `inferred`) |

## 3. Core Tables

### `repositories`
| Column | Type | Notes |
|---|---|---|
| `id` | uuid PK | |
| `url` | text | canonical GitHub URL |
| `owner`, `name` | text | |
| `default_branch` | text | |
| `reported_size_kb` | int | from GitHub API, used for pre-clone size gating |
| `created_at` | timestamptz | first import time |

### `analysis_runs`
| Column | Type | Notes |
|---|---|---|
| `id` | uuid PK | |
| `repository_id` | uuid FK | |
| `commit_sha` | text | exact commit analyzed |
| `analyzer_version` | text | code version of the analysis pipeline |
| `schema_version` | text | data-model version this run was written against |
| `status` | `AnalysisJobStatus` | |
| `stage_progress` | jsonb | per-stage status/timestamps, drives UI progress |
| `started_at`, `completed_at` | timestamptz | |
| `error` | text nullable | populated on `failed` |
| `is_current` | bool | exactly one run per repository is "current" for default queries; older runs retained for history/diff |

### `nodes`
| Column | Type | Notes |
|---|---|---|
| `id` | uuid PK | |
| `analysis_run_id` | uuid FK | every node belongs to exactly one run |
| `type` | `NodeType` | |
| `name` | text | human-readable |
| `purpose` | text nullable | one-paragraph "why this exists" |
| `responsibilities` | text[] | bullet list |
| `explanation` | text nullable | longer-form internal-workings explanation |
| `parent_id` | uuid FK nullable, self | primary hierarchy only — default tree rendering |
| `evidence_classification` | `EvidenceClassification` | classification of the *purpose/explanation claim*, not of structural existence |
| `verification_status` | `VerificationStatus` | |
| `confidence` | real nullable | 0..1, present for `inferred` claims |
| `metadata` | jsonb | type-specific extra fields (e.g. function signature, file language) |

Function/method nodes additionally populate structured sub-fields inside
`metadata`: `inputs`, `outputs`, `preconditions`, `decision_logic` (list of
{condition, significance}), `side_effects`, `edge_cases`,
`parent_contribution` — mirroring the function-explanation shape required
by the product brief, kept in `metadata` rather than new columns because
they apply only to a subset of node types.

### `edges`
| Column | Type | Notes |
|---|---|---|
| `id` | uuid PK | |
| `analysis_run_id` | uuid FK | |
| `src_node_id`, `dst_node_id` | uuid FK | |
| `type` | `EdgeType` | |
| `evidence_classification` | `EvidenceClassification` | |
| `confidence` | real nullable | |

### `source_references`
| Column | Type | Notes |
|---|---|---|
| `id` | uuid PK | |
| `node_id` | uuid FK | |
| `file_path` | text | relative to repo root |
| `symbol_name` | text nullable | |
| `start_line`, `end_line` | int | |
| `commit_sha` | text | denormalized from the run for fast staleness checks |

### `semantic_summaries`
Intermediate, cacheable per-file/per-cluster summaries used as LLM input
for higher-level synthesis — stored so re-synthesis doesn't require
re-summarization, and so a human can audit what evidence a higher-level
claim was built from.

| Column | Type | Notes |
|---|---|---|
| `id` | uuid PK | |
| `analysis_run_id` | uuid FK | |
| `scope_type` | text | `file` \| `cluster` \| `function` |
| `scope_key` | text | file path, cluster id, or function symbol id |
| `content_hash` | text | git blob SHA (file) or deterministic hash of member set (cluster) — cache key |
| `summary` | text | |
| `model` | text | which model/provider produced it, for cost/quality tracking |
| `prompt_version` | text | |

### `embeddings`
| Column | Type | Notes |
|---|---|---|
| `id` | uuid PK | |
| `node_id` or `semantic_summary_id` | uuid FK | one of the two |
| `embedding` | vector(n) | pgvector column, dimension per configured model |
| `model` | text | |

### `qa_interactions` (optional, for audit/evaluation — not required for core function)
| Column | Type | Notes |
|---|---|---|
| `id` | uuid PK | |
| `repository_id` | uuid FK | |
| `scope_node_id` | uuid FK nullable | null = whole-repo scope |
| `question` | text | |
| `answer` | text | |
| `sources` | jsonb | list of source_reference ids/snippets cited |
| `uncertainty_note` | text nullable | |
| `created_at` | timestamptz | |

### `analysis_jobs`
Durable work queue (see `ARCHITECTURE.md`/`TECH_STACK.md` — Postgres-backed,
no Redis for MVP).

| Column | Type | Notes |
|---|---|---|
| `id` | uuid PK | |
| `repository_id` | uuid FK | |
| `status` | `AnalysisJobStatus` | |
| `claimed_by` | text nullable | worker id, for crash recovery |
| `claimed_at` | timestamptz nullable | |
| `payload` | jsonb | request params (e.g. requested commit/branch) |

## 4. Evidence Classification — Applied Consistently

Evidence classification is not only a `nodes`/`edges` column; it governs
UI rendering and export content:

- `documented`: render with a "from documentation" badge; include the
  exact doc source line in `source_references` when derivable.
- `confirmed_by_code`: render with a "verified in code" badge; always
  backed by at least one `source_reference`.
- `inferred`: render with an explicit "AI-inferred" badge and, where
  available, the `confidence` value; never visually indistinguishable from
  `documented`/`confirmed_by_code`.
- `unknown`: render as "not enough evidence to determine this" rather than
  omitting the field silently — users should be able to tell "RepoMind
  doesn't know" apart from "RepoMind didn't ask."

## 5. Knowledge-Pack Format

A knowledge pack is a single archive (`.repomind.zip`) containing:

```
manifest.json
repository-summary.md
architecture.md
onboarding-guide.md
graph.json
symbols.json
semantic-summaries.json
source-references.json
```

### `manifest.json`
```json
{
  "schema_version": "1.0",
  "analyzer_version": "0.1.0",
  "repository": {
    "url": "https://github.com/owner/repo",
    "owner": "owner",
    "name": "repo"
  },
  "commit_sha": "…",
  "analysis_run_id": "…",
  "created_at": "2026-…",
  "node_count": 0,
  "edge_count": 0,
  "content_hash": "sha256 over the pack's other files, for tamper/consistency checking"
}
```

### `graph.json`
Full `nodes` + `edges` export (all columns from §3, minus internal worker
bookkeeping), self-contained — a knowledge pack must be explorable without
any database access.

### `symbols.json`
Raw static-analysis symbol table (per file: classes, functions, signatures,
docstrings, import list) — kept separate from `graph.json` so the
implementation-explorer (View B) can be rendered richly without parsing
the conceptual graph, and so future tooling can consume symbols without
the conceptual layer.

### `semantic-summaries.json`
Export of the `semantic_summaries` table for this run — the audit trail
behind the synthesized explanations.

### `source-references.json`
Export of `source_references` — kept as its own file (rather than only
nested inside `graph.json`) because tooling that only needs "where is this
in the source" (e.g. an IDE plugin) shouldn't need to parse the full graph.

### Human-readable `.md` files
`repository-summary.md`, `architecture.md`, `onboarding-guide.md` are
deterministically rendered from the graph (not independently regenerated
by an extra LLM call at export time) — same content as the UI's overview/
Q&A-suggested-reading, in portable form for consumption by other AI tools
or plain reading. "Deterministic rendering from stored data" is required
so re-exporting the same analysis run twice is byte-stable.

## 6. Export / Import Behavior

- **Export**: a request against a specific `analysis_run_id` (defaulting to
  the repository's current run) assembles the files above from the
  database and streams a zip. No new LLM calls at export time.
- **Import**: 
  1. Size/entry-count-capped, path-traversal-safe extraction (see
     `ARCHITECTURE.md` §10) into a temp location.
  2. `manifest.json` parsed and validated against a strict Pydantic model;
     `schema_version` checked against the set of versions this RepoMind
     instance can read. Unsupported versions are rejected with a clear
     message, not best-effort parsed.
  3. `content_hash` recomputed and compared to the manifest's claim;
     mismatch is a hard rejection (tamper/corruption signal).
  4. Remaining files parsed and validated against their own schemas;
     malformed content is rejected per-file with a specific error rather
     than aborting with a generic failure.
  5. On success, contents are loaded as a **new, read-only analysis run**
     scoped to a repository record keyed by the manifest's repository
     identity (created if not already present locally).
- **Offline exploration**: the overview, graph (View A/B structure), node
  detail, and evidence/source-reference *display* all work from the
  imported JSON alone. Only "show me the live source text / open in
  context" actions require the original source tree; if unavailable, the
  UI shows the recorded file path/line range as text with a visible
  "source unavailable locally" state rather than failing the whole view.
- **Staleness handling**: if the live repository (when reachable) reports a
  HEAD commit different from the pack's `commit_sha`, the UI marks the
  imported run's `verification_status` as `stale` at load time and
  surfaces this prominently; stale packs remain fully browsable — staleness
  is informational, not blocking.
- **Untrusted-import validation summary**: strict schema validation (no
  silently-accepted unknown fields in security-relevant structures),
  content-hash integrity check, capped extraction, and — critically — **no
  code execution path exists anywhere in import**, since the pack format
  is pure data (JSON/Markdown), not executable.
- **Future schema migrations**: `schema_version` is a simple major.minor
  string; the import path is designed to dispatch to a per-version
  migration function (`migrate_1_0_to_1_1`, etc.) once a second schema
  version exists. For the MVP, exactly one schema version exists, so no
  migration code is written prematurely — but the manifest field and the
  dispatch seam exist from the start so this isn't a breaking change later.
