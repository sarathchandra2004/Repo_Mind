# Phase 3B — Final Acceptance Report

Scope: complete the remaining Phase 3B acceptance requirements (database-safety
hardening, backup verification, real-Ollama validation of the three target
functions, four-layer verification evidence, API/DB verification, frontend
verification, regression testing) and record an honest final verdict.
**Phase 3C was not started. Nothing was committed or pushed. No production
data was deleted.**

## 1. Database safety verification

Root cause (full detail in `docs/DATABASE_DATA_LOSS_INVESTIGATION_REPORT.md`):
`backend/tests/conftest.py` used to read its target database via
`os.environ.setdefault("REPOMIND_DATABASE_URL", ...)`. Because the `api`/
`worker` containers always have `REPOMIND_DATABASE_URL` pre-set to
production, `setdefault` silently deferred to it, and the test suite's
session-scoped `engine` fixture ran `DROP SCHEMA public CASCADE` against the
live production database.

Fixes implemented and verified this round:

1. Tests now read a **distinctly named** `REPOMIND_TEST_DATABASE_URL` and
   unconditionally force `REPOMIND_DATABASE_URL` from it
   (`backend/tests/conftest.py`), so the test process can never inherit an
   ambient production value regardless of where pytest is invoked from.
2. `_refuse_if_not_a_disposable_test_database()` is defense-in-depth on top
   of (1): it rejects the production Compose host names (`db`,
   `repo_mind-db-1`, `repo_mind_db_1`), the production published port
   (`5432`), and any database name not ending in `_test`.
3. New regression suite `backend/tests/test_database_safety.py` (10 tests):
   parametrized rejection of 5 production-shaped URLs, parametrized
   acceptance of 2 disposable-test URLs, direct assertions on the unsafe
   host/port constants, and a subprocess-based test that reproduces the
   exact original failure mode (environment pre-set to the production URL
   before `conftest.py` is imported) and proves it is now overridden.
4. `README.md` "Running Tests" updated to document the new variable, the
   stronger guard, and dedicated test-only credentials
   (`repomind_test`/`repomind_test`) going forward.

Verified: full backend suite run from the host `.venv` (never inside a
container) against the disposable `repomind-test-db`
(`localhost:55432/repomind_test`) — **313 passed, 1 skipped** (see §12).
Production row counts were re-checked before and after every test run in
this session and never changed as a result of testing.

## 2. Backup verification

Two backups now exist, stored outside the Docker volume, in the project's
(gitignored) `backups/` directory:

| file | taken | size | sha256 |
|---|---|---|---|
| `repomind_production_backup_20261222_160925.dump` | before this round's re-ingestion (near-empty DB) | 37,086 bytes | `2d58c8b13890c6256948f3268719a645b004c4a59e15d7bfdee84c2d20670db0` |
| `repomind_production_backup_20261222_110502.dump` | after real ingestion + real explanations (current) | 52,386 bytes | `78d1fc3ebb1612beeec871e2e4b6015b1768503e1726de2026f3d73ee910bb4f` |

**Backup command:**
```
docker compose exec -T db pg_dump -U repomind -d repomind -Fc > backups/repomind_production_backup_<UTC timestamp>.dump
```

**Restore command** (into a disposable database, never over production):
```
docker compose exec -T db pg_restore -U repomind -d <disposable_db> --no-owner --no-privileges < backups/<file>.dump
```

**Integrity verification performed:** `pg_restore --list` against the newer
backup confirms a valid custom-format archive (94 TOC entries, Postgres
16.16, gzip-compressed) without restoring anything. A full restoration test
was additionally performed earlier this session into a throwaway database
(`repomind_backup_verify`) inside the disposable test container, confirmed
row-count/schema-version match, then dropped — production itself was never
touched by that verification.

**Recovery limitations:** these are point-in-time snapshots, not continuous
replication — any write made after the latest dump is not covered. No backup
automation/schedule exists yet; this remains a manual step. Restoring over
the live `repo_mind-db-1` database was intentionally never exercised (that
would itself be the destructive action these backups exist to protect
against) — restoration was only validated against a disposable target.

