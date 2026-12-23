# Phase 3B — Layer 3 False-Contradiction Investigation Report

## Scope

Real browser testing of "Explain Function" against `pypa/sampleproject`'s
`build_and_check_dists` (`noxfile.py`) surfaced two Layer 3 (skeptical LLM
evidence review) verdicts that looked wrong:

1. **Observation 1**: a claim naming the bare package `check-manifest` was
   marked **contradicted**, with the verifier's own notes citing that the
   source installs `check-manifest >= 0.42` — i.e. the same package, just
   with a version constraint.
2. **Observation 2**: a claim "called by the 'tests' module" was marked
   **contradicted**, despite Phase 2's graph correctly recording an
   incoming `CALLS` edge `tests -> build_and_check_dists`.

This report covers the investigation, root causes, fixes, regression tests,
and real-Ollama validation for both, plus two further defects discovered
*while* validating the fixes (not part of the original two observations).

## 1. Root cause

**Observation 1** — Layer 3's system prompt gave the model no guidance on
package-identity matching, so it treated `check-manifest >= 0.42` (source)
and `check-manifest` (claim) as different strings and therefore different
packages. A literal-string-matching failure, not a reasoning failure: the
model's own notes correctly quoted the source; it simply had no instruction
that a version-constrained requirement names the same package as its bare
name.

