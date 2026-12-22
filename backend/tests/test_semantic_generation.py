"""DB-backed tests for app/services/semantic/generation.py: the
orchestration of prompt -> provider -> structured validation -> source-
reference validation -> persistence, using MockLLMProvider so no network
access or real model is required.
"""
import json

import pytest

from app.core.config import Settings
from app.models import AnalysisJob, AnalysisJobStatus, Node, NodeType, Repository
from app.models.enums import SemanticValidationStatus
from app.models.semantic_explanation import SemanticExplanation
from app.services.llm.errors import LLMProviderError
from app.services.semantic.generation import GenerationError, generate_explanation
from tests.fixtures.mock_llm import MockLLMProvider, make_text_response

COMMIT_SHA = "cafebabecafebabecafebabecafebabecafebabe"


def _make_repository(db_session, slug: str) -> Repository:
    owner, name = slug.split("/")
    repository = Repository(url=f"https://github.com/{owner}/{name}", owner=owner, name=name, slug=slug)
    db_session.add(repository)
    db_session.flush()
    return repository


def _make_job(db_session, repository: Repository, commit_sha: str | None = COMMIT_SHA) -> AnalysisJob:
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
            "docstring": "Adds two numbers together.",
        },
    )
    db_session.add(node)
    db_session.flush()
    return node


def _valid_draft_json(*, file_path="app.py", symbol="add", start_line=1, end_line=3) -> str:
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
            ]
        }
    )


def _settings(**overrides) -> Settings:
    defaults = {"llm_model": "mock-model", "llm_max_retries": 2}
    defaults.update(overrides)
    return Settings(**defaults)


def test_generate_explanation_persists_valid_explanation_as_current(db_session):
    repository = _make_repository(db_session, "octocat/valid")
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    provider = MockLLMProvider([make_text_response(_valid_draft_json(), input_tokens=50, output_tokens=20)])

    explanation = generate_explanation(
        db_session, node=node, job=job, repository=repository, provider=provider, settings=_settings()
    )

    assert explanation.validation_status == SemanticValidationStatus.VALID
    assert explanation.is_current is True
    assert explanation.validation_errors == []
    assert len(explanation.claims) == 2
    assert explanation.input_tokens == 50
    assert explanation.output_tokens == 20
    assert provider.call_count == 1


def test_generate_explanation_each_claim_carries_its_own_evidence_classification(db_session):
    repository = _make_repository(db_session, "octocat/perclaim")
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    provider = MockLLMProvider([make_text_response(_valid_draft_json())])

    explanation = generate_explanation(
        db_session, node=node, job=job, repository=repository, provider=provider, settings=_settings()
    )

    classifications = {claim.category.value: claim.evidence_classification.value for claim in explanation.claims}
    assert classifications["purpose"] == "documented"
    assert classifications["behavior"] == "confirmed_by_code"


def test_generate_explanation_raises_when_job_has_no_commit_sha(db_session):
    repository = _make_repository(db_session, "octocat/nocommit")
    job = _make_job(db_session, repository, commit_sha=None)
    node = _make_node(db_session, job, repository)
    provider = MockLLMProvider([])

    with pytest.raises(GenerationError):
        generate_explanation(
            db_session, node=node, job=job, repository=repository, provider=provider, settings=_settings()
        )
    assert provider.call_count == 0


def test_generate_explanation_rejects_mismatched_commit_sha_without_calling_provider(db_session):
    repository = _make_repository(db_session, "octocat/badcommit")
    job = _make_job(db_session, repository, commit_sha=COMMIT_SHA)
    node = _make_node(db_session, job, repository)
    provider = MockLLMProvider([])

    explanation = generate_explanation(
        db_session,
        node=node,
        job=job,
        repository=repository,
        provider=provider,
        settings=_settings(),
        commit_sha="0000000000000000000000000000000000000000",
    )

    assert explanation.validation_status == SemanticValidationStatus.REJECTED_SOURCE_REFERENCE
    assert explanation.is_current is False
    assert provider.call_count == 0
    assert "commit_sha" in explanation.validation_errors[0]


def test_generate_explanation_provider_error_persists_provider_error_status(db_session):
    repository = _make_repository(db_session, "octocat/providerdown")
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    provider = MockLLMProvider([LLMProviderError("down")] * 3)

    explanation = generate_explanation(
        db_session,
        node=node,
        job=job,
        repository=repository,
        provider=provider,
        settings=_settings(llm_max_retries=2),
    )

    assert explanation.validation_status == SemanticValidationStatus.PROVIDER_ERROR
    assert explanation.is_current is False
    assert provider.call_count == 3


def test_generate_explanation_timeout_persists_provider_error_status(db_session):
    from app.services.llm.errors import LLMTimeoutError

    repository = _make_repository(db_session, "octocat/timeout")
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    provider = MockLLMProvider([LLMTimeoutError("timed out")] * 3)

    explanation = generate_explanation(
        db_session, node=node, job=job, repository=repository, provider=provider, settings=_settings(llm_max_retries=2)
    )

    assert explanation.validation_status == SemanticValidationStatus.PROVIDER_ERROR


def test_generate_explanation_invalid_json_persists_rejected_schema(db_session):
    repository = _make_repository(db_session, "octocat/badjson")
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    provider = MockLLMProvider([make_text_response("not valid json")] * 3)

    explanation = generate_explanation(
        db_session, node=node, job=job, repository=repository, provider=provider, settings=_settings(llm_max_retries=2)
    )

    assert explanation.validation_status == SemanticValidationStatus.REJECTED_SCHEMA
    assert explanation.is_current is False
    assert provider.call_count == 3


