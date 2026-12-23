"""Unit tests for app/services/semantic/claim_verification.py (Layer 3).

No DB session needed: FunctionContext and Node are constructed directly
in memory, and MockLLMProvider stands in for a real provider (mirrors
tests/test_semantic_generation.py's conventions).
"""
import json

from app.core.config import Settings
from app.models.enums import ClaimCategory, EvidenceClassification, NodeType
from app.models.node import Node
from app.schemas.semantic import ExplanationClaimDraft
from app.services.llm.errors import LLMProviderError
from app.services.semantic.claim_verification import SYSTEM_PROMPT, build_request, run_claim_verification
from app.services.semantic.function_context import FunctionContext

from tests.fixtures.mock_llm import MockLLMProvider, make_text_response


def _settings(**overrides) -> Settings:
    defaults = {"llm_model": "mock-model", "llm_max_retries": 0}
    defaults.update(overrides)
    return Settings(**defaults)


def _node():
    return Node(type=NodeType.FUNCTION, name="add", metadata_={"parameters": ["a", "b"]})


def _context():
    return FunctionContext(
        node=_node(),
        relative_path="app.py",
        start_line=1,
        end_line=2,
        source_text="def add(a, b):\n    return a + b\n",
        module_docstring=None,
        parent_class_name=None,
        parent_class_docstring=None,
        structural_facts=(),
        outgoing_calls=(),
        incoming_calls=(),
        imports=(),
    )


def _claim(category=ClaimCategory.PURPOSE, text="Adds two numbers together."):
    return ExplanationClaimDraft(
        category=category,
        text=text,
        evidence_classification=EvidenceClassification.CONFIRMED_BY_CODE,
        evidence_references=[],
    )


def _verification_response(items: list[dict]) -> str:
    return json.dumps({"verifications": items})


def test_run_claim_verification_returns_parsed_result_on_success():
    claims = [_claim()]
    provider = MockLLMProvider(
        [make_text_response(_verification_response([{"claim_index": 0, "verdict": "supported", "notes": "matches source"}]))]
    )

    result = run_claim_verification(provider, claims, node=_node(), function_context=_context(), settings=_settings())

    assert result is not None
    assert len(result.verifications) == 1
    assert result.verifications[0].verdict == "supported"
    assert result.verifications[0].claim_index == 0
    assert provider.call_count == 1


def test_run_claim_verification_reports_contradicted_verdict():
    claims = [_claim(category=ClaimCategory.ERROR_HANDLING, text="Raises `ValueError` on negative input.")]
    provider = MockLLMProvider(
        [
            make_text_response(
                _verification_response(
                    [{"claim_index": 0, "verdict": "contradicted", "notes": "no raise statement in source"}]
                )
            )
        ]
    )

    result = run_claim_verification(provider, claims, node=_node(), function_context=_context(), settings=_settings())

    assert result is not None
    assert result.verifications[0].verdict == "contradicted"


def test_run_claim_verification_handles_multiple_claims_in_one_call():
    claims = [_claim(text="Claim A."), _claim(text="Claim B.")]
    provider = MockLLMProvider(
        [
            make_text_response(
                _verification_response(
                    [
                        {"claim_index": 0, "verdict": "supported", "notes": ""},
                        {"claim_index": 1, "verdict": "unsupported", "notes": "not enough evidence"},
                    ]
                )
            )
        ]
    )

    result = run_claim_verification(provider, claims, node=_node(), function_context=_context(), settings=_settings())

    assert result is not None
    assert len(result.verifications) == 2
    assert provider.call_count == 1


def test_run_claim_verification_returns_none_on_provider_failure_without_raising():
    claims = [_claim()]
    provider = MockLLMProvider([LLMProviderError("simulated provider outage")])

    result = run_claim_verification(provider, claims, node=_node(), function_context=_context(), settings=_settings())

    assert result is None


def test_run_claim_verification_returns_none_on_malformed_response():
    claims = [_claim()]
    provider = MockLLMProvider([make_text_response("not json at all")])

    result = run_claim_verification(provider, claims, node=_node(), function_context=_context(), settings=_settings())

    assert result is None


def test_system_prompt_instructs_version_constraint_is_same_package_identity():
    """Guards against the real false contradiction observed in production:
    the verifier treated a claim naming a bare package (e.g. "check-manifest")
    as contradicted by source that installs it with a version constraint
    (e.g. "check-manifest >= 0.42"), which is the same package.
    """
    assert "version-constrained" in SYSTEM_PROMPT.lower() or "version constraint" in SYSTEM_PROMPT.lower()
    assert "check-manifest" in SYSTEM_PROMPT


def test_system_prompt_instructs_not_to_contradict_on_entity_type_wording_alone():
    """Guards against the real false contradiction observed in production:
    the verifier contradicted a "called by the 'tests' module" claim even
    though the call direction was correct and the facts never told it
    whether the caller was a function, method, or module.
    """
    assert "node_type" in SYSTEM_PROMPT
    assert "module" in SYSTEM_PROMPT.lower()


def test_system_prompt_instructs_incoming_calls_means_the_caller_calls_this_function():
    """Guards against a real false contradiction observed in production:
    the verifier read an "incoming_calls" entry for 'tests' and reasoned
    "'tests' is called by this function, not the other way around" —
    reversing the direction. incoming_calls means the OPPOSITE: the listed
    entry calls this function.
    """
    assert "incoming_calls" in SYSTEM_PROMPT
    assert "outgoing_calls" in SYSTEM_PROMPT
    assert "reverse" in SYSTEM_PROMPT.lower() or "not that this function calls" in SYSTEM_PROMPT.lower()


def test_build_request_includes_node_type_in_relationship_facts():
    from app.services.semantic.function_context import CallerReference

    node = _node()
    context = FunctionContext(
        node=node,
        relative_path="app.py",
        start_line=1,
        end_line=2,
        source_text="def add(a, b):\n    return a + b\n",
        module_docstring=None,
        parent_class_name=None,
        parent_class_docstring=None,
        structural_facts=(),
        outgoing_calls=(),
        incoming_calls=(CallerReference(node_id=node.id, qualified_name="tests", relative_path="noxfile.py", node_type="function"),),
        imports=(),
    )
    claim = _claim(category=ClaimCategory.RELATIONSHIP, text="This function is called by the 'tests' module.")
    request = build_request([claim], node=node, function_context=context, settings=_settings())
    user_message = request.messages[-1]
    assert '"node_type": "function"' in user_message.content