## 3. Ollama connectivity

- `repo_mind-ollama-1` (`ollama/ollama:latest`) running and healthy.
- `llama3.1:8b` installed (pre-existing; no new model was pulled).
- Backend/worker reach it via `REPOMIND_OLLAMA_BASE_URL=http://ollama:11434`
  on the Compose network; confirmed with a direct `/api/generate` POST from
  inside `repo_mind-api-1` returning `{'response': 'Pong', ...}` in ~0.3s.
- Worker's actual provider config, confirmed from its live environment:
  `REPOMIND_LLM_PROVIDER=ollama`, `REPOMIND_LLM_MODEL=llama3.1:8b`.
- Model storage is a host bind-mount
  (`/local/mnt/workspace/ychandra/ollama-models` → `/root/.ollama`), not an
  ephemeral volume.
- No Claude Code session credentials were used for any of this; no
  unnecessary models were downloaded.

## 4. Repository ingestion results

Re-ingested `https://github.com/pypa/sampleproject` through the real
ingestion API (`POST /api/v1/repositories`) and the real worker — no
mocking, no fabricated rows.

**Blocker encountered and resolved:** the unauthenticated GitHub REST API
limit (60 req/hr) for this host's shared egress IP (`202.46.23.22`) was
exhausted multiple times during this session, including contention from
traffic clearly outside this project's control (the `/rate_limit` endpoint
and the real request's rate-limit response headers disagreed by over 40
minutes within seconds of each other — evidence of other tenants sharing the
IP). No `REPOMIND_GITHUB_TOKEN` was configured and none was added, per "do
not use unauthorized credentials." Several ingestion attempts failed with
`repository_unavailable` / 403 during this window; these are the `failed`
rows visible in `analysis_jobs` below. A later attempt succeeded once the
shared IP had quota available again — this was a real, unmodified retry
against the real GitHub API, not a bypass.

A pre-existing, orphaned local git checkout of `pypa/sampleproject` was
found on disk (`/data/workspaces/d96299e2-...`, commit
`621e4974ca25ce531773def586ba3ed8e736b3fc`, clean working tree, correct
`origin` remote) left over from before the database loss. It was **not**
used to fabricate a result: the application has no supported path to attach
an existing on-disk checkout to a new `Repository`/`AnalysisJob` record, and
doing so by hand-writing database rows would have bypassed the app's actual
source-integrity path (GitHub metadata fetch → clone → resolved-HEAD
verification). It is noted here only as an honest finding, not as evidence
used in this acceptance test.

