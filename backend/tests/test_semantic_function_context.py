"""DB-backed tests for app/services/semantic/function_context.py.

Mirrors tests/test_semantic_generation.py's fixture-building conventions
(_make_repository/_make_job/_make_node) and tests/test_git_clone.py's
fake-git-binary pattern for the exact-commit fallback path.
"""
from pathlib import Path

import pytest

from app.core.errors import SourceSnapshotUnavailableError
from app.models import AnalysisJob, AnalysisJobStatus, Edge, Node, Repository, StructuralFact
from app.models.enums import EdgeType, EvidenceClassification, NodeType, ResolutionStatus, StructuralFactType
from app.services import workspace
from app.services.semantic.function_context import collect_function_context

COMMIT_SHA = "deadbeefdeadbeefdeadbeefdeadbeefdeadbeef"
FAKE_GIT = str(Path(__file__).parent / "fixtures" / "fake_git.py")

SOURCE = (
    "def helper():\n"
    "    pass\n"
    "\n"
    "\n"
    "def add(a, b):\n"
    "    if a < 0:\n"
    "        raise ValueError('negative')\n"
    "    helper()\n"
    "    return a + b\n"
)


@pytest.fixture()
def context_settings(settings, tmp_workspace_root, monkeypatch):
    """The shared, session-scoped `settings` object with workspace_root
    already redirected by `tmp_workspace_root` and git_binary pointed at
    the fake git fixture used for the exact-commit fallback path.
    """
    monkeypatch.setattr(settings, "git_binary", FAKE_GIT)
    return settings


def _make_repository(db_session, slug="octocat/example") -> Repository:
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


def _make_file_node(db_session, job, repository, *, relative_path="app.py", docstring=None) -> Node:
    node = Node(
        analysis_job_id=job.id,
        repository_id=repository.id,
        type=NodeType.FILE,
        name=relative_path,
        metadata_={"relative_path": relative_path, "docstring": docstring},
    )
    db_session.add(node)
    db_session.flush()
    return node


def _make_function_node(
    db_session, job, repository, *, parent_id=None, name="add", start_line=5, end_line=9, node_type=NodeType.FUNCTION
) -> Node:
    node = Node(
        analysis_job_id=job.id,
        repository_id=repository.id,
        type=node_type,
        name=name,
        parent_id=parent_id,
        metadata_={
            "qualified_name": name,
            "relative_path": "app.py",
            "start_line": start_line,
            "end_line": end_line,
            "parameters": ["a", "b"],
        },
    )
    db_session.add(node)
    db_session.flush()
    return node


def _write_fast_path_source(settings, job, relative_path="app.py", content=SOURCE):
    job_dir = workspace.workspace_path_for_job(settings, job.id)
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / relative_path).write_text(content)
    return job_dir


def test_collects_source_text_via_fast_path(db_session, context_settings):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    _make_file_node(db_session, job, repository)
    node = _make_function_node(db_session, job, repository)
    settings = context_settings
    _write_fast_path_source(settings, job)

    context = collect_function_context(db_session, node=node, job=job, repository=repository, settings=settings)

    assert context.source_text == "def add(a, b):\n    if a < 0:\n        raise ValueError('negative')\n    helper()\n    return a + b"
    assert context.relative_path == "app.py"


def test_collects_module_docstring_from_file_node(db_session, context_settings):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    _make_file_node(db_session, job, repository, docstring="Module docs.")
    node = _make_function_node(db_session, job, repository)
    settings = context_settings
    _write_fast_path_source(settings, job)

    context = collect_function_context(db_session, node=node, job=job, repository=repository, settings=settings)

    assert context.module_docstring == "Module docs."


def test_collects_parent_class_name_and_docstring_for_methods(db_session, context_settings):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    _make_file_node(db_session, job, repository)
    class_node = Node(
        analysis_job_id=job.id,
        repository_id=repository.id,
        type=NodeType.CLASS,
        name="Widget",
        metadata_={"relative_path": "app.py", "docstring": "A widget."},
    )
    db_session.add(class_node)
    db_session.flush()
    node = _make_function_node(db_session, job, repository, parent_id=class_node.id, name="render")
    settings = context_settings
    _write_fast_path_source(settings, job)

    context = collect_function_context(db_session, node=node, job=job, repository=repository, settings=settings)

    assert context.parent_class_name == "Widget"
    assert context.parent_class_docstring == "A widget."


def test_collects_structural_facts_scoped_to_this_node(db_session, context_settings):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    _make_file_node(db_session, job, repository)
    node = _make_function_node(db_session, job, repository)
    other_node = _make_function_node(db_session, job, repository, name="other", start_line=1, end_line=2)
    db_session.add_all(
        [
            StructuralFact(
                analysis_job_id=job.id, repository_id=repository.id, node_id=node.id,
                fact_type=StructuralFactType.RAISE, start_line=7, end_line=7, expression="ValueError('negative')",
            ),
            StructuralFact(
                analysis_job_id=job.id, repository_id=repository.id, node_id=other_node.id,
                fact_type=StructuralFactType.IF, start_line=1, end_line=1, expression="True",
            ),
        ]
    )
    db_session.flush()
    settings = context_settings
    _write_fast_path_source(settings, job)

    context = collect_function_context(db_session, node=node, job=job, repository=repository, settings=settings)

    assert len(context.structural_facts) == 1
    assert context.structural_facts[0].fact_type == StructuralFactType.RAISE


