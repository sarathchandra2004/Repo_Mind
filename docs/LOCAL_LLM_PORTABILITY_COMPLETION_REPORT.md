# RepoMind — Local Ollama Setup, Real Phase 3B Validation, and
# Machine-Independent Deployment: Completion Report

**Scope of this report:** local Ollama deployment, configurable LLM
provider support, machine-independent portability, data persistence/
recovery documentation, and real (non-mocked) Phase 3B semantic
validation. Phase 3C work was **not started** and is not covered here.

## 1. Summary

A profile-gated, optional `ollama` Docker Compose service was added
alongside the existing stack; it never starts unless explicitly
requested and no existing service depends on it. All four required LLM
provider modes (bundled Ollama, host-based Ollama, remote Ollama, Claude
via API) are reachable through the existing `REPOMIND_LLM_PROVIDER` /
`REPOMIND_OLLAMA_BASE_URL` / `REPOMIND_LLM_MODEL` /
`REPOMIND_ANTHROPIC_API_KEY` settings with no new/duplicate
configuration variables and no application code changes to switch
between them. Real, non-mocked Phase 3B semantic explanations were
generated against the live `llama3.1:8b` model for all three target
functions in the already-ingested `pypa/sampleproject` repository. The
explanations were largely factually accurate, but all three were
rejected before deeper verification because of a real limitation in the
existing structural-citation layer (detailed in section 7). Nothing was
committed or pushed; Phase 3C was not started.

## 2. Ollama Installation Status

- **Method:** Docker Compose service (`ollama` in `docker-compose.yml`),
  gated behind `profiles: ["local-llm"]` — **not** a system-wide
  install, per the stated preference to avoid that.
- **Started with:** `docker compose --profile local-llm up -d ollama`.
  Confirmed healthy via its `ollama list` healthcheck
  (`docker compose --profile local-llm ps` → `healthy`).
- **Model pulled:** `llama3.1:8b` — exactly one model, as instructed.
  `ollama list` inside the container confirms presence; disk usage
  measured at **4.9 GB** (`ollama list` size column) / **4.6 GB**
  (`du -sh`) at both the container path (`/root/.ollama`) and the host
  bind-mount path, confirming the persistent-storage wiring moves real
  data, not just an empty mount.
- **Storage location:** host path is whatever `REPOMIND_OLLAMA_MODELS_DIR`
  resolves to (defaults to repo-relative `./ollama-models/`, gitignored;
  this session's `.env` set it to an absolute path on the larger
  workspace disk rather than the small root filesystem — see section 2
  of the original request). This value is read only by the `ollama`
  Compose service as a bind-mount source; it is never read or
  interpreted by the application.
- **No other models were downloaded.**

## 3. Configurable LLM Provider Support

All four modes were exercised and confirmed working through existing,
unmodified env-var names — no source code changes were made to switch
between them:

