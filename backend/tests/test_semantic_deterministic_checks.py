"""Pure unit tests for app/services/semantic/deterministic_checks.py (Layer
2). No DB session needed — FunctionContext and its nested dataclasses are
constructed directly in memory; StructuralFact/Node rows here are never
added to a session, so their FK columns are never validated.
"""
import uuid

from app.models.enums import ClaimCategory, EvidenceClassification, NodeType, StructuralFactType
from app.models.node import Node
from app.models.structural_fact import StructuralFact
from app.schemas.semantic import ExplanationClaimDraft
from app.services.semantic.deterministic_checks import run_deterministic_checks
from app.services.semantic.function_context import CalleeReference, CallerReference, FunctionContext


def _node(**metadata_overrides):
    metadata = {"parameters": ["a", "b"]}
    metadata.update(metadata_overrides)
    return Node(type=NodeType.FUNCTION, name="add", metadata_=metadata)


def _fact(fact_type, *, expression=None, metadata_=None, start_line=1, end_line=1):
    return StructuralFact(
        fact_type=fact_type,
        expression=expression,
        metadata_=metadata_ or {},
        start_line=start_line,
        end_line=end_line,
    )


def _context(
    *,
    node=None,
    structural_facts=(),
    outgoing_calls=(),
    incoming_calls=(),
    parent_class_name=None,
):
    return FunctionContext(
        node=node or _node(),
        relative_path="app.py",
        start_line=1,
        end_line=2,
        source_text="def add(a, b):\n    return a + b\n",
        module_docstring=None,
        parent_class_name=parent_class_name,
        parent_class_docstring=None,
        structural_facts=tuple(structural_facts),
        outgoing_calls=tuple(outgoing_calls),
        incoming_calls=tuple(incoming_calls),
        imports=(),
    )


def _claim(category, text):
    return ExplanationClaimDraft(
        category=category,
        text=text,
        evidence_classification=EvidenceClassification.CONFIRMED_BY_CODE,
        evidence_references=[],
    )


def test_input_claim_referencing_known_parameter_passes():
    context = _context()
    claim = _claim(ClaimCategory.INPUT, "Validates that `a` is non-negative.")

    [outcome] = run_deterministic_checks([claim], context=context)

    assert outcome.status == "passed"


def test_input_claim_referencing_unknown_parameter_is_contradicted():
    context = _context()
    claim = _claim(ClaimCategory.INPUT, "Validates that `c` is non-negative.")

    [outcome] = run_deterministic_checks([claim], context=context)

    assert outcome.status == "contradicted"
    assert "c" in outcome.notes[0]


def test_input_claim_with_no_quoted_identifier_is_not_applicable():
    context = _context()
    claim = _claim(ClaimCategory.INPUT, "Validates the inputs.")

    [outcome] = run_deterministic_checks([claim], context=context)

    assert outcome.status == "not_applicable"


def test_condition_claim_passes_when_branch_fact_present():
    context = _context(structural_facts=[_fact(StructuralFactType.IF)])
    claim = _claim(ClaimCategory.CONDITION, "Returns early if `a` is zero.")

    [outcome] = run_deterministic_checks([claim], context=context)

    assert outcome.status == "passed"


def test_condition_claim_contradicted_when_no_branch_fact():
    context = _context(structural_facts=())
    claim = _claim(ClaimCategory.CONDITION, "Returns early if `a` is zero.")

    [outcome] = run_deterministic_checks([claim], context=context)

    assert outcome.status == "contradicted"


def test_error_handling_claim_contradicted_when_no_raise_or_try_fact():
    context = _context(structural_facts=())
    claim = _claim(ClaimCategory.ERROR_HANDLING, "Raises `ValueError` on bad input.")

    [outcome] = run_deterministic_checks([claim], context=context)

    assert outcome.status == "contradicted"


def test_error_handling_claim_passes_when_named_exception_matches_raise_fact():
    context = _context(
        structural_facts=[_fact(StructuralFactType.RAISE, expression="ValueError('bad input')")]
    )
    claim = _claim(ClaimCategory.ERROR_HANDLING, "Raises `ValueError` on bad input.")

    [outcome] = run_deterministic_checks([claim], context=context)

    assert outcome.status == "passed"


