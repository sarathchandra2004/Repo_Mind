"""Tests for the job-state transitions implemented in
app/services/ingestion.py and app/worker/runner.py: claim -> ingest ->
ready/failed, and abandoned-job reaping. GitHub API calls and git clone
are monkeypatched here (already covered against real network behavior,
mocked and otherwise, in test_github_service.py / test_git_clone.py) so
these tests focus purely on state-transition correctness.
"""
from datetime import datetime, timedelta, timezone

from app.core.errors import RepositoryTooLargeError
from app.models import AnalysisJob, AnalysisJobStatus, Node, NodeType, Repository
from app.models.enums import SemanticGenerationJobStatus
from app.services import git_clone, github, ingestion
from app.services.semantic import jobs as semantic_jobs
from app.worker import runner


def _make_repository(db_session, slug):
    owner, name = slug.split("/")
    repository = Repository(url=f"https://github.com/{owner}/{name}", owner=owner, name=name, slug=slug)
    db_session.add(repository)
    db_session.flush()
    return repository


def _fake_metadata(owner, name, settings):
    return github.GitHubRepoMetadata(
        owner=owner,
        name=name,
        default_branch="main",
        size_kb=10,
        private=False,
        clone_url=f"https://github.com/{owner}/{name}.git",
    )


def test_process_ingestion_job_success(db_session, settings, tmp_workspace_root, monkeypatch):
    repository = _make_repository(db_session, "octocat/hello-world")
    job = AnalysisJob(repository_id=repository.id, status=AnalysisJobStatus.QUEUED)
    db_session.add(job)
    db_session.commit()

    monkeypatch.setattr(github, "fetch_repository_metadata", _fake_metadata)
    monkeypatch.setattr(
        git_clone,
        "clone_repository",
        lambda *a, **k: git_clone.CloneResult(commit_sha="a" * 40, total_size_bytes=100, file_count=3),
    )

    ingestion.process_ingestion_job(db_session, job, repository, settings)

    assert job.status == AnalysisJobStatus.READY
    assert job.error_code is None
    assert job.completed_at is not None
    assert repository.resolved_commit_sha == "a" * 40
    assert repository.workspace_path is not None
    assert "ingesting:completed" in job.stage_progress
    assert "analyzing_structure:started" in job.stage_progress
    assert "analyzing_structure:completed" in job.stage_progress
    assert job.commit_sha == "a" * 40
    assert job.analyzer_version == "ast-v1"


def test_process_ingestion_job_failure_during_analysis_cleans_up_workspace(
    db_session, settings, tmp_workspace_root, monkeypatch
):
    repository = _make_repository(db_session, "octocat/analysis-boom")
    job = AnalysisJob(repository_id=repository.id, status=AnalysisJobStatus.QUEUED)
    db_session.add(job)
    db_session.commit()

    monkeypatch.setattr(github, "fetch_repository_metadata", _fake_metadata)
    monkeypatch.setattr(
        git_clone,
        "clone_repository",
        lambda *a, **k: git_clone.CloneResult(commit_sha="b" * 40, total_size_bytes=100, file_count=3),
    )

    def _boom(*a, **k):
        raise RuntimeError("analysis exploded")

    monkeypatch.setattr(ingestion, "run_static_analysis", _boom)

    ingestion.process_ingestion_job(db_session, job, repository, settings)

    assert job.status == AnalysisJobStatus.FAILED
    assert job.error_code == "internal_error"
    assert job.completed_at is not None
    assert repository.workspace_path is None
    assert "analyzing_structure:started" in job.stage_progress
    assert "analyzing_structure:completed" not in job.stage_progress


def test_process_ingestion_job_failure_cleans_up_workspace(db_session, settings, tmp_workspace_root, monkeypatch):
    repository = _make_repository(db_session, "octocat/too-big")
    job = AnalysisJob(repository_id=repository.id, status=AnalysisJobStatus.QUEUED)
    db_session.add(job)
    db_session.commit()

    monkeypatch.setattr(github, "fetch_repository_metadata", _fake_metadata)

    def _boom(*a, **k):
        raise RepositoryTooLargeError("too big", details={"size_bytes": 999})

    monkeypatch.setattr(git_clone, "clone_repository", _boom)

    ingestion.process_ingestion_job(db_session, job, repository, settings)

    assert job.status == AnalysisJobStatus.FAILED
    assert job.error_code == "repository_too_large"
    assert job.completed_at is not None
    assert repository.workspace_path is None


