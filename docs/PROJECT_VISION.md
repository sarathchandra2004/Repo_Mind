# RepoMind — Project Vision

Status: **Planning stage**, except Phase 1 (repository ingestion) which is
implemented — see [`README.md`](../README.md) for what that covers today.
Everything else described here remains planning.

## Tagline

"Understand any codebase, from its purpose to its deepest logic."

## Problem Statement

Developers routinely inherit large, unfamiliar repositories — joining a new
team, picking up an open-source project, or auditing a vendor's code. The
mechanical parts of navigation are well solved: IDEs jump to definitions,
dependency graphs show imports, AI code search finds matching snippets.

What remains unsolved is **understanding**: why the repository exists, what
each part of it is responsible for, why that part is built the way it is, and
how its internal logic actually works. Today that understanding is acquired
by reading large amounts of code, asking colleagues, and accumulating tribal
knowledge over weeks or months. Generic AI chatbots connected to a codebase
reduce this to "ask and hope" — they answer fluently but without a structured
model of the system, so answers are frequently plausible-sounding rather than
grounded, and they give no durable artifact the next developer can reuse.

RepoMind exists to close that gap: to turn a repository into a structured,
evidence-backed explanation of itself, organized the way a competent senior
engineer would explain it — purpose first, then responsibilities, then
implementation, then logic — and to make that explanation durable, inspectable,
and reusable rather than a one-off chat transcript.

## Target Users

- **New hires / new contributors** onboarding onto an existing codebase who
  need a guided path from "what is this" to "where do I make my change."
- **Open-source newcomers** evaluating or contributing to a project without
  access to the original authors.
- **Engineers doing due diligence** (acquiring a codebase, auditing a
  dependency, reviewing a vendor deliverable) who need a structured map of
  what a repository does and why, with evidence they can check.
- **Maintainers** who want a living, explorable architecture document instead
  of a stale `ARCHITECTURE.md` that nobody updates.

RepoMind is not aimed at experienced maintainers of a repo they already
understand — for them it is, at best, a documentation generator.

## Core Value Proposition

RepoMind converts a repository into an **interactive, hierarchical,
evidence-based knowledge system**, not a bigger code-search index. The
distinguishing claims are:

1. **Hierarchy over flatness.** Understanding is organized top-down
   (repository → subsystem → module → file → function) so a user is never
   dropped into an undifferentiated pile of files or nodes.
2. **Purpose and responsibility over structure.** The primary question
   RepoMind answers is "why does this exist and what is it responsible for,"
   not "what calls what." Call graphs and file trees are supporting evidence,
   not the product.
3. **Evidence over assertion.** Every explanation is traceable to source:
   a docstring, a README line, a function body, a call relationship. RepoMind
   distinguishes what is *documented*, what is *structurally confirmed by
   code*, what is *inferred* by semantic reasoning, and what is *unknown* —
   and says so explicitly rather than presenting everything with equal
   confidence.
4. **Reusable, portable understanding.** The result of analysis is not a
   chat session. It is an exportable knowledge pack that a teammate, a CI
   job, or a different AI tool can consume without repeating the analysis.
5. **Two synchronized lenses.** A conceptual view ("what does this do") and
   an implementation view ("how is this built") are kept in lockstep, so a
   user moving between "why" and "how" never loses their place.

## Main Workflows

1. **Import** a public GitHub repository by URL and watch a transparent,
   staged analysis pipeline run.
2. **Orient** via a repository overview: purpose, capabilities, major
   subsystems, languages, entry points, suggested starting points — never a
   raw file/function dump as the first screen.
3. **Explore** a hierarchical knowledge graph, drilling from subsystem to
   module to file to function, with every node explaining itself (what, why,
   how) before the user descends further.
4. **Inspect logic** at the function/algorithm level: purpose, inputs,
   outputs, decision logic, side effects, edge cases, and why this function
   matters to its parent responsibility — grounded in the actual function
   body, not a line-by-line paraphrase.
5. **Ask questions** scoped to the whole repository or to a selected node,
   and get answers with cited sources and explicit uncertainty when evidence
   is thin.
6. **Export** the resulting understanding as a versioned knowledge pack, and
   **import** it elsewhere to keep exploring without re-running analysis.

## Product Principles

These are the standing priorities, in order, whenever a design decision
creates tension between them:

1. **Purpose > file structure.** Directory layout is evidence, not the
   model. A subsystem may span several directories; a file may serve several
   subsystems.
2. **Understanding > visualization.** A graph is a navigation aid. It is
   useless if the content behind each node isn't accurate and well-written.
3. **Logic > function calls.** Knowing that `A` calls `B` is cheap and
   mostly uninteresting on its own. Knowing *why* `A` calls `B` under a
   specific condition, and what that means for the system, is the product.
4. **Evidence > AI assumptions.** Every claim must be classified by how it
   was obtained (documented / structurally confirmed / inferred / unknown).
   RepoMind must never present an LLM guess with the same confidence as a
   documented fact.
5. **Accuracy > completeness claims.** It is better to say "this repository's
   analysis does not have enough evidence to explain X" than to fabricate a
   plausible-sounding but ungrounded explanation. RepoMind is allowed to be
   incomplete; it is not allowed to be confidently wrong by design.

## What RepoMind Is

- A pipeline that combines static source analysis, documentation analysis,
  and LLM-assisted synthesis to build a hierarchical, evidence-linked model
  of a repository.
- An interactive explorer with two synchronized views (conceptual
  architecture and implementation) over that model.
- A repository-scoped Q&A assistant that answers from the model and the
  source, with citations, not from general LLM knowledge about "what this
  kind of project usually does."
- A portable knowledge-pack format so understanding, once built, survives
  and travels.

## What RepoMind Is Not

- Not primarily a function-call-graph generator. Call graphs are one kind of
  edge in a larger model, not the deliverable.
- Not primarily a file/dependency visualizer. Directory and import structure
  are inputs to subsystem discovery, not the output.
- Not a generic "chat with your codebase" wrapper around an LLM with no
  persistent structure or evidence tracking.
- Not a code-execution or dynamic-trace analyzer. Analysis is static; target
  repository code is never executed.
- Not (initially) a tool for private repositories, non-Python languages, or
  multi-user/team deployments — these are explicitly deferred, not denied;
  see `REQUIREMENTS.md` for scope boundaries.
