# RepoMind — Open Questions

Status: **Planning stage** for Phase 2+. These are decisions deliberately
left for your approval rather than made unilaterally, genuine technical
risks, and assumptions baked into the other planning documents that
should be surfaced rather than buried. Phase 1 decisions that came up
during implementation (e.g. GitHub API rate limiting, test-database
strategy) are noted in [`README.md`](../README.md) instead, since they're
resolved rather than open.

## Decisions Requiring Your Approval

1. **Default/primary LLM provider for the reference implementation.**
   `TECH_STACK.md` proposes a provider-agnostic gateway with Claude,
   OpenAI, and Ollama as implementations, but Phase 3 needs one default to
   build and test against first. **Recommendation: Ollama as the
   zero-cost development default, with Claude as the first hosted
   provider implemented** (so cost/latency benchmarking in Phase 8 has a
   real hosted number, not only a local-model number). Needs your
   confirmation, especially if you have an existing API budget/preference.

2. **Subsystem-matching precision/recall threshold (Phase 3/8).** I
   proposed an illustrative "≥0.7 precision" bar in `DEVELOPMENT_PLAN.md`
   Phase 3 acceptance criteria. This number is not derived from any
   existing measurement — it's a placeholder so the phase has a concrete
   gate. It should be replaced with a real target after Phase 8's first
   benchmark run produces an actual baseline, or earlier if you have a
   bar in mind.

3. **Job-status delivery mechanism (polling vs. SSE/WebSocket).**
   `ARCHITECTURE.md`/Phase 1 assume simple polling of a job-status
   endpoint for the staged progress UI. This is the simplest option and
   sufficient for single-job, single-user use, but a push mechanism (SSE)
   would feel more responsive for multi-minute jobs. Recommendation: start
   with polling (lower complexity, fits the "simplest thing that works"
   principle), revisit only if the UX genuinely feels laggy.

4. **Repository and knowledge-pack size caps.** No concrete numbers are
   set yet (e.g. max clone size, max file count, max individual file
   size, max knowledge-pack size). These need real values before Phase 1
   is implementable. Recommendation as a starting point, to be confirmed
   or overridden: 500 MB cloned size, 20,000 files, 2 MB per analyzed
   file (larger files truncated for analysis, not rejected outright), 100
   MB knowledge pack.

5. **Repository retention/privacy policy.** Cloned workspaces contain the
   full source of (public) repositories submitted by users. Should clone
   workspaces be deleted immediately after analysis (requiring re-clone
   for the "show me the source" feature if clone-root is gone), retained
   for a limited time, or retained indefinitely? This affects disk usage,
   the "source unavailable" UX path in Phase 5/7, and — if this is ever
   deployed as a shared/multi-tenant service rather than a local tool —
   whether submitted repository contents linger longer than a user
   expects. Recommendation: short-lived retention (e.g. 24-48h) with
   re-clone on demand, but this is a product decision as much as a
   technical one.

## Technical Risks

1. **LLM output quality on function-purpose explanations is unproven.**
   The entire premise rests on an LLM, given a bounded and correct
   context, producing explanations that are genuinely more useful and no
   less accurate than a competent engineer reading the same bounded
   context. `ARCHITECTURE.md` §5.4 and the Phase 3/8 evaluation are
   designed to catch failures here, but until that benchmark runs, this is
   an assumption, not a validated fact. If hallucination rates in Phase 8
   are high, the mitigation (tighter context, stronger evidence
   discipline, possibly a verification pass) is itself additional
   engineering work not currently budgeted.

2. **Subsystem clustering quality depends on repository "shape."** The
   bottom-up clustering approach (import-graph community detection +
   embedding similarity) assumes a repository has *some* discoverable
   modular structure. Monolithic, highly-coupled, or unconventionally
   organized repositories may produce poor or unstable clusters. This risk
   is why Phase 3's acceptance criteria require testing against more than
   one real repository, and why low-confidence clusters must be visibly
   marked rather than hidden — but genuinely messy repositories may simply
   produce a less useful RepoMind experience, and that's a real limitation
   worth stating rather than hiding.

3. **Static call-edge detection in Python under-approximates for dynamic
   patterns** (decorators that rewrite dispatch, `getattr`-based calls,
   plugin/registry patterns, metaclasses). This is accepted as a known
   limitation (under-approximate rather than guess), but it means `CALLS`
   edges and therefore some `RELATED_TO`/clustering signal will be
   systematically incomplete for codebases that lean on these patterns —
   common in frameworks, which are exactly the kind of repository a new
   hire most needs help understanding.

4. **Cost model is currently theoretical.** `NFR3` states a cost
   requirement in principle (sub-linear scaling, caching, tiered models)
   but no actual dollar figures exist yet because no pipeline has run
   against a real provider at real repository scale. Phase 8 is the first
   point real numbers exist; until then, any cost claim in these documents
   is a design intention, not a measurement.

5. **GitHub API rate limits for unauthenticated requests** are low enough
   that even light use (metadata lookups before clone) could be throttled
   without a configured token. The architecture should assume a
   configured (optional) GitHub token from the start of Phase 1, even
   though the MVP only needs public-repo read access.

## Assumptions Made in the Planning Documents

- Assumed **single-tenant, local/Docker-Compose deployment** for the
  entire MVP horizon — i.e., this is being built first as a tool one
  person/team runs for themselves, not a hosted multi-tenant SaaS. If the
  actual intent is a hosted product from the start, several decisions
  (auth, multi-tenancy in the data model, stricter resource isolation
  between concurrent users' jobs) would need to move earlier than Phase 9.
- Assumed the **first supported language is Python** specifically because
  it's both a reasonable real-world target and because Python's native
  `ast` module lets Phase 2 avoid a tree-sitter dependency — if the actual
  priority is a different language first (e.g. TypeScript, given it's also
  common in onboarding scenarios), Phase 2's tooling choice changes, though
  the surrounding architecture (the `LanguageAnalyzer` interface) does not.
- Assumed **PostgreSQL + pgvector is sufficient indefinitely for graph
  storage**, with explicit, stated criteria for revisiting Neo4j
  (`TECH_STACK.md`). This is a confident recommendation, not a hedge, but
  it is still an assumption about query patterns that haven't been
  exercised at scale yet.
- Assumed knowledge packs are **consumed by RepoMind itself first**, with
  "documented, structured formats... suitable for consumption by external
  AI tools" (per the brief) satisfied by plain JSON/Markdown rather than a
  bespoke protocol (e.g. MCP server exposing the graph). Adding an MCP
  server over the knowledge-pack data would be a natural, additive future
  feature rather than a redesign, but it is not in the current plan's nine
  phases — worth flagging since MCP is likely to be a natural fit given
  this is a Claude Code-adjacent project.
- Assumed **no authentication/accounts** for the MVP and near-term
  roadmap, consistent with the single-tenant assumption above.

## Recommended Decisions (where I have a clear preference)

- Ollama-first development, Claude as first hosted provider (see item 1
  above).
- PostgreSQL + pgvector over Neo4j, with the stated revisit criteria
  (already reflected as a firm recommendation in `TECH_STACK.md`, not
  hedged there — restated here only because it's foundational enough to
  double-check before Phase 1 locks in migrations).
- Postgres-backed job table over Celery/Redis until real concurrency needs
  exist (already a firm recommendation in `TECH_STACK.md`).
- Short-lived clone-workspace retention with on-demand re-clone for "view
  source" (soft recommendation — genuinely a product call, flagged in
  item 5 above).
