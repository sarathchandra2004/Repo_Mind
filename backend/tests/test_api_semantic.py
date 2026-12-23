"""Tests for app/api/routes/semantic.py — the Phase 3B enqueue/poll/read
HTTP layer. Mirrors tests/test_api_analysis.py's builder conventions;
job processing itself (process_semantic_job) is covered by
tests/test_semantic_jobs.py, so these tests construct
SemanticGenerationJob/SemanticExplanation rows directly rather than
running a worker.
"""
import uuid
from datetime import datetime, timezone

from app.models import AnalysisJob, AnalysisJobStatus, Node, NodeType, Repository
from app.models.enums import (
    ClaimCategory,
    EvidenceClassification,
    SemanticGenerationJobStatus,
    SemanticValidationStatus,
    VerificationStatus,
)
from app.models.semantic_explanation import SemanticExplanation, SemanticExplanationClaim
from app.models.semantic_generation_job import SemanticGenerationJob
from app.services import workspace
from app.services.llm.errors import LLMProviderError
from app.services.semantic import jobs as jobs_module
from app.services.semantic.jobs import claim_next_semantic_job, process_semantic_job
from tests.fixtures.mock_llm import MockLLMProvider

COMMIT_SHA = "d" * 40


def _make_repository(db_session, slug="octocat/semantic-api") -> Repository:
    owner, name = slug.split("/")
    repository = Repository(url=f"https://github.com/{owner}/{name}", owner=owner, name=name, slug=slug)
    db_session.add(repository)
    db_session.flush()
    return repository


def _make_job(db_session, repository, commit_sha=COMMIT_SHA) -> AnalysisJob:
    job = AnalysisJob(
        repository_id=repository.id, status=AnalysisJobStatus.READY, analyzer_version="ast-v1", commit_sha=commit_sha
    )
    db_session.add(job)
    db_session.flush()
    return job


def _make_node(db_session, job, repository, *, node_type=NodeType.FUNCTION, name="add") -> Node:
    node = Node(
        analysis_job_id=job.id,
        repository_id=repository.id,
        type=node_type,
        name=name,
        metadata_={"qualified_name": name},
    )
    db_session.add(node)
    db_session.flush()
    return node


def test_request_explanation_enqueues_queued_job(client, db_session):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    db_session.commit()

    response = client.post(f"/api/v1/nodes/{node.id}/explanations")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "queued"
    assert body["target_node_id"] == str(node.id)
    assert body["requested_commit_sha"] == COMMIT_SHA


def test_request_explanation_unknown_node_returns_404(client):
    response = client.post(f"/api/v1/nodes/{uuid.uuid4()}/explanations")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "node_not_found"


def test_request_explanation_rejects_non_function_method_node(client, db_session):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository, node_type=NodeType.CLASS, name="Widget")
    db_session.commit()

    response = client.post(f"/api/v1/nodes/{node.id}/explanations")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "unsupported_node_type"


def test_request_explanation_dedupes_second_call(client, db_session):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    db_session.commit()

    first = client.post(f"/api/v1/nodes/{node.id}/explanations").json()
    second = client.post(f"/api/v1/nodes/{node.id}/explanations").json()

    assert first["id"] == second["id"]


def test_get_explanation_job_status_poll(client, db_session):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    db_session.commit()

    enqueue_response = client.post(f"/api/v1/nodes/{node.id}/explanations").json()
    job_id = enqueue_response["id"]

    response = client.get(f"/api/v1/nodes/{node.id}/explanations/jobs/{job_id}")

    assert response.status_code == 200
    assert response.json()["id"] == job_id
    assert response.json()["status"] == "queued"


def test_get_explanation_job_unknown_job_id_returns_404(client, db_session):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    db_session.commit()

    response = client.get(f"/api/v1/nodes/{node.id}/explanations/jobs/{uuid.uuid4()}")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "semantic_generation_job_not_found"


def test_get_explanation_job_belonging_to_different_node_returns_404(client, db_session):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node_a = _make_node(db_session, job, repository, name="a")
    node_b = _make_node(db_session, job, repository, name="b")
    db_session.commit()

    generation_job = SemanticGenerationJob(
        target_node_id=node_a.id, repository_id=repository.id, analysis_job_id=job.id,
        requested_commit_sha=COMMIT_SHA, status=SemanticGenerationJobStatus.QUEUED,
    )
    db_session.add(generation_job)
    db_session.commit()

    response = client.get(f"/api/v1/nodes/{node_b.id}/explanations/jobs/{generation_job.id}")

    assert response.status_code == 404


def test_get_current_explanation_404_when_none_exists(client, db_session):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    db_session.commit()

    response = client.get(f"/api/v1/nodes/{node.id}/explanation")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "semantic_explanation_not_found"