def test_collects_outgoing_and_incoming_calls(db_session, context_settings):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    _make_file_node(db_session, job, repository)
    node = _make_function_node(db_session, job, repository)
    helper_node = _make_function_node(db_session, job, repository, name="helper", start_line=1, end_line=2)
    caller_node = _make_function_node(db_session, job, repository, name="caller", start_line=20, end_line=22)
    db_session.add_all(
        [
            Edge(
                analysis_job_id=job.id, repository_id=repository.id, src_node_id=node.id, dst_node_id=helper_node.id,
                type=EdgeType.CALLS, evidence_classification=EvidenceClassification.CONFIRMED_BY_CODE,
                resolution_status=ResolutionStatus.RESOLVED, start_line=8, end_line=8,
                metadata_={"target_reference": "helper"},
            ),
            Edge(
                analysis_job_id=job.id, repository_id=repository.id, src_node_id=caller_node.id, dst_node_id=node.id,
                type=EdgeType.CALLS, evidence_classification=EvidenceClassification.CONFIRMED_BY_CODE,
                resolution_status=ResolutionStatus.RESOLVED, start_line=21, end_line=21,
                metadata_={"target_reference": "add"},
            ),
        ]
    )
    db_session.flush()
    settings = context_settings
    _write_fast_path_source(settings, job)

    context = collect_function_context(db_session, node=node, job=job, repository=repository, settings=settings)

    assert len(context.outgoing_calls) == 1
    assert context.outgoing_calls[0].qualified_name == "helper"
    assert context.outgoing_calls[0].node_type == "function"
    assert len(context.incoming_calls) == 1
    assert context.incoming_calls[0].qualified_name == "caller"
    assert context.incoming_calls[0].node_type == "function"


def test_incoming_caller_node_type_reflects_a_method_not_a_function(db_session, context_settings):
    """A caller that is actually a method (not a bare function) must be
    reported as node_type="method" — this is the fact that lets the LLM
    say "called by the 'run' method" instead of guessing an entity type
    (e.g. "module") that the given facts never actually supported.
    """
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    _make_file_node(db_session, job, repository)
    node = _make_function_node(db_session, job, repository)
    caller_node = _make_function_node(
        db_session, job, repository, name="run", start_line=20, end_line=22, node_type=NodeType.METHOD
    )
    db_session.add(
        Edge(
            analysis_job_id=job.id, repository_id=repository.id, src_node_id=caller_node.id, dst_node_id=node.id,
            type=EdgeType.CALLS, evidence_classification=EvidenceClassification.CONFIRMED_BY_CODE,
            resolution_status=ResolutionStatus.RESOLVED, start_line=21, end_line=21,
            metadata_={"target_reference": "add"},
        )
    )
    db_session.flush()
    settings = context_settings
    _write_fast_path_source(settings, job)

    context = collect_function_context(db_session, node=node, job=job, repository=repository, settings=settings)

    assert len(context.incoming_calls) == 1
    assert context.incoming_calls[0].qualified_name == "run"
    assert context.incoming_calls[0].node_type == "method"


def test_falls_back_to_exact_commit_fetch_when_workspace_missing(db_session, context_settings):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    _make_file_node(db_session, job, repository, relative_path="app.py")
    node = _make_function_node(db_session, job, repository)
    settings = context_settings
    # tmp_workspace_root exists but the per-job directory under it does not
    # — simulates a swept workspace, forcing the exact-commit fallback.
    # fake_git.py's checkout step always writes a fixed app.py containing
    # def add(a, b): return a + b (lines 1-2).
    node.metadata_ = {**node.metadata_, "start_line": 1, "end_line": 2}
    db_session.flush()

    context = collect_function_context(db_session, node=node, job=job, repository=repository, settings=settings)

    assert "def add(a, b):" in context.source_text


def test_raises_when_recorded_line_range_no_longer_matches_file(db_session, context_settings):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    _make_file_node(db_session, job, repository)
    node = _make_function_node(db_session, job, repository, start_line=500, end_line=600)
    settings = context_settings
    _write_fast_path_source(settings, job)

    with pytest.raises(SourceSnapshotUnavailableError):
        collect_function_context(db_session, node=node, job=job, repository=repository, settings=settings)


def test_raises_when_job_has_no_commit_sha_and_workspace_missing(db_session, context_settings):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository, commit_sha=None)
    _make_file_node(db_session, job, repository)
    node = _make_function_node(db_session, job, repository)
    settings = context_settings

    with pytest.raises(SourceSnapshotUnavailableError):
        collect_function_context(db_session, node=node, job=job, repository=repository, settings=settings)


def test_raises_for_non_function_node_type(db_session, context_settings):
    repository = _make_repository(db_session)
    job = _make_job(db_session, repository)
    file_node = _make_file_node(db_session, job, repository)
    settings = context_settings

    with pytest.raises(SourceSnapshotUnavailableError):
        collect_function_context(db_session, node=file_node, job=job, repository=repository, settings=settings)