def test_generate_explanation_transient_failure_then_valid_response_succeeds(db_session):
    repository = _make_repository(db_session, "octocat/retrythensucceed")
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    provider = MockLLMProvider([LLMProviderError("flaky"), make_text_response(_valid_draft_json())])

    explanation = generate_explanation(
        db_session, node=node, job=job, repository=repository, provider=provider, settings=_settings(llm_max_retries=2)
    )

    assert explanation.validation_status == SemanticValidationStatus.VALID
    assert provider.call_count == 2


def test_generate_explanation_missing_evidence_persists_rejected_evidence(db_session):
    repository = _make_repository(db_session, "octocat/missingevidence")
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    draft = json.dumps(
        {
            "claims": [
                {
                    "category": "purpose",
                    "text": "Adds two numbers.",
                    "evidence_classification": "documented",
                    "evidence_references": [],
                },
                {
                    "category": "behavior",
                    "text": "Returns the sum.",
                    "evidence_classification": "unknown",
                    "evidence_references": [],
                },
            ]
        }
    )
    provider = MockLLMProvider([make_text_response(draft)])

    explanation = generate_explanation(
        db_session, node=node, job=job, repository=repository, provider=provider, settings=_settings()
    )

    assert explanation.validation_status == SemanticValidationStatus.REJECTED_EVIDENCE
    assert explanation.is_current is False
    assert any("cites no evidence" in e for e in explanation.validation_errors)


def test_generate_explanation_invalid_source_reference_persists_rejected_source_reference(db_session):
    repository = _make_repository(db_session, "octocat/badreference")
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    provider = MockLLMProvider([make_text_response(_valid_draft_json(file_path="does_not_exist.py"))])

    explanation = generate_explanation(
        db_session, node=node, job=job, repository=repository, provider=provider, settings=_settings()
    )

    assert explanation.validation_status == SemanticValidationStatus.REJECTED_SOURCE_REFERENCE
    assert explanation.is_current is False
    assert any("does not exist" in e for e in explanation.validation_errors)


def test_generate_explanation_regeneration_supersedes_previous_current_row(db_session):
    repository = _make_repository(db_session, "octocat/regenerate")
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)

    provider_1 = MockLLMProvider([make_text_response(_valid_draft_json())])
    first = generate_explanation(
        db_session, node=node, job=job, repository=repository, provider=provider_1, settings=_settings()
    )
    assert first.is_current is True

    provider_2 = MockLLMProvider([make_text_response(_valid_draft_json())])
    second = generate_explanation(
        db_session, node=node, job=job, repository=repository, provider=provider_2, settings=_settings()
    )
    assert second.is_current is True

    db_session.refresh(first)
    assert first.is_current is False
    assert first.id != second.id

    all_rows = db_session.query(SemanticExplanation).filter(SemanticExplanation.target_node_id == node.id).all()
    assert len(all_rows) == 2
    current_rows = [row for row in all_rows if row.is_current]
    assert len(current_rows) == 1


def test_generate_explanation_failed_regeneration_does_not_disturb_previous_valid_current_row(db_session):
    repository = _make_repository(db_session, "octocat/failedregeneration")
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)

    provider_1 = MockLLMProvider([make_text_response(_valid_draft_json())])
    first = generate_explanation(
        db_session, node=node, job=job, repository=repository, provider=provider_1, settings=_settings()
    )
    assert first.is_current is True

    provider_2 = MockLLMProvider([LLMProviderError("down")] * 3)
    second = generate_explanation(
        db_session, node=node, job=job, repository=repository, provider=provider_2, settings=_settings(llm_max_retries=2)
    )
    assert second.validation_status == SemanticValidationStatus.PROVIDER_ERROR
    assert second.is_current is False

    db_session.refresh(first)
    assert first.is_current is True


def test_generate_explanation_cost_is_none_when_model_pricing_is_unknown(db_session):
    repository = _make_repository(db_session, "octocat/unknownpricing")
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    provider = MockLLMProvider([make_text_response(_valid_draft_json(), input_tokens=100, output_tokens=50)])

    explanation = generate_explanation(
        db_session, node=node, job=job, repository=repository, provider=provider, settings=_settings(llm_model="mock-model")
    )

    assert explanation.estimated_cost_usd is None


def test_generate_explanation_cost_is_estimated_for_known_priced_model(db_session):
    repository = _make_repository(db_session, "octocat/knownpricing")
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    provider = MockLLMProvider(
        [make_text_response(_valid_draft_json(), model="claude-3-5-haiku-20241022", input_tokens=1000, output_tokens=1000)]
    )

    explanation = generate_explanation(
        db_session,
        node=node,
        job=job,
        repository=repository,
        provider=provider,
        settings=_settings(llm_model="claude-3-5-haiku-20241022"),
    )

    assert explanation.estimated_cost_usd is not None
    assert explanation.estimated_cost_usd > 0


def test_generate_explanation_never_fabricates_tokens_when_provider_omits_usage(db_session):
    from app.services.llm.types import LLMResponse, LLMUsage

    repository = _make_repository(db_session, "octocat/nousage")
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    response = LLMResponse(
        text=_valid_draft_json(), usage=LLMUsage(input_tokens=None, output_tokens=None), model="mock-model", provider="mock"
    )
    provider = MockLLMProvider([response])

    explanation = generate_explanation(
        db_session, node=node, job=job, repository=repository, provider=provider, settings=_settings()
    )

    assert explanation.input_tokens is None
    assert explanation.output_tokens is None
    assert explanation.estimated_cost_usd is None
