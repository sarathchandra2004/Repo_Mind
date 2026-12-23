"""End-to-end tests for generate_explanation() when a FunctionContext is
supplied — Phase 3B's Layers 2-4 running on top of Phase 3A's existing
generation/validation path (tests/test_semantic_generation.py covers the
function_context=None, Phase-3A-unchanged behavior).

Each scenario that reaches Layer 3 must queue TWO MockLLMProvider
responses: the draft-generation call and the claim-verification call are
separate generate_structured() invocations over the same provider.
"""
import json

from app.core.config import Settings
from app.models import AnalysisJob, AnalysisJobStatus, Node, NodeType, Repository
from app.models.enums import (
    EvidenceClassification,
    ResolutionStatus,
    SemanticValidationStatus,
    StructuralFactType,
    VerificationStatus,
)
from app.models.structural_fact import StructuralFact
from app.services.llm.errors import LLMProviderError
from app.services.semantic.generation import generate_explanation
from app.services.semantic.function_context import CalleeReference, FunctionContext
from tests.fixtures.mock_llm import MockLLMProvider, make_text_response

COMMIT_SHA = "cafebabecafebabecafebabecafebabecafebabe"


def _make_repository(db_session, slug="octocat/verify") -> Repository:
    owner, name = slug.split("/")
    repository = Repository(url=f"https://github.com/{owner}/{name}", owner=owner, name=name, slug=slug)
    db_session.add(repository)
    db_session.flush()
    return repository


def _make_job(db_session, repository, commit_sha=COMMIT_SHA) -> AnalysisJob:
    job = AnalysisJob(repository_id=repository.id, status=AnalysisJobStatus.ANALYZING_STRUCTURE, commit_sha=commit_sha)
    db_session.add(job)
    db_session.flush()
    return job


def _make_node(db_session, job, repository, *, qualified_name="add", relative_path="app.py", start_line=1, end_line=3):
    node = Node(
        analysis_job_id=job.id,
        repository_id=repository.id,
        type=NodeType.FUNCTION,
        name=qualified_name,
        metadata_={
            "qualified_name": qualified_name,
            "relative_path": relative_path,
            "start_line": start_line,
            "end_line": end_line,
            "parameters": ["a", "b"],
            "docstring": "Adds two numbers together.",
        },
    )
    db_session.add(node)
    db_session.flush()
    return node


def _context(node, *, structural_facts=()):
    return FunctionContext(
        node=node,
        relative_path="app.py",
        start_line=1,
        end_line=3,
        source_text="def add(a, b):\n    return a + b\n",
        module_docstring=None,
        parent_class_name=None,
        parent_class_docstring=None,
        structural_facts=tuple(structural_facts),
        outgoing_calls=(),
        incoming_calls=(),
        imports=(),
    )


def _draft_json(*, file_path="app.py", symbol="add", start_line=1, end_line=3, error_handling_text="Raises `ValueError` on bad input."):
    return json.dumps(
        {
            "claims": [
                {
                    "category": "purpose",
                    "text": "Adds two numbers together.",
                    "evidence_classification": "documented",
                    "evidence_references": [
                        {"file_path": file_path, "start_line": start_line, "end_line": end_line, "symbol": symbol}
                    ],
                },
                {
                    "category": "behavior",
                    "text": "Returns the sum of its two arguments.",
                    "evidence_classification": "confirmed_by_code",
                    "evidence_references": [{"file_path": file_path, "symbol": symbol}],
                },
                {
                    "category": "error_handling",
                    "text": error_handling_text,
                    "evidence_classification": "confirmed_by_code",
                    "evidence_references": [{"file_path": file_path, "symbol": symbol}],
                },
            ]
        }
    )


def _verification_json(verifications):
    return json.dumps({"verifications": verifications})


def _settings(**overrides) -> Settings:
    defaults = {"llm_model": "mock-model", "llm_max_retries": 0}
    defaults.update(overrides)
    return Settings(**defaults)


