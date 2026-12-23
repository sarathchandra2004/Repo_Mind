# Production Database Data-Loss Investigation — Report

Scope: investigate why the `repomind` Postgres database (used by the live
`api`/`worker` containers) was found empty while preparing to rerun
real-Ollama validation for the Phase 3B citation fix. Read-only inspection
only. **No Docker volumes were deleted, no database was reset, no
destructive migrations were run, no volumes were recreated, no
repositories were re-ingested, Phase 3C was not started, and nothing was
committed or pushed.**

## 1. Root cause (confirmed with direct evidence, not speculation)

**Category (D): a test-isolation failure.** The full backend `pytest`
suite was run earlier in this session **inside the live `api` container**
(`repo_mind-api-1`), in order to verify the Phase 3B citation fix, after
copying updated source/tests in and installing `requirements-dev.txt`.
That action destroyed the production data. Chain of evidence:

1. `backend/tests/conftest.py` sets its test-database target with
   `os.environ.setdefault("REPOMIND_DATABASE_URL", "...localhost:55432/repomind_test")`
   — `setdefault` only takes effect if the variable is **not already set**.
2. Confirmed directly: `repo_mind-api-1`'s environment already has
   `REPOMIND_DATABASE_URL=postgresql+psycopg://repomind:***@db:5432/repomind`
   — injected by Compose, pointing at the **production** database. This is
   present in every `api`/`worker` container by design (it's how the app
   normally connects to Postgres).
3. Because the variable was already set, `setdefault` silently did nothing,
   and `settings.database_url` resolved to the production URL instead of
   the intended disposable test database.
4. `conftest.py`'s session-scoped `engine` fixture then ran, exactly as
   written:
   ```python
   with engine.begin() as connection:
       connection.execute(text("DROP SCHEMA public CASCADE"))
       connection.execute(text("CREATE SCHEMA public"))
   command.upgrade(alembic_cfg, "head")
   ```
   against the **live production database**, deleting every table and
   every row, then recreating an empty schema at Alembic head. This
   fixture's own docstring and README.md's "Running Tests" section both
   already warned explicitly that this step is destructive and must only
   ever target a disposable database — that warning was bypassed by
   running pytest in the wrong environment, not by a flaw in the warning
   itself.
5. This reproduces every observed symptom with no residual mystery:
   - `alembic_version = 0004` (exactly what `command.upgrade(..., "head")`
     stamps).
   - All 7 content tables at 0 rows (exactly what `DROP SCHEMA
     ... CASCADE` + recreate produces).
   - `repo_mind-db-1`'s data directory (`/var/lib/postgresql/data`) was
     never reinitialized — `PG_VERSION`'s mtime (2026-12-20 12:46:35 UTC)
     matches the volume's own creation time, 24 minutes before the
     container itself started, i.e. one normal `initdb`, never repeated.
     Only the data was deleted via SQL over the existing connection — the
     container, image, and volume were never swapped, recreated, or
     reinitialized.
   - Recent Postgres checkpoint activity in `repo_mind-db-1`'s logs on
     2026-12-22 (today, during this session) matches the timing of the
     schema-drop-and-rebuild.
   - The currently-correctly-isolated `repomind-test-db` container (a
     separate container on host port 55432, database `repomind_test`,
     matching README's documented setup exactly) was **not** the database
     that was affected — it has its own intact schema and is unrelated to
     the loss. This confirms the test-isolation *design* is sound; the
     failure was in how/where the test suite was actually invoked.
   - `repositories` and `analysis_jobs` currently show **1 row each** (not
     0) — these are not survivors of the original data. They were created
     by this session's own subsequent attempt to re-ingest
     `pypa/sampleproject` (which failed partway through with
     `repository_unavailable` due to the GitHub rate limit, per
     `docs/PHASE_3B_CITATION_FIX_REPORT.md` §6) — that ingestion path
     creates the `Repository`/`AnalysisJob` rows before cloning, so they
     persisted even though the clone itself failed.

No other hypothesis is supported by the evidence: the container was never
recreated (A/B ruled out as "volume swap"), only one `repomind` database
exists on the server (`\l` — rules out querying the wrong database on the
same server), and `REPOMIND_DATABASE_URL` as configured for the live
containers is correct and unchanged (rules out a connection-string
misconfiguration, C). The loss is real (category A, data is actually gone)
and its *mechanism* is a test-isolation failure (category D) — both are
true simultaneously; they are not competing explanations.

## 2. Current database and volume identity

- Live, intended Postgres container: `repo_mind-db-1` (`postgres:16-alpine`),
  part of the `repo_mind` Compose project, up continuously since
  2026-12-20 18:40:41 +0530, healthy.
- Named volume mounted at `/var/lib/postgresql/data`: `repo_mind_db-data`
  (Compose-managed, labeled `com.docker.compose.project=repo_mind`), created
  2026-12-20 18:16:35 +0530 — this is the only production data volume and
  it has not changed since creation.
- Database name/user: `repomind` / `repomind`, reached via
  `REPOMIND_DATABASE_URL=postgresql+psycopg://repomind:***@db:5432/repomind`
  from inside the `api`/`worker` containers (credential value never
  printed in any step of this investigation).
- A separate, unrelated container `repomind-test-db` (not part of the
  `repo_mind` Compose project) exists on host port 55432, database
  `repomind_test`, matching README's documented disposable-test-db setup.
  Its own anonymous volume (`6be7b6b8...`) is intact and correctly scoped
  to it alone.

## 3. Row counts (read-only `SELECT count(*)`, taken directly from
   `repo_mind-db-1`/`repomind`)