def test_process_ingestion_job_unexpected_exception_is_caught(db_session, settings, tmp_workspace_root, monkeypatch):
    repository = _make_repository(db_session, "octocat/explodes")
    job = AnalysisJob(repository_id=repository.id, status=AnalysisJobStatus.QUEUED)
    db_session.add(job)
    db_session.commit()

    def _raise(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(github, "fetch_repository_metadata", _raise)

    ingestion.process_ingestion_job(db_session, job, repository, settings)

    assert job.status == AnalysisJobStatus.FAILED
    assert job.error_code == "internal_error"


def test_claim_next_job_sets_ingesting_and_claimed_by(db_session, settings):
    repository = _make_repository(db_session, "octocat/claim-test")
    job = AnalysisJob(repository_id=repository.id, status=AnalysisJobStatus.QUEUED)
    db_session.add(job)
    db_session.commit()

    claimed = runner.claim_next_job(db_session, settings)

    assert claimed is not None
    assert claimed.id == job.id
    assert claimed.status == AnalysisJobStatus.INGESTING
    assert claimed.claimed_by == settings.worker_id
    assert claimed.claimed_at is not None


def test_claim_next_job_returns_none_when_queue_empty(db_session, settings):
    assert runner.claim_next_job(db_session, settings) is None


def test_claim_next_job_ignores_non_queued_jobs(db_session, settings):
    repository = _make_repository(db_session, "octocat/already-ready")
    job = AnalysisJob(repository_id=repository.id, status=AnalysisJobStatus.READY)
    db_session.add(job)
    db_session.commit()

    assert runner.claim_next_job(db_session, settings) is None


def test_reap_abandoned_jobs_fails_stale_claims_and_cleans_workspace(db_session, settings, tmp_workspace_root):
    repository = _make_repository(db_session, "octocat/abandoned")
    stale_workspace = tmp_workspace_root / "stale"
    stale_workspace.mkdir(parents=True)
    repository.workspace_path = str(stale_workspace)

    job = AnalysisJob(
        repository_id=repository.id,
        status=AnalysisJobStatus.INGESTING,
        claimed_by="dead-worker",
        claimed_at=datetime.now(timezone.utc) - timedelta(minutes=settings.abandoned_job_timeout_minutes + 5),
    )
    db_session.add(job)
    db_session.commit()

    reaped = runner.reap_abandoned_jobs(db_session, settings)

    assert reaped == 1
    db_session.refresh(job)
    db_session.refresh(repository)
    assert job.status == AnalysisJobStatus.FAILED
    assert job.error_code == "job_abandoned"
    assert repository.workspace_path is None
    assert not stale_workspace.exists()


def test_reap_abandoned_jobs_fails_stale_analyzing_structure_claims(db_session, settings, tmp_workspace_root):
    repository = _make_repository(db_session, "octocat/abandoned-during-analysis")
    stale_workspace = tmp_workspace_root / "stale-analysis"
    stale_workspace.mkdir(parents=True)
    repository.workspace_path = str(stale_workspace)

    job = AnalysisJob(
        repository_id=repository.id,
        status=AnalysisJobStatus.ANALYZING_STRUCTURE,
        claimed_by="dead-worker",
        claimed_at=datetime.now(timezone.utc) - timedelta(minutes=settings.abandoned_job_timeout_minutes + 5),
    )
    db_session.add(job)
    db_session.commit()

    reaped = runner.reap_abandoned_jobs(db_session, settings)

    assert reaped == 1
    db_session.refresh(job)
    assert job.status == AnalysisJobStatus.FAILED
    assert job.error_code == "job_abandoned"


def test_reap_abandoned_jobs_leaves_recent_claims_alone(db_session, settings):
    repository = _make_repository(db_session, "octocat/recent-claim")
    job = AnalysisJob(
        repository_id=repository.id,
        status=AnalysisJobStatus.INGESTING,
        claimed_by="worker-1",
        claimed_at=datetime.now(timezone.utc),
    )
    db_session.add(job)
    db_session.commit()

    reaped = runner.reap_abandoned_jobs(db_session, settings)

    assert reaped == 0
    db_session.refresh(job)
    assert job.status == AnalysisJobStatus.INGESTING


def test_run_once_claims_and_processes_both_an_analysis_job_and_a_semantic_job(
    db_session, settings, tmp_workspace_root, monkeypatch
):
    """Plan section H: run_once() must attempt both queues in a single
    call, not early-return after handling the AnalysisJob queue alone.

    run_once() opens its own SessionLocal() session rather than taking one
    as an argument, so it is redirected onto this test's own db_session
    (whose close() is neutered so the fixture's own teardown still gets to
    run it, and whose outer transaction run_once's commits land in).
    """
    repository_for_ingestion = _make_repository(db_session, "octocat/both-queues-ingestion")
    analysis_job = AnalysisJob(repository_id=repository_for_ingestion.id, status=AnalysisJobStatus.QUEUED)
    db_session.add(analysis_job)

    repository_for_semantic = _make_repository(db_session, "octocat/both-queues-semantic")
    owning_job = AnalysisJob(
        repository_id=repository_for_semantic.id, status=AnalysisJobStatus.ANALYZING_STRUCTURE, commit_sha="c" * 40
    )
    db_session.add(owning_job)
    db_session.flush()
    node = Node(
        analysis_job_id=owning_job.id,
        repository_id=repository_for_semantic.id,
        type=NodeType.FUNCTION,
        name="add",
        metadata_={"qualified_name": "add", "relative_path": "app.py", "start_line": 1, "end_line": 2},
    )
    db_session.add(node)
    db_session.flush()
    generation_job = semantic_jobs.enqueue_generation_job(
        db_session, node=node, job=owning_job, repository=repository_for_semantic
    )
    db_session.commit()

    ingestion_calls = []
    semantic_calls = []
    monkeypatch.setattr(
        runner.ingestion, "process_ingestion_job", lambda *a, **k: ingestion_calls.append(a[1].id)
    )
    monkeypatch.setattr(
        runner.semantic_jobs, "process_semantic_job", lambda *a, **k: semantic_calls.append(a[1].id)
    )
    monkeypatch.setattr(runner, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(db_session, "close", lambda: None)

    processed = runner.run_once(settings)

    assert processed is True
    assert ingestion_calls == [analysis_job.id]
    assert semantic_calls == [generation_job.id]
    db_session.refresh(analysis_job)
    db_session.refresh(generation_job)
    assert analysis_job.status == AnalysisJobStatus.INGESTING
    assert generation_job.status == SemanticGenerationJobStatus.RUNNING