**Successful, real ingestion** (`AnalysisJob bf28f5b3-c34d-4b8c-969e-257ce984bd8f`,
status `ready`):
- `resolved_commit_sha`: `621e4974ca25ce531773def586ba3ed8e736b3fc` (matches
  the independently-inspected local clone's HEAD exactly).
- `default_branch`: `main`, `reported_size_kb`: 133.
- Stage progression recorded: `ingesting:started` → `ingesting:fetching_metadata`
  → `ingesting:cloning` → `ingesting:completed` → `analyzing_structure:started`
  → `analyzing_structure:completed`.
- Persisted: 48 nodes, 100 edges, 92 structural facts (these totals include
  rows from the repeated ingestion attempts made during this session's own
  rate-limit retries — each attempt creates its own `AnalysisJob`-scoped node
  set; the retrieval API correctly scopes all reads to only the latest
  `AnalysisJob`, verified in §10).
- Repository/analysis-detail API (`GET /api/v1/repositories/{id}`) and the
  node-listing API both confirmed to return exactly one instance of each
  target function, scoped to the current job.

## 5. Real explanation results

All three generation requests were submitted through the real API
(`POST /api/v1/nodes/{id}/explanations`) against the real worker, with
`REPOMIND_LLM_PROVIDER=ollama` / `llama3.1:8b` — no mock provider was used
for this acceptance test.

| function | file | result |
|---|---|---|
| `build_and_check_dists` | `noxfile.py:33-40` | **Succeeded** — valid, current, retrievable |
| `tests` | `noxfile.py:44-53` | **Succeeded** — valid, current, retrievable |
| `add_one` | `src/sample/simple.py:1-2` | **Failed validation** (see below) — persisted, auditable, never current |

**`add_one` failure detail:** the model's "behavior" claim cited
`"number + 1"` as a `symbol` — an expression, not a name present in the
node's `valid_symbols` list. The system prompt (`app/services/semantic/prompt.py`)
already explicitly instructs the model, using this exact example, to omit
`symbol` entirely when citing an expression rather than inventing one.
Layer 1's structural validator (`validation.py`) correctly rejected the
claim and, with it, the whole draft (`rejected_source_reference`). Retried
twice more (once with `force=true`, once more after an unrelated worker
rebuild) — the Ollama provider runs at `temperature=0.0`, so the failure
reproduced identically both times, byte-for-byte. This is a genuine,
reproducible limitation of this specific local model's instruction-following
on trivial one-line functions, not a Phase 3B defect — see §9 for discussion.
The rejected explanation remains persisted and auditable but is correctly
never current and never retrievable via `GET .../explanation` (confirmed:
404).

## 6. Citation validation results (Layer 1)

Both successful explanations passed Layer 1 for every claim: all
`evidence_references` resolve to real symbols/line ranges the node actually
exposed (`validation_status: "valid"`, `validation_errors: []`). The
`add_one` draft is the counter-example proving Layer 1 actually rejects
non-compliant citations rather than passing everything through (§5).

## 7. AST verification results (Layer 2 — deterministic checks)

Real, observed Layer 2 outcomes on the two successful explanations:

- `build_and_check_dists`'s `input` claim ("takes a 'session' object") →
  `passed`, note: `references known parameter(s): ['session']`.
- `tests`'s `relationship` claim naming `build_and_check_dists` → `passed`,
  note: `function has recorded callers/callees/parent class`.
- `tests`'s original `error_handling` claim ("does not explicitly handle any
  exceptions") was **incorrectly** flagged `contradicted` by the Layer 2
  rule before a fix applied this session (see §14) — it has since been
  fixed and covered by a new regression test; see §14 for full detail.

This confirms Layer 2 genuinely executed (not skipped) and materially
affected the final claim set, both before and after the fix.

## 8. Semantic review results (Layer 3 — skeptical LLM verification)

Real, observed Layer 3 (`claim_verification.py`) outcomes, each note
prefixed `"layer3:"` confirming the skeptical-review call actually ran as a
second, separate `generate_structured()` invocation against Ollama:

- Confirmed several claims as accurate against the actual source, e.g.
  `tests`: *"The source code runs the 'py.test' command with the specified
  arguments with session.run(\"py.test\", \"tests/\", *session.posargs)"*.
- Correctly **contradicted** a real inaccuracy: `build_and_check_dists`'s
  claim that it "Installs the 'build' and 'check-manifest' packages" was
  flagged because the source installs `'check-manifest >= 0.42'`, not a
  bare `'check-manifest'` — a defensible, if strict, catch.
- Also produced one **false-positive contradiction**: it flagged
  `build_and_check_dists`'s claim "called by the 'tests' module" as
  backwards, even though `tests()` genuinely calls `build_and_check_dists()`
  directly at `noxfile.py:46` — the claim was correct; Layer 3's own
  reasoning was wrong here. See §9 for the quality-evaluation discussion;
  this is a known, documented limitation (Layer 3 is a heuristic, not
  proof) rather than a code defect, and the system's conservative design
  means this only downgrades confidence, it never discards the claim or
  its citation.

## 9. Final claim classifications (Layer 4 — conservative merge)

Observed, real downgrades (never upgrades) performed by the merge logic in
`generation.py`:

- `build_and_check_dists`: the "installs check-manifest" claim went
  `confirmed_by_code` (as generated) → **`inferred`** (final), with
  `llm_evidence_classification: "confirmed_by_code"` retained so the
  original value is still visible, and `verification_status: "contradicted"`.
- `build_and_check_dists`: the "called by tests" relationship claim,
  likewise `confirmed_by_code` → **`inferred`**.
- `tests` (pre-fix run): the error-handling claim, originally `inferred` →
  **`unknown`** due to the Layer 2 bug described in §14 (now fixed).

No claim was ever auto-upgraded in either direction; every downgrade kept
the original LLM classification visible via `llm_evidence_classification`
and recorded a human-readable reason in `verification_notes`.

## 10. Explanation retrieval results

- `GET /api/v1/nodes/{build_and_check_dists}/explanation` → 200, full claim
  set with verification fields, `is_current: true`.
- `GET /api/v1/nodes/{tests}/explanation` → 200, likewise current and valid.
- `GET /api/v1/nodes/{add_one}/explanation` → **404**, correctly: no valid
  current explanation exists for this node. Confirms "a job must not be
  marked SUCCEEDED unless a validated, retrievable explanation exists."
- `GET /api/v1/nodes/{tests}/explanations` (history) → `total: 2`, one
  `is_current: true` (the post-fix regeneration) and one
  `is_current: false` (the earlier, pre-fix, still-valid generation that was
  superseded) — proving regeneration history is retained, not overwritten.
- `GET /api/v1/nodes/{add_one}/explanations` (history) → `total: 2`, both
  `is_current: false`, both `validation_status: rejected_source_reference` —
  proving rejected explanations remain auditable without ever becoming
  current, exactly as required.
- Job records (`GET .../explanations/jobs/{id}`) retain full
  `requested_commit_sha`, `started_at`/`completed_at`, and (on failure)
  `error_code`/`error_message` — all job state is inspectable, not just
  final pass/fail.

## 11. Frontend verification

**Browser automation was not available in this environment** — no
browser-automation tool was present, so the 10-step "Explain Function" UI
flow was **not executed in an actual browser**, and this is reported as
pending rather than claimed as done.

What was actually verified instead:
- `frontend/src/api/client.ts` calls the exact same real endpoints exercised
  manually above (`POST .../explanations`, `GET .../explanations/jobs/{id}`,
  `GET .../explanation`) — confirmed by direct source inspection.
- The frontend's own nginx container (`repo_mind-frontend-1`, port 5173) was
  hit directly: `GET http://localhost:5173/` → 200, and
  `GET http://localhost:5173/api/v1/repositories` → 200 with the real
  repository row proxied through to the real backend — confirming the
  frontend→backend wiring is live end-to-end, not just unit-tested in
  isolation.
- `npm run test -- --run`: **22 passed** (`RepositoryList.test.tsx`: 5,
  `SourceStructureExplorer.test.tsx`: 17).
- `npm run typecheck`: clean (exit 0). `npm run lint`: clean (exit 0).
  `npm run build`: production build succeeded (161.41 kB JS, 10.40 kB CSS
  bundle, built in 813ms).

**Remaining gap:** actual clicking-through of "Explain Function" in a real
browser was not performed. This is the one acceptance item left incomplete,
purely due to tooling availability in this environment, not a defect.

## 12. Automated test results

- Backend: **313 passed, 1 skipped** (full suite, run from the host
  `.venv` against the disposable `repomind-test-db` — never inside a
  container, per the hardened safety guard in §1). This includes the Phase
  1/2/3A/3B suites, the citation-fix regression tests, the new database-
  safety regression tests (§1), and the new error-handling regression test
  (§14).
- Frontend: `npm run test` 22 passed, `npm run typecheck` clean, `npm run
  lint` clean, `npm run build` succeeded (§11).
- `docker compose config --quiet` → valid. `docker compose ps` → all 5
  services (`api`, `db`, `frontend`, `ollama`, `worker`) healthy/up.
- Production row counts were re-checked immediately before and after this
  entire regression pass and were unchanged by it (they changed only as a
  direct, intended result of the real ingestion/generation work in §4-§5).

## 13. Remaining limitations

- `add_one` has no passing, current, retrievable explanation — Layer 1
  correctly and reproducibly rejects the only draft this model/temperature
  combination produces for it (§5, §9).
- No browser-level verification of the frontend "Explain Function" flow was
  performed (§11) — tooling limitation, not a defect.
- Backup/recovery is manual and point-in-time only; no automated backup
  schedule exists (§2).
- Three orphaned anonymous Docker volumes (~46 MB each, confirmed empty)
  remain on disk from before this session, per the prior investigation
  report — not removed here, as removal is a volume-deletion action outside
  this task's scope.
- The shared host egress IP's GitHub rate limit is contended by traffic
  outside this project's control, so ingestion timing is not fully
  reproducible on demand (§4).

## 14. Bugs discovered and fixed

**Layer 2 `error_handling` check had an affirmative/negative asymmetry bug**
(`backend/app/services/semantic/deterministic_checks.py::_check_error_handling`).
The rule contradicted *any* `error_handling`-category claim when no
`raise`/`try` fact existed — including claims that correctly *deny* error
handling (e.g. the real, observed claim *"This function does not explicitly
handle any exceptions"* for `tests`, which has no `try`/`raise` and so is
actually true). This caused a real, observed incorrect downgrade
(`inferred` → `unknown`) in production data generated during this
acceptance run.

**Fix:** added a narrow, explainable negation check (`_NO_ERROR_HANDLING_PATTERN`,
matching phrases like "does not", "doesn't", "without", "no explicit") — if
a claim's text denies error handling and no error fact exists, it now
`passes` instead of being `contradicted`. Claims that *assert* handling
exists (no negation marker) are still correctly contradicted when no
raise/try fact is present, preserving the rule's original intent.

**Regression test added:**
`test_error_handling_claim_passes_when_it_correctly_denies_handling` in
`backend/tests/test_semantic_deterministic_checks.py`, using the exact real
claim text that exposed the bug. Full suite re-run after the fix: 313
passed (up from 312), 1 skipped — zero regressions. The fix was deployed to
the live `worker`/`api` containers (rebuilt via `docker compose build`) and
confirmed via a real regeneration of the `tests` explanation afterward.

No other Phase 3B defects were found. The `add_one` citation rejection (§5,
§9) and the Layer-3 false-positive contradiction (§8) are real model
behaviors correctly handled by the existing validation design, not code
defects — they were not "fixed" because doing so would mean weakening
evidence validation to force a pass, which the task explicitly disallows.

## 15. Final Phase 3B verdict: **CONDITIONAL PASS**

The full four-layer pipeline was demonstrated end-to-end against real
ingestion and real Ollama inference, with real, auditable, API-retrievable
results for 2 of the 3 target functions, correct non-current handling of
the 1 that failed, a genuine bug found and fixed from real model output,
and zero regressions across 313 backend tests. This is not a full PASS
because:

1. `add_one` has no passing, retrievable explanation — a real, reproducible
   gap, not fabricated or hidden (§5).
2. Frontend browser-level verification of "Explain Function" was not
   performed, due to tooling availability, not a defect (§11).

Everything else required for full acceptance — database safety (hardened
and regression-tested), backup/recovery (verified, including a real
restoration test), Ollama connectivity (verified with a real inference
call), real repository ingestion (verified against the real GitHub API),
real LLM-generated explanations passing all four verification layers for 2
of 3 target functions (verified structurally, deterministically,
semantically, and via conservative merge), explanation persistence and
retrieval (verified via real API calls, including correct 404/auditability
behavior for the rejected case), and regression testing (backend + frontend,
all green) — is complete and verified with real evidence, not fabricated.