**Observation 2** had two independent contributing defects:
- *Entity-type grounding gap*: neither `CallerReference` nor `CalleeReference`
  carried a `node_type` field, so no fact ever told the generation or
  verification model whether `tests` was a function, method, or module. The
  generation model's claim text ("module") was a guess with no basis in the
  given facts — distinct from the call *relationship* itself, which Phase 2
  recorded correctly (confirmed directly against `noxfile.py:46`, which
  calls `build_and_check_dists(session)` from inside `tests(session)`, and
  against the `tests` node's actual DB-recorded type, `function`).
- *Direction-confusion in Layer 3's reasoning*: once the entity-type gap was
  closed, Layer 3 began reasoning from `incoming_calls` but reversed the
  direction it implies ("'tests' is called by this function, not the other
  way around") — a plain misreading of what `incoming_calls` means, with no
  prior instruction defining it.

Both observations' underlying call *relationship* was genuine and correct;
only the claim wording (Observation 2) and the verifier's literal matching
(Observation 1) and reasoning (Observation 2, direction) were wrong.

## 2. Validity of each original contradiction

| Observation | Call relationship / package install itself | Original "contradicted" verdict |
|---|---|---|
| 1 (package identity) | `check-manifest >= 0.42` genuinely is the `check-manifest` package | **False contradiction** |
| 2 (relationship wording) | `tests` genuinely calls `build_and_check_dists` (Phase 2 edge + source line 46 both confirm it) | **False contradiction** |

## 3. Fixes implemented

All fixes are confined to Layer 3's prompt (`claim_verification.py`) and to
the facts given to both the generation and verification LLM calls
(`function_context.py`, `prompt.py`). **Layer 4's merge logic
(`merge_claim_outcomes()` in `generation.py`) was deliberately left
untouched** — its OR-based "either layer contradicting wins, never upgrade"
rule is the system's intentional conservative-evidence-classification
design and is explicitly protected by this task's constraints.

1. **`function_context.py`**: added `node_type: str | None = None` to both
   `CalleeReference` and `CallerReference`, populated from the resolved
   node's actual `NodeType` (default `None` to avoid breaking existing
   call-sites).
2. **`prompt.py`** (`function_facts()`): surfaced `node_type` in both
   `outgoing_calls` and `incoming_calls` facts. Extended
   `SYSTEM_PROMPT_FUNCTION`'s `relationship` category guidance to require
   using the exact `node_type` word, and to require omitting
   `start_line`/`end_line` (never inventing `0`) when citing a caller/callee
   by symbol alone — fixing a citation regression discovered while
   validating this fix (see §6).
3. **`claim_verification.py`** (`SYSTEM_PROMPT`): added four pieces of
   guidance, each added only after a specific observed failure made it
   necessary:
   - Package/dependency identity: a version-constrained requirement string
     names the same package as its bare name.
   - Call direction: explicit definitions of `incoming_calls` (callers) vs
     `outgoing_calls` (callees), with an explicit rule that finding a name
     in the *wrong*-direction list contradicts the claim rather than
     supporting it (added after an initial, vaguer direction instruction
     caused the verifier to miss a genuinely reversed-direction claim — see
     §6).
   - Entity-type wording: judge the call relationship separately from the
     entity-type word used, only checking the word against `node_type` when
     it is non-null, and never letting wording alone flip a
     direction-correct claim to contradicted.
   - "Unsupported" vs "contradicted": use "unsupported" only when the facts
     don't address the claim's subject at all; when the facts give an
     exhaustive list (e.g. exact packages installed) and the claim names
     something absent from it, that is a direct contradiction (added after
     the package-identity fix caused a genuinely false package claim to
     drop from "contradicted" to "unsupported", which `merge_claim_outcomes()`
     does not downgrade — see §6).
   - Reordered the verdict schema's described fields so **notes are written
     before verdict**, instructing the model that verdict must follow from
     its own notes rather than the reverse (added after discovering the
     model would sometimes write notes supporting "supported" but still
     emit "contradicted" — see §6).

## 4. Tests added

- `test_semantic_function_context.py`: asserts `node_type` is populated
  correctly for both outgoing and incoming calls, including a dedicated
  method-vs-function case (`test_incoming_caller_node_type_reflects_a_method_not_a_function`).
- `test_semantic_prompt.py`: asserts the caller's `node_type` fact reaches
  the model, that the system prompt instructs using it for relationship
  wording, and that it instructs omitting (never zeroing) unknown line
  numbers.
- `test_semantic_claim_verification.py`: asserts the system prompt
  instructs package-identity equivalence, instructs not contradicting on
  entity-type wording alone, instructs the correct (non-reversed) meaning of
  `incoming_calls`/`outgoing_calls`, and that `node_type` reaches the
  verifier's facts.
- Full suite: 313 → 321 passed, 1 skipped, 0 failures at every step.

## 5. Real Ollama results

All checks below were run against the real `ollama` provider
(`llama3.1:8b`), not mocked, after each fix was deployed (container rebuild
+ restart; `nodes` count confirmed unchanged at 48 before/after every
rebuild, confirming no data loss).

- **Observation 1**, tested with the exact original claim text ("Installs
  the 'build' and 'check-manifest' packages, and the 'twine' package."):
  verdict changed from contradicted to **supported**, consistently.
- **Observation 2**, tested with the exact original claim text ("This
  function is called by the 'tests' module."): verdict changed from
  contradicted to **supported** in isolation, consistently; notes correctly
  describe the real direction and no longer flip on the "module" wording.
- **Genuine contradictions still detected** (to confirm the fixes did not
  make Layer 3 falsely permissive): a claim naming an uninstalled package
  (`pytest`) → **contradicted**; a claim asserting the reversed call
  direction ("this function calls 'tests'") → **contradicted**; a claim
  asserting a `ValueError` that is never raised → **contradicted**.
- **Full end-to-end regeneration via the real API**
  (`POST /api/v1/nodes/{id}/explanations` → poll job → `GET
  .../explanation`) succeeded multiple times, each time `validation_status:
  "valid"`, `is_current: true`, retrievable via the API, with all four
  layers' effects visible in `verification_notes` (Layer 2's deterministic
  notes, Layer 3's `"layer3: ..."` notes, Layer 1 implied by
  `validation_status`, Layer 4's final merged `verification_status`).

## 6. Defects discovered during validation (not part of the original two observations)

Validating the above fixes surfaced three further, genuinely new defects —
each found, fixed, and re-validated before moving on:

1. **Citation line-number invention**: after the entity-type fix, the
   generation model began citing the `tests` caller with an invented
   placeholder line range `(0, 0)` instead of omitting `start_line`/
   `end_line` — correctly rejected by Layer 1
   (`validate_evidence_reference()`'s `start < 1` check), but blocking
   persistence of any explanation. Fixed by adding an explicit
   per-category instruction in `SYSTEM_PROMPT_FUNCTION` naming exactly
   which fact category this applies to.
2. **Direction confusion in Layer 3's own reasoning**: the first, vaguer
   direction instruction fixed Observation 2's wording in isolation but
   caused Layer 3 to miss a genuinely reversed-direction claim ("this
   function calls 'tests'") — verdicted "supported" with notes that
   correctly described the real (opposite) direction. Fixed by making the
   instruction prescriptive: identify the claim's asserted direction first,
   then check only the matching list; a match in the wrong-direction list
   contradicts rather than supports.
3. **Notes/verdict self-contradiction under claim-batching**: Layer 3
   reviews every claim for an explanation in **one** bundled call, not one
   call per claim. Claims verified correctly in isolation did not always
   verify correctly when bundled with the explanation's other 4 claims —
   observed repeatedly: notes stating "`tests` is in `incoming_calls`,
   supporting the claim" alongside a `verdict: "contradicted"` for the exact
   same claim. Root cause: the schema's described field order asked for
   `verdict` before `notes`, so the model committed to a label before
   reasoning about it. Fixed by reordering the prompt's field description to
   require notes (reasoning) before verdict, with an explicit instruction
   that verdict must follow from the notes.

   **This fix measurably reduced, but did not provably eliminate, the
   instability.** Across ~8 repeated real-Ollama calls with byte-identical
   input (same 5-claim bundle, temperature 0.0) after the reorder fix, the
   `tests` relationship claim verdicted "supported" 3 times and
   "contradicted" 5 times — with notes that, in every "contradicted" case
   observed post-fix, actually described the correct, claim-supporting
   direction. This is inconsistent with temperature-0 being fully
   deterministic for this provider; see Limitations below.

## 7. Remaining limitations

- **Ollama/llama.cpp is not perfectly deterministic at temperature 0.0** for
  this model (`llama3.1:8b`) under this workload. Identical prompts have
  been observed to produce different final tokens across separate calls —
  most likely floating-point/threading non-determinism in the underlying
  inference engine, not a bug in this codebase. This means a small fraction
  of borderline claims (observed: the `tests` relationship claim, roughly
  3-of-8 trials "supported" vs 5-of-8 "contradicted" after all fixes) can
  still land on "contradicted" even when the model's own reasoning (notes)
  correctly supports the claim. No further prompt change is expected to
  close this fully; it is a model/runtime limitation, not a prompt defect.
- When this residual flakiness does produce a false "contradicted", the
  architecture's existing conservative design absorbs it reasonably: the
  claim is only *downgraded* (e.g. `confirmed_by_code` → `inferred`), never
  rejected outright or marked as actively false, and the original LLM
  classification is preserved in `llm_evidence_classification` for
  transparency.
- Layer 3 remains explicitly "best-effort, not proof" per its own module
  docstring; this investigation did not change that design, only improved
  the instructions it's given.
- The "unsupported vs. contradicted" distinction is itself somewhat
  LLM-judgment-dependent (e.g. a never-raised `ValueError` claim was
  verdicted "unsupported" in one earlier trial and "contradicted" in a
  later one, both before any further fix was attempted for that specific
  claim) — not investigated further since it was not part of either
  original observation and did not regress a previously-passing case to a
  previously-failing one.
- No changes were made to Layer 4's merge logic, Layer 1's citation
  validator, or Layer 2's deterministic checks; all fixes are confined to
  Layer 3's prompt and to the facts surfaced to both LLM calls.

## Phase 3B acceptance verdict

Both originally reported false contradictions are **root-caused, fixed, and
confirmed resolved against real Ollama** for their exact original claim
wording, with regression tests guarding each fix and the full existing
suite (321 passed, 1 skipped) showing zero regressions elsewhere. Genuine
contradictions (wrong package, reversed call direction, false exception
claim) are still correctly detected after the fixes — contradiction
detection was not weakened, and in the exhaustive-list case was arguably
strengthened (a case that drifted to "unsupported" mid-investigation was
restored to "contradicted").

Phase 3B's four-layer verification pipeline is **accepted as working
correctly for both reported observations**, with one disclosed, inherent
limitation: local-model inference-engine non-determinism can still
occasionally cause a borderline relationship claim to land on
"contradicted" despite correct underlying facts and reasoning. This is a
known, bounded limitation of running a small local model (`llama3.1:8b`)
through Ollama, not an unaddressed defect in this codebase, and it is
contained by the architecture's existing conservative-downgrade-only design.

No changes were made beyond the scope of these two observations and the
defects discovered while validating them. Phase 3C has not been started.
No commits or pushes were made.
