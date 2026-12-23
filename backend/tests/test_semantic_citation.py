"""DB-free tests for app/services/semantic/citation.py: the closed,
deterministic vocabulary of `symbol` strings a generation request for one
node is allowed to cite.

This is the fix for the root cause documented in citation.py's own
docstring — Layer 1 only ever recognized a parsed AST node's
qualified_name, so a real model citing a parameter, call target, or
import name (all facts it was actually given) was rejected. These tests
pin down exactly what `citable_symbols()` does and does not include, so
the prompt (what the model is told it may cite) and the validator (what
it checks a citation against) can never silently drift apart.
"""
import uuid

from app.models import Node, NodeType
from app.models.enums import EvidenceClassification, ResolutionStatus, VerificationStatus
from app.services.semantic.citation import citable_symbols
from app.services.semantic.function_context import CalleeReference, CallerReference, FunctionContext


def _node(*, name="add", qualified_name="pkg.mod.add", parameters=None) -> Node:
    metadata = {"qualified_name": qualified_name}
    if parameters is not None:
        metadata["parameters"] = parameters
    return Node(
        id=uuid.uuid4(),
        analysis_job_id=uuid.uuid4(),
        repository_id=uuid.uuid4(),
        type=NodeType.FUNCTION,
        name=name,
        evidence_classification=EvidenceClassification.CONFIRMED_BY_CODE,
        verification_status=VerificationStatus.UNVERIFIED,
        metadata_=metadata,
    )


def _context(
    node,
    *,
    parent_class_name=None,
    outgoing_calls=(),
    incoming_calls=(),
    imports=(),
) -> FunctionContext:
    return FunctionContext(
        node=node,
        relative_path="pkg/mod.py",
        start_line=1,
        end_line=3,
        source_text="...",
        module_docstring=None,
        parent_class_name=parent_class_name,
        parent_class_docstring=None,
        structural_facts=(),
        outgoing_calls=tuple(outgoing_calls),
        incoming_calls=tuple(incoming_calls),
        imports=tuple(imports),
    )


def test_includes_own_qualified_name_and_short_name_without_function_context():
    node = _node(name="add", qualified_name="pkg.mod.add")
    symbols = citable_symbols(node)
    assert "pkg.mod.add" in symbols
    assert "add" in symbols


def test_without_function_context_excludes_parameters_and_calls():
    node = _node(parameters=["a", "b"])
    symbols = citable_symbols(node)
    assert "a" not in symbols
    assert "b" not in symbols


def test_includes_parameters_when_function_context_given():
    node = _node(parameters=["number", "session"])
    context = _context(node)
    symbols = citable_symbols(node, context)
    assert "number" in symbols
    assert "session" in symbols


def test_zero_parameter_function_does_not_error_when_parameters_key_absent():
    node = _node(parameters=None)
    context = _context(node)
    symbols = citable_symbols(node, context)
    assert "pkg.mod.add" in symbols


def test_includes_parent_class_name_for_methods():
    node = _node(name="render", qualified_name="pkg.Widget.render")
    context = _context(node, parent_class_name="Widget")
    symbols = citable_symbols(node, context)
    assert "Widget" in symbols


def test_includes_resolved_outgoing_call_qualified_name_and_short_form():
    node = _node()
    call = CalleeReference(
        qualified_name="pkg.util.helper",
        target_reference="pkg.util.helper",
        resolution_status=ResolutionStatus.RESOLVED,
        start_line=5,
        end_line=5,
    )
    context = _context(node, outgoing_calls=[call])
    symbols = citable_symbols(node, context)
    assert "pkg.util.helper" in symbols
    assert "helper" in symbols


def test_includes_unresolved_outgoing_call_target_reference():
    """A real model given an unresolved call (e.g. a method on a
    parameter object like `session.install`) must still be able to cite
    it — resolution_status does not gate citability, since the model was
    shown the target_reference regardless of whether it resolved."""
    node = _node()
    call = CalleeReference(
        qualified_name=None,
        target_reference="session.install",
        resolution_status=ResolutionStatus.UNRESOLVED,
        start_line=5,
        end_line=5,
    )
    context = _context(node, outgoing_calls=[call])
    symbols = citable_symbols(node, context)
    assert "session.install" in symbols
    assert "install" in symbols


def test_includes_incoming_caller_qualified_name():
    node = _node()
    caller = CallerReference(node_id=uuid.uuid4(), qualified_name="pkg.mod.caller", relative_path="pkg/mod.py")
    context = _context(node, incoming_calls=[caller])
    symbols = citable_symbols(node, context)
    assert "pkg.mod.caller" in symbols
    assert "caller" in symbols


def test_includes_import_names_and_short_form():
    node = _node()
    context = _context(node, imports=["os.listdir", "shutil"])
    symbols = citable_symbols(node, context)
    assert "os.listdir" in symbols
    assert "listdir" in symbols
    assert "shutil" in symbols


def test_excludes_free_form_expressions_never_given_as_a_named_fact():
    """A source expression like `number + 1` is not a named fact the
    model was given a string for anywhere in the prompt — it must never
    appear in the citable set no matter what context is supplied. Citing
    it should mean omitting `symbol`, not inventing one."""
    node = _node(parameters=["number"])
    context = _context(node)
    symbols = citable_symbols(node, context)
    assert "number + 1" not in symbols
    assert "number+1" not in symbols
