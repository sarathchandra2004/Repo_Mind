"""Layer 2: narrow, explainable deterministic fact-checks for a draft's
claims against the actual `FunctionContext` facts.

Deliberately NOT natural-language understanding — each rule below checks
one specific, named thing (does this exception type appear in a `raise`/
`try` fact? does this function have any branch/loop/try/match fact at
all? does this callee appear among the function's actual outgoing
calls?) against data Phase 2's parser already extracted. A claim with no
applicable rule for its category is left `NOT_APPLICABLE` here — Layer 3
(claim_verification.py) is where it gets a chance to be checked by a
model instead; this layer never marks a claim "passed" just because no
rule happened to fire on it.

Known limitation: these are presence/absence checks on named entities
quoted in claim text (backtick/quote-delimited identifiers) and on
category-level fact presence — they cannot verify that a claim's
*reasoning* about a condition/algorithm is correct, only that the
concrete things it names actually exist in this function's structural
facts.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from app.models.enums import ClaimCategory, StructuralFactType
from app.schemas.semantic import ExplanationClaimDraft
from app.services.semantic.function_context import FunctionContext

CheckStatus = Literal["not_applicable", "passed", "contradicted"]

_CONDITION_FACT_TYPES = frozenset(
    {StructuralFactType.IF, StructuralFactType.WHILE, StructuralFactType.TRY, StructuralFactType.MATCH}
)
_ERROR_FACT_TYPES = frozenset({StructuralFactType.RAISE, StructuralFactType.TRY})

_QUOTED_IDENTIFIER = re.compile(r"[`'\"]([A-Za-z_][A-Za-z0-9_]*)[`'\"]")
_LEADING_DOTTED_NAME = re.compile(r"^([A-Za-z_][A-Za-z0-9_.]*)")
_NO_ERROR_HANDLING_PATTERN = re.compile(
    r"\b(does not|doesn't|did not|is not|isn't|without|no explicit|no error|not handle|not raise)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ClaimCheckOutcome:
    status: CheckStatus
    notes: tuple[str, ...] = ()


def _quoted_identifiers(text: str) -> set[str]:
    return set(_QUOTED_IDENTIFIER.findall(text))


def _exception_names_from_facts(context: FunctionContext) -> set[str]:
    names: set[str] = set()
    for fact in context.structural_facts:
        if fact.fact_type == StructuralFactType.RAISE and fact.expression:
            match = _LEADING_DOTTED_NAME.match(fact.expression.lstrip())
            if match:
                names.add(match.group(1).rsplit(".", 1)[-1])
        if fact.fact_type == StructuralFactType.TRY:
            for handler_type in fact.metadata_.get("handler_types", []):
                names.add(str(handler_type).rsplit(".", 1)[-1])
    return names


def _callee_names(context: FunctionContext) -> set[str]:
    names: set[str] = set()
    for call in context.outgoing_calls:
        if call.qualified_name:
            names.add(call.qualified_name.rsplit(".", 1)[-1])
        if call.target_reference:
            names.add(call.target_reference.rsplit(".", 1)[-1])
    for call in context.incoming_calls:
        names.add(call.qualified_name.rsplit(".", 1)[-1])
    return names


def _check_input(claim: ExplanationClaimDraft, context: FunctionContext) -> ClaimCheckOutcome:
    parameters = set(context.node.metadata_.get("parameters", []))
    quoted = _quoted_identifiers(claim.text)
    if not quoted:
        return ClaimCheckOutcome("not_applicable")
    known = quoted & parameters
    unknown = quoted - parameters
    if known:
        return ClaimCheckOutcome("passed", (f"references known parameter(s): {sorted(known)}",))
    if unknown:
        return ClaimCheckOutcome(
            "contradicted",
            (f"claim quotes {sorted(unknown)} but this function's actual parameters are {sorted(parameters)}",),
        )
    return ClaimCheckOutcome("not_applicable")


def _check_condition(claim: ExplanationClaimDraft, context: FunctionContext) -> ClaimCheckOutcome:
    has_condition_facts = any(fact.fact_type in _CONDITION_FACT_TYPES for fact in context.structural_facts)
    if has_condition_facts:
        return ClaimCheckOutcome("passed", ("function has at least one if/while/try/match statement",))
    return ClaimCheckOutcome(
        "contradicted",
        ("claim describes a condition but no if/while/try/match statement was found in this function",),
    )


def _check_error_handling(claim: ExplanationClaimDraft, context: FunctionContext) -> ClaimCheckOutcome:
    has_error_facts = any(fact.fact_type in _ERROR_FACT_TYPES for fact in context.structural_facts)
    if not has_error_facts:
        # A claim that *denies* error handling (e.g. "does not explicitly
        # handle any exceptions") is actually confirmed, not contradicted,
        # by the absence of any raise/try fact — only a claim asserting
        # that handling exists should be contradicted by that absence.
        if _NO_ERROR_HANDLING_PATTERN.search(claim.text):
            return ClaimCheckOutcome(
                "passed",
                ("claim states no error handling is present, consistent with the absence of any raise/try statement",),
            )
        return ClaimCheckOutcome(
            "contradicted",
            ("claim describes error handling but no raise/try statement was found in this function",),
        )
    known_exceptions = _exception_names_from_facts(context)
    quoted = _quoted_identifiers(claim.text)
    named_exceptions = {name for name in quoted if name.endswith(("Error", "Exception", "Warning"))}
    if not named_exceptions:
        return ClaimCheckOutcome("passed", ("function has at least one raise/try statement",))
    unknown = named_exceptions - known_exceptions
    if unknown:
        return ClaimCheckOutcome(
            "contradicted",
            (f"claim names exception(s) {sorted(unknown)} not found among this function's raise/except facts {sorted(known_exceptions)}",),
        )
    return ClaimCheckOutcome("passed", (f"named exception(s) {sorted(named_exceptions)} confirmed in facts",))


def _check_relationship(claim: ExplanationClaimDraft, context: FunctionContext) -> ClaimCheckOutcome:
    has_relationships = bool(context.outgoing_calls or context.incoming_calls or context.parent_class_name)
    if not has_relationships:
        return ClaimCheckOutcome(
            "contradicted",
            ("claim describes a relationship but no callers, callees, or containing class were found",),
        )
    known_names = _callee_names(context)
    if context.parent_class_name:
        known_names.add(context.parent_class_name)
    quoted = _quoted_identifiers(claim.text)
    if not quoted:
        return ClaimCheckOutcome("passed", ("function has recorded callers/callees/parent class",))
    unknown = quoted - known_names
    if quoted & known_names:
        return ClaimCheckOutcome("passed", (f"references known related symbol(s): {sorted(quoted & known_names)}",))
    if unknown:
        return ClaimCheckOutcome(
            "contradicted",
            (f"claim quotes {sorted(unknown)} but it is not among this function's known callers/callees/parent class",),
        )
    return ClaimCheckOutcome("not_applicable")


_CHECKS = {
    ClaimCategory.INPUT: _check_input,
    ClaimCategory.CONDITION: _check_condition,
    ClaimCategory.ERROR_HANDLING: _check_error_handling,
    ClaimCategory.RELATIONSHIP: _check_relationship,
}


def run_deterministic_checks(
    claims: list[ExplanationClaimDraft], *, context: FunctionContext
) -> list[ClaimCheckOutcome]:
    """Returns one outcome per claim, in the same order as `claims`."""
    outcomes: list[ClaimCheckOutcome] = []
    for claim in claims:
        check = _CHECKS.get(claim.category)
        outcomes.append(check(claim, context) if check is not None else ClaimCheckOutcome("not_applicable"))
    return outcomes