def test_layer2_contradiction_downgrades_claim_without_a_matching_raise_fact(db_session):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    context = _context(node, structural_facts=())  # no raise/try fact at all
    provider = MockLLMProvider(
        [
            make_text_response(_draft_json()),
            make_text_response(_verification_json([{"claim_index": 2, "verdict": "unsupported", "notes": ""}])),
        ]
    )

    explanation = generate_explanation(
        db_session, node=node, job=job, repository=repository, provider=provider,
        settings=_settings(), function_context=context,
    )

    assert explanation.validation_status == SemanticValidationStatus.VALID
    error_claim = next(c for c in explanation.claims if c.category.value == "error_handling")
    assert error_claim.verification_status == VerificationStatus.CONTRADICTED
    assert error_claim.evidence_classification == EvidenceClassification.INFERRED
    assert error_claim.llm_evidence_classification == EvidenceClassification.CONFIRMED_BY_CODE
    assert provider.call_count == 2


def test_layer2_pass_and_layer3_support_marks_auto_validated(db_session):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    fact = StructuralFact(
        analysis_job_id=job.id, repository_id=repository.id, node_id=node.id,
        fact_type=StructuralFactType.RAISE, start_line=2, end_line=2, expression="ValueError('bad input')",
    )
    context = _context(node, structural_facts=[fact])
    provider = MockLLMProvider(
        [
            make_text_response(_draft_json()),
            make_text_response(_verification_json([{"claim_index": 2, "verdict": "supported", "notes": "matches raise fact"}])),
        ]
    )

    explanation = generate_explanation(
        db_session, node=node, job=job, repository=repository, provider=provider,
        settings=_settings(), function_context=context,
    )

    error_claim = next(c for c in explanation.claims if c.category.value == "error_handling")
    assert error_claim.verification_status == VerificationStatus.AUTO_VALIDATED
    assert error_claim.evidence_classification == EvidenceClassification.CONFIRMED_BY_CODE
    assert error_claim.llm_evidence_classification is None


def test_layer3_contradiction_alone_downgrades_even_when_layer2_has_no_rule(db_session):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    # purpose/behavior have no Layer 2 rule at all; Layer 3 alone must be able to downgrade them.
    context = _context(node, structural_facts=())
    provider = MockLLMProvider(
        [
            make_text_response(_draft_json()),
            make_text_response(
                _verification_json(
                    [
                        {"claim_index": 0, "verdict": "contradicted", "notes": "docstring does not actually say this"},
                        {"claim_index": 1, "verdict": "supported", "notes": ""},
                        {"claim_index": 2, "verdict": "unsupported", "notes": ""},
                    ]
                )
            ),
        ]
    )

    explanation = generate_explanation(
        db_session, node=node, job=job, repository=repository, provider=provider,
        settings=_settings(), function_context=context,
    )

    purpose_claim = next(c for c in explanation.claims if c.category.value == "purpose")
    assert purpose_claim.verification_status == VerificationStatus.CONTRADICTED
    assert purpose_claim.evidence_classification == EvidenceClassification.INFERRED


def test_layer3_provider_failure_does_not_block_persistence_leaves_layer2_status(db_session):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    context = _context(node, structural_facts=())  # Layer 2 contradicts error_handling claim
    provider = MockLLMProvider(
        [
            make_text_response(_draft_json()),
            LLMProviderError("simulated transport failure"),
        ]
    )

    explanation = generate_explanation(
        db_session, node=node, job=job, repository=repository, provider=provider,
        settings=_settings(), function_context=context,
    )

    assert explanation.validation_status == SemanticValidationStatus.VALID
    error_claim = next(c for c in explanation.claims if c.category.value == "error_handling")
    # Layer 2 alone still contradicts (no raise fact present), even though Layer 3 produced nothing.
    assert error_claim.verification_status == VerificationStatus.CONTRADICTED
    assert provider.call_count == 2


