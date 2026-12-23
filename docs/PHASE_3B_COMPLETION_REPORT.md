# Phase 3B Completion Report — Function-Level Semantic Understanding

Plan: `linked-puzzling-globe` (sections A–M). This report gives the
honest verdict required by that plan: **do not claim semantic
correctness has been guaranteed unless the evidence actually establishes
it.**

## Verdict: CONDITIONAL PASS

Everything Phase 3B specifies as *infrastructure, mechanics, and
verification logic* was built, tested, and confirmed working — against
both synthetic fixtures and a real third-party repository. The one piece
that could not be fully validated is explicitly called out below: this
environment has no usable real LLM provider, so the semantic *quality* of
real model-generated claims against `pypa/sampleproject` was not
demonstrated. That gap does not block the rest of the system from being
correct, but it means "the pipeline works" and "a real LLM's explanations
are reliably accurate" are different claims, and only the first is
backed by evidence here.

## What was built (sections A–J)

All items specified in sections A–J of the plan were implemented as
scoped, with no deviation requiring a rescope:

- **A.** Migration `0004_phase3b_function_semantics.py` — four new
  `claim_category` enum values, `verification_status` and
  `semantic_generation_job_status` enums, new columns on
  `semantic_explanation_claims`, new `semantic_generation_jobs` table.
  Confirmed applying cleanly on top of `0003` against both the
  disposable test Postgres and the live dev Postgres (`alembic current`
  → `0004 (head)`).
- **B/C.** `collect_function_context()` and `fetch_exact_commit()` — real
  source retrieval with the fast (on-disk workspace) and fallback
  (exact-commit re-fetch, SHA-verified) paths, never substituting a
  different commit's content.
- **D/E.** Deterministic checks (Layer 2) and skeptical LLM claim
  verification (Layer 3), each operating on real `FunctionContext` facts.
- **F.** Orchestration merge (Layer 4) in `generation.py` — combines
  Layers 2/3 per claim index, classification only ever held or
  downgraded, never upgraded; `llm_evidence_classification` preserves the
  model's original value whenever it's overridden.
- **G/H.** `semantic/jobs.py` job queue (enqueue dedupe/short-circuit,
  claim, reap) and `worker/runner.py::run_once()` fixed to drain both the
  ingestion and semantic-generation queues in a single call.
- **I.** `api/routes/semantic.py` — enqueue, poll, current-explanation,
  and history endpoints, registered in `main.py`.
- **J.** "Explain Function" button + AI Understanding panel in
  `SourceStructureExplorer.tsx`, shown only for function/method nodes.

## Section K — Tests

- **Backend:** `pytest backend/tests` — **262 passed, 1 skipped**, zero
  regressions against the pre-Phase-3B baseline. New coverage: unsupported
  claim, bad citation, contradictory claims, provider failure, malformed
  response, duplicate-request dedupe, regeneration/persistence,
  `run_once()` draining both queues in one call, and the full API surface
  (`test_api_semantic.py`). Every Layer-3 test queues two
  `MockLLMProvider` responses (generation + verification are separate
  `generate_structured()` calls). The one skipped test is the real-provider
  integration test under `tests/integration/`, gated by
  `REPOMIND_RUN_NETWORK_TESTS=1` the same way as
  `test_real_github_clone.py` — **not run** in this environment (see
  Limitations).
- **Frontend:** `npm run test` — **21 passed** across 2 files,
  `npm run typecheck` clean. `SourceStructureExplorer.test.tsx` covers:
  the button appearing only for function/method nodes, immediate-success
  rendering, polling a running job to a terminal status, job-level
  failure display, and request-failure fallback display.

## Section L — Real-repository validation against `pypa/sampleproject`

Target repository was already ingested in a prior session: repository
`7cbabd9f-bd45-4ad8-9c00-a518cf6625e9`, resolved commit
`621e4974ca25ce531773def586ba3ed8e736b3fc`, analysis job
`d96299e2-5d01-4538-889b-39b22b894773` (`status: ready`), workspace still
on disk inside the worker container.

