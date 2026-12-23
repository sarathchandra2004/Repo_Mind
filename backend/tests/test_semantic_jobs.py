"""DB-backed tests for app/services/semantic/jobs.py — the Phase 3B
semantic-generation job queue (enqueue dedupe/short-circuit, claim,
reap, and end-to-end process_semantic_job success/failure).

Mirrors tests/test_semantic_function_context.py's fast-path source
writing and tests/test_semantic_generation.py's node/job/repository
builders.
"""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.errors import UnsupportedNodeTypeError
from app.models import AnalysisJob, AnalysisJobStatus, Node, NodeType, Repository, SemanticExplanation
from app.models.enums import SemanticGenerationJobStatus, SemanticValidationStatus
from app.models.semantic_generation_job import SemanticGenerationJob
from app.services import workspace
from app.services.llm.errors import LLMProviderError, LLMTimeoutError
from app.services.semantic import jobs as jobs_module
from app.services.semantic.jobs import (
    claim_next_semantic_job,
    enqueue_generation_job,
    process_semantic_job,
    reap_abandoned_semantic_jobs,
)
from tests.fixtures.mock_llm import MockLLMProvider, make_text_response

COMMIT_SHA = "cafebabecafebabecafebabecafebabecafebabe"
FAKE_GIT = str(Path(__file__).parent / "fixtures" / "fake_git.py")


def _make_repository(db_session, slug="octocat/jobs") -> Repository:
    owner, name = slug.split("/")
    repository = Repository(url=f"https://fake.invalid/{owner}/{name}.git", owner=owner, name=name, slug=slug)
    db_session.add(repository)
    db_session.flush()
    return repository


def _make_job(db_session, repository, commit_sha=COMMIT_SHA) -> AnalysisJob:
    job = AnalysisJob(repository_id=repository.id, status=AnalysisJobStatus.ANALYZING_STRUCTURE, commit_sha=commit_sha)
    db_session.add(job)
    db_session.flush()
    return job


def _make_node(db_session, job, repository, *, node_type=NodeType.FUNCTION, name="add") -> Node:
    node = Node(
        analysis_job_id=job.id,
        repository_id=repository.id,
        type=node_type,
        name=name,
        metadata_={
            "qualified_name": name,
            "relative_path": "app.py",
            "start_line": 1,
            "end_line": 2,
            "parameters": ["a", "b"],
        },
    )
    db_session.add(node)
    db_session.flush()
    return node


def _write_fast_path_source(settings, job, relative_path="app.py", content="def add(a, b):\n    return a + b\n"):
    job_dir = workspace.workspace_path_for_job(settings, job.id)
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / relative_path).write_text(content)
    return job_dir