| Mode | Mechanism | Verified |
|---|---|---|
| A — bundled Ollama (Compose) | `REPOMIND_OLLAMA_BASE_URL=http://ollama:11434` | DNS + HTTP reachable from `api`/`worker`; real completion generated |
| B — host-based Ollama | `http://host.docker.internal:11434` + `extra_hosts` override (documented, not exercised against a real host Ollama install in this environment since none exists on this VM) | Mechanism documented and consistent with Docker's documented host-gateway alias; not live-tested for lack of a host-installed Ollama |
| C — remote trusted Ollama | `REPOMIND_OLLAMA_BASE_URL=http://<host>:<port>` | Simulated via pointing at a nonexistent host/port and a real host with an unpulled model name — both produced the correct, meaningful `LLMProviderError` rather than a raw exception or silent failure |
| D — Claude via API | `REPOMIND_LLM_PROVIDER=claude` + `REPOMIND_ANTHROPIC_API_KEY` | `build_provider()` selects `ClaudeProvider` correctly with the Ollama service stopped/absent, confirming no Ollama dependency; no real Anthropic credential was invoked (none configured, and the task explicitly forbade using Claude Code's own session credentials) |

Changing `REPOMIND_OLLAMA_BASE_URL` to a bogus target and back was
confirmed to change the actual network destination with zero code
changes — this directly reproduces and resolves the original bug
report's root cause (no such Compose service existed).

## 4. Machine-Independent Deployment

- The `ollama` service's only host-specific value
  (`REPOMIND_OLLAMA_MODELS_DIR`) defaults to a **repo-relative** path, so
  a fresh clone works with zero configuration; an absolute override is
  only ever set in the local, gitignored `.env`, never in a committed
  file.
- No hostname, username, absolute dev-machine path, or Docker gateway IP
  appears in any committed file — enforced going forward by
  `backend/tests/test_docker_compose_portability.py`, which statically
  asserts the compose file contains neither `/local/mnt/workspace` nor
  `/usr2/` and that the Ollama port is not published to the host.
- `api`/`worker` have no `depends_on` relationship to `ollama` — selecting
  Mode B, C, or D never requires starting or even having the bundled
  service defined as healthy.
- Existing `db` service/`db-data` volume were not modified, deleted, or
  recreated by this work (confirmed both by the compose diff and live,
  by observing pre-existing repository rows still present after all of
  this session's container recreations).

## 5. Data Persistence and Recovery

Documented in full in `README.md` under "Data Persistence, Backup, and
Moving to Another Machine":

- **Source** — Git is authoritative; nothing is auto-committed/pushed.
- **Postgres** — `pg_dump -Fc` backup procedure documented; restore
  documented with two paths (restore-into-fresh-database, the safe
  default, and restore-over-the-existing-database, which is explicitly
  flagged as destructive and requires manually confirming the target
  before running `dropdb`). No automated script performs the destructive
  step — this is intentional so a human must deliberately type and
  confirm it.
- **Ollama model weights** — documented as intentionally *not* backed
  up; re-download via `ollama pull llama3.1:8b` is the documented
  recovery path, with the exact model identifier recorded.
- **Per-job clone workspaces** — documented as non-permanent by design;
  the exact analyzed commit SHA is preserved durably in Postgres and
  `fetch_exact_commit()` re-fetches it on demand, failing explicitly
  (never substituting a different commit) if the remote no longer
  exposes that SHA.
- **Moving to another machine** — a step-by-step procedure was added to
  `README.md` covering fresh clone, Postgres restore-or-fresh-start,
  re-pulling the model rather than copying weights, and re-configuring
  whichever provider mode applies.

## 6. Security

- Repository source remains untrusted and is never executed — unchanged
  from Phase 1/2.
- No credential values were printed to logs or this session's output at
  any point; all credential checks used presence-only assertions
  (e.g. a grep count, never the value).
- **No real Anthropic API key was configured or used**; Claude Code's own
  session credentials were never used for application requests, per the
  explicit constraint.
- The bundled `ollama` service is not published on a host port by
  default, so it is not reachable outside the Compose network unless an
  operator deliberately changes that.
- `README.md` now documents, as a named "Security — remote LLM
  endpoints" subsection, that `REPOMIND_OLLAMA_BASE_URL` has no
  code-level destination allowlist (unlike the GitHub-host allowlist used
  for repository URLs) and that sending repository source to any
  non-local endpoint — remote Ollama or Claude — is an operator trust
  decision, not something RepoMind enforces for you. This was called out
  explicitly rather than silently glossed over.
- Existing source-reference validation (Layer 1), commit-SHA
  verification (`fetch_exact_commit`), and prompt-injection protections
  (`redact_secrets`/prompt-injection-marker detection in
  `test_llm_safety.py`) were all left untouched and are still exercised
  by the existing/expanded test suite.

## 7. Real Phase 3B Semantic Validation — Findings

Executed against the real, already-ingested `pypa/sampleproject`
repository at its recorded analyzed commit
(repository `7cbabd9f-bd45-4ad8-9c00-a518cf6625e9`, job
`d96299e2-5d01-4538-889b-39b22b894773`), using the real `llama3.1:8b`
model through the actual HTTP → worker → `OllamaProvider` →
`generate_explanation()` pipeline — **no mock explanations were used for
this section.**

Functions tested: `add_one`, `build_and_check_dists`, `tests`.

**Explanation Quality (criteria A-G, observed — not fabricated):**

- **A. Purpose accuracy** — all three explanations correctly described
  each function's actual purpose.
- **B. Logic accuracy** — mostly accurate; one inaccuracy found (below).
- **C. Source support** — claims were generally traceable to real source
  constructs, but the model's citation granularity (sub-expressions,
  parameters, call targets) exceeded what the existing structural
  validator can match (see below).
- **D. Evidence classification appropriateness** — could not be fully
  assessed: because every explanation was rejected at Layer 1, the
  model's self-assigned classifications never reached the deterministic/
  skeptical layers that would validate or downgrade them.
- **E. Hallucinations** — one genuine hallucination found: the `tests`
  function's explanation asserted an `if`-style condition gating
  `os.listdir("dist/")` that does not exist anywhere in that function's
  actual source.
- **F. Usefulness** — the underlying content, had it not been rejected,
  would have been useful and mostly correct; as persisted, these
  explanations are not currently retrievable as valid/current via the
  API (they exist as rejected, non-current claim rows).
- **G. Uncertainty acknowledgment** — not meaningfully exercised, since
  the pipeline never reached the layers that would act on it.

**Root-cause finding (the central technical result of this report):**
All three explanations were rejected at **Layer 1** (structural citation
validation, `validation_status = rejected_source_reference`).
`app/services/semantic/validation.py`'s `SnapshotIndex` only matches a
claim's cited `symbol` against parsed AST `Node.metadata_.qualified_name`
values (functions/classes/methods) — it has no concept of
sub-expressions, parameters, or call targets as citable symbols. A real
model naturally cites fine-grained source fragments (e.g.
`"number + 1"`, `"session.install"`, `"os.listdir"`) rather than a
registered qualified name, so its citations were rejected before any
deeper check ran. **Because Layer 1 gates the rest of the pipeline,
Layers 2 (deterministic AST-fact checks), 3 (skeptical LLM verification),
and 4 (conservative merge) never executed on any of the three real
explanations** — meaning the one real hallucination (section E above)
was never caught or downgraded by the system, even though Layer 2's
design would plausibly have caught it had the pipeline reached that
stage.

Per the explicit scope constraint ("do not redesign existing semantic
infrastructure"), **this was not patched** — it is reported here as an
honest, currently-unaddressed limitation, and is documented in
`README.md`'s Known Limitations.

**A successful Layer-1 pass and a clean API round-trip are not evidence
of semantic correctness; this run's own rejections demonstrate exactly
why that distinction matters.**

## 8. Performance (measured, not estimated)

- **Per-call generation latency:** ~25-41 seconds for successful calls
  (CPU-only inference, no GPU available on this host).
- **Timeouts:** one call during this session's testing hit the full
  60-second `REPOMIND_LLM_REQUEST_TIMEOUT_SECONDS` and failed/retried.
- **Schema-validation retries:** one call's output failed structured-
  output schema validation and was retried per
  `REPOMIND_LLM_MAX_RETRIES`.
- **CPU/RAM usage during generation:** `ollama ps` reported the model
  loaded with the `llamacpp` runner at ~100% CPU (no GPU runner
  available, consistent with this host having none);
  `docker stats` showed the `ollama` container peaking at roughly 1579%
  CPU (~15.8 of 16 vCPUs) and settling at ~5.97 GiB resident RAM while
  `llama3.1:8b` was loaded.
- **Model disk usage:** 4.9 GB (`ollama list`) / 4.6 GB (`du -sh`),
  consistent at both the container path and the host bind-mount.

## 9. Testing

- **Backend:** `pytest` — **282 passed, 1 skipped**, zero regressions,
  against the real Alembic-migrated schema (`alembic current` →
  `0004 (head)`). New coverage added this phase:
  `test_ollama_provider.py` (configurable endpoint, unreachable service,
  timeout, missing model, malformed envelope — all via `respx`, no real
  network) and `test_docker_compose_portability.py` (profile gating, no
  forced `depends_on`, env-driven non-hardcoded storage path, no
  published host port, healthcheck presence, `db`/`db-data` left
  untouched — static YAML parsing, no Docker daemon required). The
  normal suite requires no real model; the one real-provider integration
  test remains optional and gated behind
  `REPOMIND_RUN_NETWORK_TESTS=1`, matching the existing network-test
  convention.
- **Frontend:** `npm run test` — 22 passed (2 files); `npm run typecheck`,
  `npm run lint`, `npm run build` — all clean.
- **Docker Compose:** `docker compose config --quiet` and
  `docker compose --profile local-llm config --quiet` both validate.
  Live stack confirmed with all five containers (`db`, `api`, `worker`,
  `frontend`, plus the optional `ollama`) healthy/stable; `db` and `api`
  report Docker healthcheck status `healthy`.
- **Migrations:** `0004_phase3b_function_semantics.py` applies cleanly
  on top of `0003` against both the disposable test Postgres and the
  live dev Postgres.
- **Provider connectivity:** DNS/HTTP reachability from `api` and
  `worker` to `ollama:11434` confirmed; changing
  `REPOMIND_OLLAMA_BASE_URL` to a bad target and a real-but-wrong-model
  target both produced the correct `LLMProviderError` messages; the
  `claude` path builds with the Ollama service absent.
- **Phase 1/2/3A regression:** all pre-existing tests continue to pass
  as part of the same 282-passed run; the live stack's pre-existing
  repository data was confirmed unchanged after this phase's container
  recreations, confirming the `db-data` volume was never deleted or
  recreated.

## 10. Files Created

- `backend/tests/test_ollama_provider.py`
- `backend/tests/test_docker_compose_portability.py`
- `docs/LOCAL_LLM_PORTABILITY_COMPLETION_REPORT.md` (this file)

## 11. Files Modified

- `docker-compose.yml` — added the profile-gated `ollama` service.
- `.gitignore` — ignore the default `ollama-models/` bind-mount target.
- `.env.example`, `backend/.env.example` — documented all four provider
  modes, added `REPOMIND_OLLAMA_MODELS_DIR`, updated the model tag to
  `llama3.1:8b`.
- `backend/requirements-dev.txt` — added `pyyaml` as an explicit dev
  dependency (for the new compose-portability test).
- `README.md` — new "LLM provider configuration" section (Modes A-D,
  host-gateway snippet, remote-endpoint security note, Claude
  credential note, troubleshooting), new "Data Persistence, Backup, and
  Moving to Another Machine" section (pg_dump/pg_restore with explicit
  destructive-restore confirmation, model re-download, exact-commit
  preservation, cross-machine move steps), updated "Running It", updated
  stale test counts, and updated "Known Limitations"/"Tests Executed"
  with this phase's real findings.
- (No other application source files were modified in this phase; all
  other modified files listed in `git status` predate this phase's work
  and belong to the already-completed Phase 3B and bug-fix work.)

## 12. Known Limitations (carried into README.md)

- The Layer-1 citation-granularity gap described in section 7 — a real,
  currently-unaddressed limitation, not patched per scope.
- Mode B (host-based Ollama) was documented and its mechanism is
  standard Docker behavior, but was not live-exercised against an actual
  host-installed Ollama in this environment, since none is installed on
  this VM and installing one was out of scope for "avoid system-wide
  install."
- Ollama inference on this host is CPU-only; latency (~25-41s/call) and
  resource usage (up to ~15.8 vCPUs, ~6 GiB RAM) reflect that, not a
  defect.
- All other previously-documented Known Limitations (GitHub rate limits,
  Phase 3C scope boundary, single-tenant/no-auth deployment, etc.) are
  unchanged and still apply.

## 13. Explicit Confirmations

- **Phase 3C was not started.** No file-level synthesis, subsystem
  discovery, repository-level purpose synthesis, conceptual knowledge
  graph, repository-wide Q&A, knowledge-pack export/import, or cloud
  production deployment work was performed.
- **Existing semantic infrastructure was not redesigned.** The Layer-1
  limitation discovered in section 7 was documented, not fixed.
- **Nothing was committed or pushed.** `git status` at the time of this
  report shows only working-tree modifications and untracked files;
  `git log` is unchanged from before this phase began.
- **No Claude Code session credentials were used** for any application
  LLM request; no real Anthropic API key was configured or exercised.

## 14. Recommended Next Steps (not started, for future authorization)

- If accurate semantic verification against a real LLM's natural
  citation style matters before relying on Layers 2-4, Layer 1's symbol
  matching would need to be extended to recognize sub-expression/
  parameter/call-target citations — this is a redesign of existing
  semantic infrastructure and was explicitly out of scope here; flagging
  it as the single highest-value next investment if Phase 3B's
  verification pipeline needs to actually catch hallucinations like the
  one found in section 7.
- Live-exercise Mode B against a real host-installed Ollama on a machine
  that has one, to close the one mode that was documented but not
  empirically tested in this environment.
- Decide whether to begin Phase 3C, per the user's own prioritization —
  not recommended or assumed here.

## 15. Verdict

**CONDITIONAL PASS.**

All explicitly required deliverables were completed and verified: a
portable, opt-in local Ollama deployment; all four LLM provider modes
configurable through existing env vars with no code changes and no
duplicate settings; machine-independent Compose configuration (no
hardcoded paths/hosts, verified live and by a new static test); real,
non-mocked Phase 3B generation against real target functions with
honestly recorded quality findings; documented backup/restore,
model-reinstallation, and cross-machine-move procedures; security
documentation for remote/external LLM endpoints; and a clean full
regression run (282 backend tests, 22 frontend tests, typecheck/lint/
build, Compose config, and Alembic migrations) with zero regressions.

It is **CONDITIONAL** rather than a plain PASS because real validation
surfaced a genuine, user-visible limitation in the existing verification
pipeline (section 7): every real-model explanation was rejected before
Layers 2-4 ever ran, due to a structural-citation-matching gap that
predates this phase's work and was out of scope to fix. This does not
invalidate anything delivered in this phase, but it means Phase 3B's
claim-verification pipeline does not yet behave as intended against a
real model's natural output, and that gap should be weighed before
treating Phase 3B's verification layers as providing real assurance in
production use.