def test_error_handling_claim_contradicted_when_named_exception_not_in_facts():
    context = _context(
        structural_facts=[_fact(StructuralFactType.RAISE, expression="ValueError('bad input')")]
    )
    claim = _claim(ClaimCategory.ERROR_HANDLING, "Raises `TypeError` on bad input.")

    [outcome] = run_deterministic_checks([claim], context=context)

    assert outcome.status == "contradicted"
    assert "TypeError" in outcome.notes[0]


def test_error_handling_claim_passes_when_it_correctly_denies_handling():
    context = _context(structural_facts=())
    claim = _claim(ClaimCategory.ERROR_HANDLING, "This function does not explicitly handle any exceptions.")

    [outcome] = run_deterministic_checks([claim], context=context)

    assert outcome.status == "passed"


def test_error_handling_claim_passes_against_try_handler_types():
    context = _context(
        structural_facts=[
            _fact(StructuralFactType.TRY, metadata_={"handler_types": ["KeyError"], "has_finally": False, "has_else": False})
        ]
    )
    claim = _claim(ClaimCategory.ERROR_HANDLING, "Catches `KeyError` and logs it.")

    [outcome] = run_deterministic_checks([claim], context=context)

    assert outcome.status == "passed"


def test_relationship_claim_contradicted_when_no_callers_callees_or_parent():
    context = _context()
    claim = _claim(ClaimCategory.RELATIONSHIP, "Calls `helper` to format the result.")

    [outcome] = run_deterministic_checks([claim], context=context)

    assert outcome.status == "contradicted"


def test_relationship_claim_passes_when_named_callee_matches_outgoing_call():
    context = _context(
        outgoing_calls=[
            CalleeReference(
                qualified_name="app.utils.helper",
                target_reference="helper",
                resolution_status="resolved",
                start_line=2,
                end_line=2,
            )
        ]
    )
    claim = _claim(ClaimCategory.RELATIONSHIP, "Calls `helper` to format the result.")

    [outcome] = run_deterministic_checks([claim], context=context)

    assert outcome.status == "passed"


def test_relationship_claim_contradicted_when_named_callee_unknown():
    context = _context(
        outgoing_calls=[
            CalleeReference(
                qualified_name="app.utils.helper",
                target_reference="helper",
                resolution_status="resolved",
                start_line=2,
                end_line=2,
            )
        ]
    )
    claim = _claim(ClaimCategory.RELATIONSHIP, "Calls `other_thing` to format the result.")

    [outcome] = run_deterministic_checks([claim], context=context)

    assert outcome.status == "contradicted"
    assert "other_thing" in outcome.notes[0]


def test_relationship_claim_passes_against_parent_class_name():
    context = _context(parent_class_name="Widget")
    claim = _claim(ClaimCategory.RELATIONSHIP, "Is a method of `Widget`.")

    [outcome] = run_deterministic_checks([claim], context=context)

    assert outcome.status == "passed"


def test_relationship_claim_passes_against_incoming_caller():
    context = _context(
        incoming_calls=[CallerReference(node_id=uuid.uuid4(), qualified_name="app.main.run", relative_path="app.py")]
    )
    claim = _claim(ClaimCategory.RELATIONSHIP, "Is used by `run`.")

    [outcome] = run_deterministic_checks([claim], context=context)

    assert outcome.status == "passed"


def test_category_with_no_rule_is_not_applicable():
    context = _context()
    claim = _claim(ClaimCategory.PURPOSE, "Adds two numbers together.")

    [outcome] = run_deterministic_checks([claim], context=context)

    assert outcome.status == "not_applicable"


def test_outcomes_are_returned_in_same_order_as_claims():
    context = _context(structural_facts=[_fact(StructuralFactType.IF)])
    claims = [
        _claim(ClaimCategory.CONDITION, "Branches on something."),
        _claim(ClaimCategory.INPUT, "Validates `a`."),
        _claim(ClaimCategory.PURPOSE, "Adds numbers."),
    ]

    outcomes = run_deterministic_checks(claims, context=context)

    assert [o.status for o in outcomes] == ["passed", "passed", "not_applicable"]
