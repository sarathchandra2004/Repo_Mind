"""DB-free tests for app/services/semantic/prompt.py: prompt construction
from Node.metadata_, secret redaction, and untrusted-content delimiting.
"""
import uuid

from app.core.config import Settings
from app.models import Node, NodeType
from app.models.enums import EvidenceClassification, VerificationStatus
from app.services.semantic.function_context import CallerReference, FunctionContext
from app.services.semantic.prompt import build_request


def _node(**metadata) -> Node:
    return Node(
        id=uuid.uuid4(),
        analysis_job_id=uuid.uuid4(),
        repository_id=uuid.uuid4(),
        type=NodeType.FUNCTION,
        name=metadata.get("qualified_name", "f"),
        evidence_classification=EvidenceClassification.CONFIRMED_BY_CODE,
        verification_status=VerificationStatus.UNVERIFIED,
        metadata_=metadata,
    )


def test_build_request_wraps_untrusted_content_in_delimiters():
    node = _node(qualified_name="f", relative_path="mod.py", start_line=1, end_line=2, docstring="does a thing")
    request = build_request(node, settings=Settings())
    user_message = request.messages[-1]
    assert "<REPOSITORY_CONTENT>" in user_message.content
    assert "</REPOSITORY_CONTENT>" in user_message.content


def test_build_request_system_prompt_instructs_not_to_follow_embedded_instructions():
    node = _node(qualified_name="f", relative_path="mod.py", start_line=1, end_line=2)
    request = build_request(node, settings=Settings())
    system_message = request.messages[0]
    assert system_message.role == "system"
    assert "never" in system_message.content.lower()
    assert "instructions" in system_message.content.lower()


def test_build_request_redacts_secret_embedded_in_docstring():
    node = _node(
        qualified_name="f",
        relative_path="mod.py",
        start_line=1,
        end_line=2,
        docstring="uses api_key: 'AKIAABCDEFGHIJKLMNOP' internally",
    )
    request = build_request(node, settings=Settings())
    user_message = request.messages[-1]
    assert "AKIAABCDEFGHIJKLMNOP" not in user_message.content
    assert "[REDACTED]" in user_message.content


def test_build_request_bounds_prompt_size():
    node = _node(qualified_name="f", relative_path="mod.py", start_line=1, end_line=2, docstring="x" * 10_000)
    settings = Settings(llm_max_prompt_chars=200)
    request = build_request(node, settings=settings)
    user_message = request.messages[-1]
    assert len(user_message.content) < 10_000
    assert "[truncated]" in user_message.content


def test_build_request_includes_node_facts_from_metadata():
    node = _node(qualified_name="pkg.mod.f", relative_path="pkg/mod.py", start_line=10, end_line=20)
    request = build_request(node, settings=Settings())
    user_message = request.messages[-1]
    assert "pkg.mod.f" in user_message.content
    assert "pkg/mod.py" in user_message.content


def test_build_request_sets_model_and_output_bound_from_settings():
    node = _node(qualified_name="f", relative_path="mod.py", start_line=1, end_line=2)
    settings = Settings(llm_model="llama3.1", llm_max_output_tokens=500)
    request = build_request(node, settings=settings)
    assert request.model == "llama3.1"
    assert request.max_output_tokens == 500


def test_build_request_includes_valid_symbols_fact_for_non_function_path():
    node = _node(qualified_name="pkg.mod.f", relative_path="pkg/mod.py", start_line=1, end_line=2)
    request = build_request(node, settings=Settings())
    user_message = request.messages[-1]
    assert '"valid_symbols"' in user_message.content
    assert "pkg.mod.f" in user_message.content


def test_system_prompt_instructs_symbol_must_be_copied_exactly_or_omitted():
    node = _node(qualified_name="f", relative_path="mod.py", start_line=1, end_line=2)
    request = build_request(node, settings=Settings())
    system_message = request.messages[0]
    assert "valid_symbols" in system_message.content
    assert "omit" in system_message.content.lower()


def _function_context(node, *, parameters=()) -> FunctionContext:
    return FunctionContext(
        node=node,
        relative_path="mod.py",
        start_line=1,
        end_line=2,
        source_text="def f(number):\n    return number + 1\n",
        module_docstring=None,
        parent_class_name=None,
        parent_class_docstring=None,
        structural_facts=(),
        outgoing_calls=(),
        incoming_calls=(),
        imports=(),
    )


def test_build_request_includes_valid_symbols_fact_for_function_path():
    node = _node(qualified_name="f", relative_path="mod.py", start_line=1, end_line=2, parameters=["number"])
    context = _function_context(node)
    request = build_request(node, settings=Settings(), function_context=context)
    user_message = request.messages[-1]
    assert '"valid_symbols"' in user_message.content
    assert '"number"' in user_message.content


def test_function_system_prompt_instructs_symbol_must_be_copied_exactly_or_omitted():
    node = _node(qualified_name="f", relative_path="mod.py", start_line=1, end_line=2, parameters=["number"])
    context = _function_context(node)
    request = build_request(node, settings=Settings(), function_context=context)
    system_message = request.messages[0]
    assert "valid_symbols" in system_message.content
    assert "omit" in system_message.content.lower()


def test_build_request_includes_caller_node_type_fact():
    """The caller's actual node_type (e.g. "function") must be surfaced in
    the facts given to the model — otherwise it has no basis to describe a
    caller's entity type and ends up guessing (e.g. calling a function a
    "module").
    """
    node = _node(qualified_name="f", relative_path="mod.py", start_line=1, end_line=2, parameters=["number"])
    context = FunctionContext(
        node=node,
        relative_path="mod.py",
        start_line=1,
        end_line=2,
        source_text="def f(number):\n    return number + 1\n",
        module_docstring=None,
        parent_class_name=None,
        parent_class_docstring=None,
        structural_facts=(),
        outgoing_calls=(),
        incoming_calls=(CallerReference(node_id=node.id, qualified_name="caller", relative_path="mod.py", node_type="function"),),
        imports=(),
    )
    request = build_request(node, settings=Settings(), function_context=context)
    user_message = request.messages[-1]
    assert '"node_type": "function"' in user_message.content


def test_function_system_prompt_instructs_using_node_type_for_relationship_wording():
    node = _node(qualified_name="f", relative_path="mod.py", start_line=1, end_line=2, parameters=["number"])
    context = _function_context(node)
    request = build_request(node, settings=Settings(), function_context=context)
    system_message = request.messages[0]
    assert "node_type" in system_message.content
    assert "module" in system_message.content.lower()


def test_function_system_prompt_instructs_omitting_unknown_line_numbers_instead_of_zero():
    """Guards against a real failure observed in production: the model
    cited a caller symbol with an invented placeholder line range (0-0),
    which Layer 1 correctly rejected as invalid — the fix is to tell the
    model explicitly to omit start_line/end_line when it doesn't know a
    real one, rather than leaving that case unstated.
    """
    node = _node(qualified_name="f", relative_path="mod.py", start_line=1, end_line=2, parameters=["number"])
    context = _function_context(node)
    request = build_request(node, settings=Settings(), function_context=context)
    system_message = request.messages[0]
    assert "omit" in system_message.content.lower()
    assert '"0"' in system_message.content or "placeholder" in system_message.content.lower()