def test_get_current_explanation_returns_valid_current_row_with_claims(client, db_session):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    explanation = SemanticExplanation(
        target_node_id=node.id, repository_id=repository.id, analysis_job_id=job.id,
        commit_sha=COMMIT_SHA, provider="mock", model="mock-model",
        generated_at=datetime.now(timezone.utc), is_current=True,
        validation_status=SemanticValidationStatus.VALID,
    )
    db_session.add(explanation)
    db_session.flush()
    db_session.add(
        SemanticExplanationClaim(
            semantic_explanation_id=explanation.id,
            category=ClaimCategory.PURPOSE,
            text="Adds two numbers together.",
            evidence_classification=EvidenceClassification.INFERRED,
            evidence_references=[],
            verification_status=VerificationStatus.CONTRADICTED,
            verification_notes=["docstring does not match"],
            llm_evidence_classification=EvidenceClassification.CONFIRMED_BY_CODE,
        )
    )
    db_session.commit()

    response = client.get(f"/api/v1/nodes/{node.id}/explanation")

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(explanation.id)
    assert body["validation_status"] == "valid"
    assert len(body["claims"]) == 1
    claim = body["claims"][0]
    assert claim["category"] == "purpose"
    assert claim["evidence_classification"] == "inferred"
    assert claim["llm_evidence_classification"] == "confirmed_by_code"
    assert claim["verification_status"] == "contradicted"
    assert claim["verification_notes"] == ["docstring does not match"]


def test_get_current_explanation_ignores_non_current_or_rejected_rows(client, db_session):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    superseded = SemanticExplanation(
        target_node_id=node.id, repository_id=repository.id, analysis_job_id=job.id,
        commit_sha=COMMIT_SHA, provider="mock", model="mock-model",
        generated_at=datetime.now(timezone.utc), is_current=False,
        validation_status=SemanticValidationStatus.VALID,
    )
    rejected_current = SemanticExplanation(
        target_node_id=node.id, repository_id=repository.id, analysis_job_id=job.id,
        commit_sha=COMMIT_SHA, provider="mock", model="mock-model",
        generated_at=datetime.now(timezone.utc), is_current=True,
        validation_status=SemanticValidationStatus.REJECTED_SCHEMA,
    )
    db_session.add_all([superseded, rejected_current])
    db_session.commit()

    response = client.get(f"/api/v1/nodes/{node.id}/explanation")

    assert response.status_code == 404


def test_list_explanations_paginated_history(client, db_session):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    now = datetime.now(timezone.utc)
    for i in range(3):
        db_session.add(
            SemanticExplanation(
                target_node_id=node.id, repository_id=repository.id, analysis_job_id=job.id,
                commit_sha=COMMIT_SHA, provider="mock", model="mock-model",
                generated_at=now, is_current=(i == 2),
                validation_status=SemanticValidationStatus.VALID,
            )
        )
    db_session.commit()

    response = client.get(f"/api/v1/nodes/{node.id}/explanations", params={"limit": 2, "offset": 0})

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 3
    assert body["limit"] == 2
    assert len(body["items"]) == 2


def test_list_explanations_unknown_node_returns_404(client):
    response = client.get(f"/api/v1/nodes/{uuid.uuid4()}/explanations")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "node_not_found"


def test_explanation_job_failure_is_not_reported_as_succeeded_and_explanation_404s(
    client, db_session, settings, tmp_workspace_root, monkeypatch
):
    """End-to-end regression test for the reported Phase 3B UAT bug: open
    RepoMind, request an explanation for a real function, click "Explain
    Function" -- the UI showed "The explanation job succeeded, but its
    result could not be loaded." Reproduces the workflow through the real
    HTTP API (enqueue -> poll -> retrieve), running process_semantic_job
    synchronously in place of the worker loop (job processing mechanics
    are covered by tests/test_semantic_jobs.py; this asserts what the
    frontend actually observes through the API). With the LLM provider
    unreachable, the polled job must report "failed" with a meaningful
    error -- never "succeeded" -- and the explanation endpoint must 404
    rather than return a fabricated result.
    """
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = Node(
        analysis_job_id=job.id,
        repository_id=repository.id,
        type=NodeType.FUNCTION,
        name="add_one",
        metadata_={
            "qualified_name": "add_one",
            "relative_path": "simple.py",
            "start_line": 1,
            "end_line": 2,
            "parameters": ["number"],
        },
    )
    db_session.add(node)
    db_session.flush()
    monkeypatch.setattr(settings, "llm_max_retries", 0)
    job_dir = workspace.workspace_path_for_job(settings, job.id)
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "simple.py").write_text("def add_one(number):\n    return number + 1\n")
    db_session.commit()

    enqueue_response = client.post(f"/api/v1/nodes/{node.id}/explanations").json()
    job_id = enqueue_response["id"]
    assert enqueue_response["status"] == "queued"

    generation_job = claim_next_semantic_job(db_session, settings)
    provider = MockLLMProvider([LLMProviderError("Could not reach Ollama at http://ollama:11434")])
    monkeypatch.setattr(jobs_module, "build_provider", lambda settings: provider)
    process_semantic_job(db_session, generation_job, settings)
    db_session.commit()

    job_response = client.get(f"/api/v1/nodes/{node.id}/explanations/jobs/{job_id}")
    assert job_response.status_code == 200
    job_body = job_response.json()
    assert job_body["status"] == "failed"
    assert job_body["status"] != "succeeded"
    assert job_body["error_code"] == "provider_error"
    assert job_body["error_message"]

    explanation_response = client.get(f"/api/v1/nodes/{node.id}/explanation")
    assert explanation_response.status_code == 404