| table | count |
|---|---|
| repositories | 1 (from this session's failed re-ingestion attempt — see §1) |
| analysis_jobs | 1 (same) |
| nodes | 0 |
| edges | 0 |
| structural_facts | 0 |
| semantic_explanations | 0 |
| semantic_explanation_claims | 0 |
| semantic_generation_jobs | 0 |

`alembic_version` = `0004` (current head).

## 4. Whether previous data still exists / recovery options

**No recoverable copy of the lost data exists anywhere found on this
host.** Specifically checked, read-only, non-destructively:

- No `pg_dump`/`.sql`/`.dump` backup files exist anywhere under the
  project directory or nearby workspace paths — README documents a
  `pg_dump`/`pg_restore` procedure, but it had never actually been run in
  this environment.
- Four Docker volumes exist outside the `repo_mind` Compose project. One
  (`6be7b6b8...`) belongs to the still-running `repomind-test-db` and
  holds only that container's own test schema (not production data). The
  other three (`1db7f7d7...`, `97def098...`, `d90280d1...`) are **orphaned
  anonymous volumes with no owning container** — read-only inspection
  shows each is a bare, ~46 MB Postgres data directory containing only
  system catalogs/templates, no populated user tables. These are leftover
  data directories from earlier, now-removed `repomind-test-db`-style
  disposable containers (`docker rm -f` removes a container but does not
  remove its anonymous volume) — not backups of the production database.
- The `repo_mind-db-1` container and its `repo_mind_db-data` volume were
  never recreated or swapped — there is no "earlier" version of this same
  volume to roll back to; the data was deleted in place via SQL, and
  Postgres does not retain a rollback journal of committed DDL like
  `DROP SCHEMA` beyond its WAL retention window (already past by the time
  this investigation started).

**Conclusion: the data is genuinely lost and cannot be reconstructed from
anything found on this host.** What was lost: the previously-ingested
`pypa/sampleproject` repository's full analysis (parsed nodes/edges/
structural facts) and the three real-Ollama-generated semantic
explanations for `add_one`, `build_and_check_dists`, and `tests` referenced
in `docs/PHASE_3B_CITATION_FIX_REPORT.md`. The only way to restore
equivalent data is to re-ingest the repository and regenerate explanations
— which this task explicitly instructs not to do yet, so it is **not**
performed here.

## 5. Preventive fixes implemented this session

Scoped strictly to the test-isolation gap that caused this — no unrelated
component was redesigned:

