"""DB-free tests for app/services/semantic/prompt.py: prompt construction
from Node.metadata_, secret redaction, and untrusted-content delimiting.
"""
import uuid

from app.core.config import Settings
from app.models import Node, NodeType
from app.models.enums import EvidenceClassification, VerificationStatus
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