def test_citation_naming_a_real_parameter_passes_layer1_and_reaches_layer2(db_session):
    """Regression test for the root cause this fix addresses: a citation
    naming a parameter the model was actually given (not a registered
    AST qualified_name) must pass Layer 1 and let Layers 2-4 run, rather
    than being rejected as an unknown symbol."""
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)  # parameters=["a", "b"]
    context = _context(node, structural_facts=())
    provider = MockLLMProvider(
        [
            make_text_response(_draft_json(symbol="a")),
            make_text_response(_verification_json([{"claim_index": 2, "verdict": "supported", "notes": ""}])),
        ]
    )

    explanation = generate_explanation(
        db_session, node=node, job=job, repository=repository, provider=provider,
        settings=_settings(), function_context=context,
    )

    assert explanation.validation_status == SemanticValidationStatus.VALID
    assert provider.call_count == 2


def test_citation_naming_a_real_call_target_passes_layer1(db_session):
    """A citation naming an unresolved outgoing call target (e.g. a
    method on a parameter object) is a real fact the model was given —
    it must be accepted, not rejected as fabricated."""
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    call = CalleeReference(
        qualified_name=None,
        target_reference="session.install",
        resolution_status=ResolutionStatus.UNRESOLVED,
        start_line=2,
        end_line=2,
    )
    context = FunctionContext(
        node=node, relative_path="app.py", start_line=1, end_line=3,
        source_text="def add(a, b):\n    return a + b\n",
        module_docstring=None, parent_class_name=None, parent_class_docstring=None,
        structural_facts=(), outgoing_calls=(call,), incoming_calls=(), imports=(),
    )
    provider = MockLLMProvider(
        [
            make_text_response(_draft_json(symbol="session.install")),
            make_text_response(_verification_json([{"claim_index": 2, "verdict": "supported", "notes": ""}])),
        ]
    )

    explanation = generate_explanation(
        db_session, node=node, job=job, repository=repository, provider=provider,
        settings=_settings(), function_context=context,
    )

    assert explanation.validation_status == SemanticValidationStatus.VALID


def test_fabricated_symbol_is_still_rejected_even_with_function_context(db_session):
    """Widening the vocabulary to cover real given facts must never let a
    genuinely invented symbol slip through — e.g. a sub-expression like
    "a + b" that was never handed to the model as a named fact anywhere."""
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    context = _context(node, structural_facts=())
    provider = MockLLMProvider([make_text_response(_draft_json(symbol="a + b"))])

    explanation = generate_explanation(
        db_session, node=node, job=job, repository=repository, provider=provider,
        settings=_settings(), function_context=context,
    )

    assert explanation.validation_status == SemanticValidationStatus.REJECTED_SOURCE_REFERENCE
    assert provider.call_count == 1
    for claim in explanation.claims:
        assert claim.verification_status == VerificationStatus.UNVERIFIED


def test_rejected_claims_never_run_verification_layers(db_session):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    context = _context(node, structural_facts=())
    bad_draft = json.dumps(
        {
            "claims": [
                {
                    "category": "purpose",
                    "text": "Adds two numbers together.",
                    "evidence_classification": "documented",
                    "evidence_references": [{"file_path": "nonexistent.py", "symbol": "add"}],
                },
                {
                    "category": "behavior",
                    "text": "Returns the sum of its two arguments.",
                    "evidence_classification": "confirmed_by_code",
                    "evidence_references": [{"file_path": "app.py", "symbol": "add"}],
                },
            ]
        }
    )
    provider = MockLLMProvider([make_text_response(bad_draft)])

    explanation = generate_explanation(
        db_session, node=node, job=job, repository=repository, provider=provider,
        settings=_settings(), function_context=context,
    )

    assert explanation.validation_status == SemanticValidationStatus.REJECTED_SOURCE_REFERENCE
    assert provider.call_count == 1
    for claim in explanation.claims:
        assert claim.verification_status == VerificationStatus.UNVERIFIED