1. **`backend/tests/conftest.py`** — added
   `_refuse_if_not_a_disposable_test_database()`, called at the top of the
   `engine` fixture before it ever touches the database. It raises
   `RuntimeError` and refuses to run if the resolved database host is the
   Compose `db` service or the database name does not end in `_test`.
   Verified both ways, without touching production:
   - Against the real, correctly-configured `repomind-test-db`
     (`localhost:55432/repomind_test`): guard passes, full suite run from
     a host venv → **302 passed, 1 skipped** (identical to the count
     already reported in `PHASE_3B_CITATION_FIX_REPORT.md`, now obtained
     the *correct* way instead of inside the `api` container).
   - Against the exact production-shaped URL
     (`db:5432/repomind`, tested as a string in isolation, never actually
     connected to): guard raises and blocks with a clear message pointing
     at this incident and at README's "Running Tests" section.
2. **`README.md`** — "Running Tests" section now explicitly states never
   to run `pytest` inside the `api`/`worker` containers and explains why
   (their `REPOMIND_DATABASE_URL` is pre-set to production, defeating
   `conftest.py`'s `setdefault`). Also changed the cleanup instruction from
   `docker rm -f repomind-test-db` to `docker rm -fv repomind-test-db`, since
   the orphaned anonymous volumes found in §4 are a direct consequence of
   the `-v` flag being omitted in that documented step.
3. **Stable named production volume**: already satisfied —
   `repo_mind_db-data` is already a named (not anonymous) Compose-managed
   volume; no change needed there.

Not changed (out of scope / not evidenced as necessary): Compose project
naming (no evidence an unpinned project name contributed to this incident),
database backup automation (recommended in README already; actually
scripting/scheduling backups is a larger, separate decision for the user
to make, not implied by "prevent this specific recurrence"), and any
production code path — this incident was caused entirely by test
tooling/process, not by application code.

## 6. Tests performed

- Full row-count query across all 7 content tables + `alembic_version`
  against `repo_mind-db-1`/`repomind` (read-only `SELECT`s only).
- `docker volume ls` / `docker volume inspect` on all 6 volumes;
  `docker inspect` on `repomind-test-db` to confirm its actual mount.
- Read-only directory listing + `du -sh` inside the 3 orphaned anonymous
  volumes via a disposable `busybox` container with a `:ro` mount (no
  Postgres server was started against them, so no WAL replay or mutation
  occurred).
- `docker logs repo_mind-db-1` reviewed in full (54 lines total; default
  Postgres logging has no statement-level logging, so no literal `DROP
  SCHEMA` log line exists, but no crash/reinit/FATAL evidence either).
- Searched the repo and nearby workspace paths for any `.dump`/backup
  file — none found.
- Dry-run validation of the new `conftest.py` guard against both the real
  production-shaped URL string and the real `repomind-test-db` connection
  (full 302-passed/1-skipped run from a host venv).
- Re-confirmed production row counts unchanged (still 1/1/0/0/0/0/0/0)
  immediately after running the test suite against `repomind-test-db`, to
  prove this investigation's own verification steps did not touch
  production.
- `git status` confirms no commits were made; all changes remain
  unstaged/uncommitted working-tree modifications.

## 7. Remaining risks

- **No backup exists for the production database today.** If this
  happens again — or any other accidental write reaches the `db` service
  — there is currently no way to recover. README's backup/restore
  procedure is documented but has never actually been exercised in this
  environment; the user should decide whether to set up a real backup
  schedule now.
- **The guard added in `conftest.py` only protects this specific test
  suite's own fixture.** It does not prevent a person or script from
  running some other destructive SQL directly against the production
  `db` service from inside a container shell — that remains possible by
  design (it's a real database), so operational discipline (never running
  ad hoc destructive SQL against `db:5432/repomind`, always using the
  disposable test instance for test runs) is still required.
- **Three orphaned anonymous volumes (~46 MB each) remain on disk**,
  confirmed empty of real data but not removed in this investigation
  (removal is a destructive/volume-deletion action, explicitly out of
  scope here — "Do not delete Docker volumes"). Removing them is a safe
  low-priority cleanup the user can do later with
  `docker volume rm <id>` once independently confirmed unneeded.
- Phase 3B's real-Ollama rerun (task #30) and quality evaluation (#31)
  remain blocked: there is no ingested repository to validate against
  until the user authorizes re-ingestion, which this task explicitly asked
  not to be done yet.

Phase 3C was not started. Nothing was committed or pushed.