### Environment constraint and resulting approach

This sandbox has **no Ollama installation/service** and **no
`REPOMIND_ANTHROPIC_API_KEY` configured** — `REPOMIND_LLM_PROVIDER=ollama`
points at `http://ollama:11434`, which does not exist as a Compose
service. The only LLM credential present in the session is this
session's own `ANTHROPIC_AUTH_TOKEN`/`ANTHROPIC_BASE_URL` — a
Qualcomm-internal Claude Code gateway, not confirmed compatible with
RepoMind's `ClaudeProvider` auth scheme and not intended for RepoMind's
app-level calls. Rather than repurpose it, I asked how to proceed and was
explicitly instructed: **validate the real pipeline mechanics end-to-end,
and where real LLM content is unavailable, use the mock provider to
validate pipeline wiring only — honestly documenting the real-LLM gap as
a CONDITIONAL PASS rather than a fabricated full pass.** This section
reports exactly that, split into what was validated with real
infrastructure and what was validated with scripted content.

### L1 — Real pipeline mechanics (real ingestion, real API, real queue, real failure handling)

The live `repo_mind-api`/`repo_mind-worker` containers were rebuilt and
recreated to pick up current Phase 3B code (they had gone stale — Compose
bakes code into the image at build time, it isn't live-mounted), which
also applied migration `0004` to the live dev Postgres as a side effect
of the `api` container's startup command.

Three real `POST /api/v1/nodes/{id}/explanations` requests were made
against the live API for the three target functions:

| Function | File | Lines | Node ID |
|---|---|---|---|
| `add_one` | `src/sample/simple.py` | 1–2 | `35229fc1-9aa9-4996-88ac-2de96961e9b6` |
| `build_and_check_dists` | `noxfile.py` | 33–40 | `590150a6-4e04-487e-86a9-a69207827bdc` |
| `tests` | `noxfile.py` | 44–53 | `66c5a9ea-893c-4ffe-900d-8f46aa4e5963` |

All three enqueued, were claimed by the real worker loop, and reached
`SemanticGenerationJob.status = "succeeded"` — but each resulting
`SemanticExplanation` row had `validation_status: "provider_error"` and
`is_current: false`, because Ollama is genuinely unreachable
(`Could not reach Ollama at http://ollama:11434: [Errno -2] Name or
service not known`), confirmed via `GET .../explanations` (history
endpoint) and `docker compose logs worker` (`LLM call failed` ×2 →
`retries exhausted` → `Semantic explanation generation failed: provider
error` → `Semantic explanation generated` i.e. persisted anyway).

This is not a bug — it is a real, live confirmation of the plan's
explicit requirement that **"provider/LLM failures must be handled
gracefully and must never block persistence of the underlying
explanation."** `GET .../explanation` (current-only) correctly 404s for
all three nodes, while `GET .../explanations` (history) correctly shows
the failed rows with their real error. Job-queue dedupe, worker claiming,
and API read paths all operated correctly against this real repository
with zero scripted/mocked components in this part of the test.

### L2 — Verification-layer correctness against real AST facts (mock-provider content, per the approved approach)

Because no real model output was obtainable, a one-off script
(`/tmp/phase3b_validation.py`, not part of the repository — scratch) was
run inside the live `worker` container. It called the real
`collect_function_context()` and `generate_explanation()` functions
directly — the actual production code paths, not reimplementations —
against the three real nodes above, with **hand-authored draft and
verification JSON standing in for the LLM's response** (via a minimal
inline `LLMProvider` subclass, since `tests/` is excluded from the Docker
image). Each function's script included one deliberately wrong, plausible
claim to test whether the real Layers 2–4 would catch it:

| Function | Deliberately wrong claim | Result |
|---|---|---|
| `add_one` | "Raises a `TypeError` if `number` is not numeric" (no such raise exists) | `confirmed_by_code` → **`inferred`**, `verification_status: contradicted`. Notes: *"claim describes error handling but no raise/try statement was found in this function"* (Layer 2) + *"no raise statement anywhere in this function"* (Layer 3). |
| `build_and_check_dists` | "Calls the `lint` function before building" (no such call exists) | `confirmed_by_code` → **`inferred`**, `verification_status: contradicted`. Notes: *"claim quotes ['lint'] but it is not among this function's known callers/callees/parent class"* (Layer 2). |
| `tests` | "Contains an `if` check... that selects which Python version to test against" (actually driven by the `@nox.session(python=[...])` decorator, not an in-body conditional) | `confirmed_by_code` → **`inferred`**, `verification_status: contradicted`. Notes: *"claim describes a condition but no if/while/try/match statement was found in this function"* (Layer 2) + *"no if/while/try/match inside this function; multi-version comes from the @nox.session(python=[...]) decorator"* (Layer 3). |

The one deliberately-**correct** claim tested — `tests` genuinely calls
`build_and_check_dists(session)` — correctly stayed at
`confirmed_by_code` / `verification_status: auto_validated`, with Layer 2
and Layer 3 notes both confirming the known call edge. All other
(correct) `purpose`/`behavior` claims across all three functions likewise
stayed at their original classification with `auto_validated` status.

**Result: every deliberately-wrong claim was caught and downgraded;
every correct claim passed through unchanged.** This confirms Layers 2–4
work correctly against real, third-party AST facts and source — not just
the synthetic fixtures in the unit-test suite.

**What this does *not* demonstrate:** whether a *real* LLM, prompted
cold, would have produced claims this clean (or this wrong) in the first
place, whether its own verification pass (Layer 3) would phrase/catch
things the same way, or any real token cost/latency/retry behavior. The
"LLM responses" here were hand-written specifically to exercise the
downgrade path — they are a test of the verification *machinery*, not an
evaluation of real model output.

## Known limitations (honest, not glossed over)

- **No real-LLM semantic-quality validation was performed.** This is the
  basis for the CONDITIONAL PASS rather than a full PASS. Re-running
  section L against a real Ollama or Claude-compatible endpoint, with the
  model generating its own claims from scratch (not hand-scripted), is
  the natural follow-up once a real provider is available in this
  environment.
- Layers 2 and 3 are bounded heuristics over AST facts and one skeptical
  LLM pass — not a formal proof of semantic correctness. A claim
  surviving all four layers is better-evidenced than an unverified one,
  not guaranteed correct.
- The real-provider integration test under `tests/integration/`
  (gated by `REPOMIND_RUN_NETWORK_TESTS=1`) exists but was not run here,
  for the same reason as above.
- Exact-commit refetch (`fetch_exact_commit`) depends on the remote still
  exposing that SHA; if an upstream remote rewrites history after a job's
  workspace is cleaned up, generation fails explicitly rather than
  substituting different content — this is by design, but it is a real
  availability constraint worth knowing about.

## Section M — Documentation

- `README.md`: added a "What Phase 3B Actually Does" section, updated the
  API endpoint table, Known Limitations, Tests Executed, and Roadmap
  sections to reflect what was actually built and verified (not what was
  planned).
- `docs/DEVELOPMENT_PLAN.md`: added a status note documenting that Phase
  3 was split into 3A (infrastructure) + 3B (function-level
  understanding, done) during execution, and that the *rest* of the
  original Phase 3 scope (per-file summarization, clustering,
  documentation-based hypotheses, subsystem reconciliation) remains
  unbuilt and unapproved.

## Next step

Per the governing plan's explicit instruction: **do not proceed to Phase
3C (or any file/subsystem/repo-level synthesis work) without separate,
explicit approval.** This report is that checkpoint.