def _draft_json():
    return json.dumps(
        {
            "claims": [
                {
                    "category": "purpose",
                    "text": "Adds two numbers together.",
                    "evidence_classification": "documented",
                    "evidence_references": [{"file_path": "app.py", "start_line": 1, "end_line": 2, "symbol": "add"}],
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


def test_enqueue_rejects_non_function_method_node_type(db_session):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository, node_type=NodeType.CLASS, name="Widget")

    with pytest.raises(UnsupportedNodeTypeError):
        enqueue_generation_job(db_session, node=node, job=job, repository=repository)


def test_enqueue_rejects_job_with_no_commit_sha(db_session):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository, commit_sha=None)
    node = _make_node(db_session, job, repository)

    with pytest.raises(UnsupportedNodeTypeError):
        enqueue_generation_job(db_session, node=node, job=job, repository=repository)


def test_enqueue_dedupes_against_existing_in_flight_job(db_session):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)

    first = enqueue_generation_job(db_session, node=node, job=job, repository=repository)
    second = enqueue_generation_job(db_session, node=node, job=job, repository=repository)

    assert first.id == second.id
    assert db_session.query(SemanticGenerationJob).count() == 1


def test_enqueue_short_circuits_when_current_valid_explanation_already_exists(db_session):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    explanation = SemanticExplanation(
        target_node_id=node.id,
        repository_id=repository.id,
        analysis_job_id=job.id,
        commit_sha=COMMIT_SHA,
        provider="mock",
        model="mock-model",
        generated_at=datetime.now(timezone.utc),
        is_current=True,
        validation_status=SemanticValidationStatus.VALID,
    )
    db_session.add(explanation)
    db_session.flush()

    result = enqueue_generation_job(db_session, node=node, job=job, repository=repository)

    assert result.status == SemanticGenerationJobStatus.SUCCEEDED
    assert result.resulting_explanation_id == explanation.id


def test_enqueue_with_force_ignores_existing_valid_explanation(db_session):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    explanation = SemanticExplanation(
        target_node_id=node.id,
        repository_id=repository.id,
        analysis_job_id=job.id,
        commit_sha=COMMIT_SHA,
        provider="mock",
        model="mock-model",
        generated_at=datetime.now(timezone.utc),
        is_current=True,
        validation_status=SemanticValidationStatus.VALID,
    )
    db_session.add(explanation)
    db_session.flush()

    result = enqueue_generation_job(db_session, node=node, job=job, repository=repository, force=True)

    assert result.status == SemanticGenerationJobStatus.QUEUED
    assert result.resulting_explanation_id is None


def test_claim_next_semantic_job_claims_oldest_queued_job(db_session, settings):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    queued = enqueue_generation_job(db_session, node=node, job=job, repository=repository)

    claimed = claim_next_semantic_job(db_session, settings)

    assert claimed is not None
    assert claimed.id == queued.id
    assert claimed.status == SemanticGenerationJobStatus.RUNNING
    assert claimed.claimed_by == settings.worker_id
    assert claimed.claimed_at is not None


def test_claim_next_semantic_job_returns_none_when_queue_empty(db_session, settings):
    assert claim_next_semantic_job(db_session, settings) is None


def test_reap_abandoned_semantic_jobs_fails_stale_claims_only(db_session, settings):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    stale_node = _make_node(db_session, job, repository, name="stale")
    fresh_node = _make_node(db_session, job, repository, name="fresh")

    stale_job = SemanticGenerationJob(
        target_node_id=stale_node.id, repository_id=repository.id, analysis_job_id=job.id,
        requested_commit_sha=COMMIT_SHA, status=SemanticGenerationJobStatus.RUNNING,
        claimed_by="worker-1",
        claimed_at=datetime.now(timezone.utc) - timedelta(minutes=settings.abandoned_job_timeout_minutes + 5),
    )
    fresh_job = SemanticGenerationJob(
        target_node_id=fresh_node.id, repository_id=repository.id, analysis_job_id=job.id,
        requested_commit_sha=COMMIT_SHA, status=SemanticGenerationJobStatus.RUNNING,
        claimed_by="worker-1", claimed_at=datetime.now(timezone.utc),
    )
    db_session.add_all([stale_job, fresh_job])
    db_session.flush()

    reaped_count = reap_abandoned_semantic_jobs(db_session, settings)

    assert reaped_count == 1
    db_session.refresh(stale_job)
    db_session.refresh(fresh_job)
    assert stale_job.status == SemanticGenerationJobStatus.FAILED
    assert stale_job.error_code == "job_abandoned"
    assert fresh_job.status == SemanticGenerationJobStatus.RUNNING


def test_process_semantic_job_success_persists_explanation_and_marks_succeeded(db_session, settings, tmp_workspace_root, monkeypatch):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    monkeypatch.setattr(settings, "llm_max_retries", 0)
    _write_fast_path_source(settings, job)
    enqueue_generation_job(db_session, node=node, job=job, repository=repository)
    generation_job = claim_next_semantic_job(db_session, settings)

    provider = MockLLMProvider(
        [
            make_text_response(_draft_json()),
            make_text_response(json.dumps({"verifications": [{"claim_index": 0, "verdict": "supported", "notes": ""}]})),
        ]
    )
    monkeypatch.setattr(jobs_module, "build_provider", lambda settings: provider)

    process_semantic_job(db_session, generation_job, settings)

    db_session.refresh(generation_job)
    assert generation_job.status == SemanticGenerationJobStatus.SUCCEEDED
    assert generation_job.resulting_explanation_id is not None
    assert generation_job.completed_at is not None
    explanation = db_session.get(SemanticExplanation, generation_job.resulting_explanation_id)
    assert explanation.validation_status == SemanticValidationStatus.VALID


def test_process_semantic_job_failure_when_source_snapshot_unavailable(db_session, settings, tmp_workspace_root, monkeypatch):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    # Deliberately do not write any source file — the fast path is
    # missing, forcing the exact-commit fallback. The fake git binary's
    # rev-parse always reports a fixed SHA that never matches COMMIT_SHA,
    # so fetch_exact_commit's mismatch guard raises deterministically
    # (no real network access needed).
    monkeypatch.setattr(settings, "git_binary", FAKE_GIT)
    enqueue_generation_job(db_session, node=node, job=job, repository=repository)
    generation_job = claim_next_semantic_job(db_session, settings)

    provider = MockLLMProvider([make_text_response(_draft_json())])
    monkeypatch.setattr(jobs_module, "build_provider", lambda settings: provider)

    process_semantic_job(db_session, generation_job, settings)

    db_session.refresh(generation_job)
    assert generation_job.status == SemanticGenerationJobStatus.FAILED
    assert generation_job.error_code == "source_snapshot_unavailable"
    assert generation_job.resulting_explanation_id is None
    assert generation_job.completed_at is not None


def test_process_semantic_job_provider_error_marks_job_failed_not_succeeded(
    db_session, settings, tmp_workspace_root, monkeypatch
):
    """Regression test for the reported Phase 3B UAT bug ("the
    explanation job succeeded, but its result could not be loaded"):
    generate_explanation() returns normally (by design, for auditability)
    and persists a non-current PROVIDER_ERROR row when the LLM is
    unreachable -- the job must not report SUCCEEDED just because
    generate_explanation() didn't raise.
    """
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    monkeypatch.setattr(settings, "llm_max_retries", 0)
    _write_fast_path_source(settings, job)
    enqueue_generation_job(db_session, node=node, job=job, repository=repository)
    generation_job = claim_next_semantic_job(db_session, settings)

    provider = MockLLMProvider([LLMProviderError("Could not reach Ollama at http://ollama:11434")])
    monkeypatch.setattr(jobs_module, "build_provider", lambda settings: provider)

    process_semantic_job(db_session, generation_job, settings)

    db_session.refresh(generation_job)
    assert generation_job.status == SemanticGenerationJobStatus.FAILED
    assert generation_job.error_code == "provider_error"
    assert generation_job.error_message
    assert generation_job.completed_at is not None
    explanation = db_session.get(SemanticExplanation, generation_job.resulting_explanation_id)
    assert explanation.validation_status == SemanticValidationStatus.PROVIDER_ERROR
    assert explanation.is_current is False


def test_process_semantic_job_provider_timeout_marks_job_failed(
    db_session, settings, tmp_workspace_root, monkeypatch
):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    monkeypatch.setattr(settings, "llm_max_retries", 0)
    _write_fast_path_source(settings, job)
    enqueue_generation_job(db_session, node=node, job=job, repository=repository)
    generation_job = claim_next_semantic_job(db_session, settings)

    provider = MockLLMProvider([LLMTimeoutError("Timed out waiting for provider response")])
    monkeypatch.setattr(jobs_module, "build_provider", lambda settings: provider)

    process_semantic_job(db_session, generation_job, settings)

    db_session.refresh(generation_job)
    assert generation_job.status == SemanticGenerationJobStatus.FAILED
    assert generation_job.error_code == "provider_error"
    explanation = db_session.get(SemanticExplanation, generation_job.resulting_explanation_id)
    assert explanation.validation_status == SemanticValidationStatus.PROVIDER_ERROR
    assert explanation.is_current is False


def test_process_semantic_job_schema_rejected_marks_job_failed(
    db_session, settings, tmp_workspace_root, monkeypatch
):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    monkeypatch.setattr(settings, "llm_max_retries", 0)
    _write_fast_path_source(settings, job)
    enqueue_generation_job(db_session, node=node, job=job, repository=repository)
    generation_job = claim_next_semantic_job(db_session, settings)

    provider = MockLLMProvider([make_text_response("this is not JSON at all")])
    monkeypatch.setattr(jobs_module, "build_provider", lambda settings: provider)

    process_semantic_job(db_session, generation_job, settings)

    db_session.refresh(generation_job)
    assert generation_job.status == SemanticGenerationJobStatus.FAILED
    assert generation_job.error_code == "rejected_schema"
    explanation = db_session.get(SemanticExplanation, generation_job.resulting_explanation_id)
    assert explanation.validation_status == SemanticValidationStatus.REJECTED_SCHEMA
    assert explanation.is_current is False


def test_process_semantic_job_source_reference_rejected_marks_job_failed(
    db_session, settings, tmp_workspace_root, monkeypatch
):
    """A requested commit_sha that doesn't match the analysis job's
    recorded commit must be rejected before any LLM call is made, never
    silently generated against the wrong snapshot.
    """
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    monkeypatch.setattr(settings, "llm_max_retries", 0)
    _write_fast_path_source(settings, job)
    enqueue_generation_job(db_session, node=node, job=job, repository=repository)
    generation_job = claim_next_semantic_job(db_session, settings)
    generation_job.requested_commit_sha = "f" * 40
    db_session.flush()

    provider = MockLLMProvider([])  # must never be called
    monkeypatch.setattr(jobs_module, "build_provider", lambda settings: provider)

    process_semantic_job(db_session, generation_job, settings)

    db_session.refresh(generation_job)
    assert generation_job.status == SemanticGenerationJobStatus.FAILED
    assert generation_job.error_code == "rejected_source_reference"
    assert provider.call_count == 0
    explanation = db_session.get(SemanticExplanation, generation_job.resulting_explanation_id)
    assert explanation.validation_status == SemanticValidationStatus.REJECTED_SOURCE_REFERENCE
    assert explanation.is_current is False


def test_process_semantic_job_evidence_rejected_marks_job_failed(
    db_session, settings, tmp_workspace_root, monkeypatch
):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    monkeypatch.setattr(settings, "llm_max_retries", 0)
    _write_fast_path_source(settings, job)
    enqueue_generation_job(db_session, node=node, job=job, repository=repository)
    generation_job = claim_next_semantic_job(db_session, settings)

    bad_draft = json.dumps(
        {
            "claims": [
                {
                    "category": "purpose",
                    "text": "Adds two numbers together.",
                    "evidence_classification": "documented",
                    "evidence_references": [
                        {"file_path": "app.py", "start_line": 1, "end_line": 2, "symbol": "add"}
                    ],
                },
                {
                    "category": "behavior",
                    "text": "Returns the sum of its two arguments.",
                    "evidence_classification": "confirmed_by_code",
                    "evidence_references": [],
                },
            ]
        }
    )
    provider = MockLLMProvider([make_text_response(bad_draft)])
    monkeypatch.setattr(jobs_module, "build_provider", lambda settings: provider)

    process_semantic_job(db_session, generation_job, settings)

    db_session.refresh(generation_job)
    assert generation_job.status == SemanticGenerationJobStatus.FAILED
    assert generation_job.error_code == "rejected_evidence"
    explanation = db_session.get(SemanticExplanation, generation_job.resulting_explanation_id)
    assert explanation.validation_status == SemanticValidationStatus.REJECTED_EVIDENCE
    assert explanation.is_current is False


def test_process_semantic_job_unexpected_exception_marks_job_failed_not_stuck(
    db_session, settings, tmp_workspace_root, monkeypatch
):
    """An unforeseen internal error (e.g. a DB failure while persisting)
    must still leave the job terminal (FAILED), not propagate out of
    process_semantic_job. run_once() has no outer try/except around this
    call (app/worker/runner.py), so an uncaught exception here would crash
    the worker's poll loop and leave the job stuck in RUNNING forever.
    """
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    monkeypatch.setattr(settings, "llm_max_retries", 0)
    _write_fast_path_source(settings, job)
    enqueue_generation_job(db_session, node=node, job=job, repository=repository)
    generation_job = claim_next_semantic_job(db_session, settings)

    monkeypatch.setattr(jobs_module, "build_provider", lambda settings: MockLLMProvider([]))

    def _boom(*args, **kwargs):
        raise RuntimeError("unexpected database failure")

    monkeypatch.setattr(jobs_module, "generate_explanation", _boom)

    process_semantic_job(db_session, generation_job, settings)

    db_session.refresh(generation_job)
    assert generation_job.status == SemanticGenerationJobStatus.FAILED
    assert generation_job.error_code == "internal_error"
    assert generation_job.completed_at is not None
    assert generation_job.resulting_explanation_id is None


def test_process_semantic_job_never_succeeds_without_a_retrievable_explanation(
    db_session, settings, tmp_workspace_root, monkeypatch
):
    """Direct regression test for the reported UAT bug: whatever the
    failure mode, a job must never end up SUCCEEDED while its resulting
    explanation is not actually retrievable (is_current AND VALID) -- the
    exact condition GET .../explanation queries for
    (app/api/routes/semantic.py).
    """
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    node = _make_node(db_session, job, repository)
    monkeypatch.setattr(settings, "llm_max_retries", 0)
    _write_fast_path_source(settings, job)
    enqueue_generation_job(db_session, node=node, job=job, repository=repository)
    generation_job = claim_next_semantic_job(db_session, settings)

    provider = MockLLMProvider([LLMProviderError("Could not reach Ollama at http://ollama:11434")])
    monkeypatch.setattr(jobs_module, "build_provider", lambda settings: provider)

    process_semantic_job(db_session, generation_job, settings)

    db_session.refresh(generation_job)
    retrievable = db_session.scalars(
        select(SemanticExplanation).where(
            SemanticExplanation.target_node_id == node.id,
            SemanticExplanation.is_current.is_(True),
            SemanticExplanation.validation_status == SemanticValidationStatus.VALID,
        )
    ).first()
    assert retrievable is None
    assert generation_job.status == SemanticGenerationJobStatus.FAILED
    assert generation_job.status != SemanticGenerationJobStatus.SUCCEEDED
