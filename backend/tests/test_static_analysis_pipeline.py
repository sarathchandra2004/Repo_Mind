"""DB-backed tests for app/services/static_analysis/persistence.py and
pipeline.py — the only two modules in the static_analysis package that
touch a database. Everything upstream (discovery/python_analyzer/
relationships) is already covered DB-free elsewhere; these tests focus
on whether run_static_analysis correctly maps facts to real node ids
and foreign keys once written.
"""
from pathlib import Path

from app.models import (
    AnalysisJob,
    AnalysisJobStatus,
    Edge,
    EdgeType,
    Node,
    NodeType,
    Repository,
    ResolutionStatus,
    StructuralFact,
)
from app.services.static_analysis.pipeline import run_static_analysis


def _make_repository(db_session, slug: str, workspace_path: Path) -> Repository:
    owner, name = slug.split("/")
    repository = Repository(
        url=f"https://github.com/{owner}/{name}",
        owner=owner,
        name=name,
        slug=slug,
        workspace_path=str(workspace_path),
    )
    db_session.add(repository)
    db_session.flush()
    return repository


def _make_job(db_session, repository: Repository) -> AnalysisJob:
    job = AnalysisJob(repository_id=repository.id, status=AnalysisJobStatus.ANALYZING_STRUCTURE)
    db_session.add(job)
    db_session.commit()
    return job


def _write(workspace: Path, relative_path: str, source: str) -> None:
    path = workspace / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source)


def _nodes_by_qualified_name(db_session, job: AnalysisJob) -> dict[str, Node]:
    nodes = db_session.query(Node).filter(Node.analysis_job_id == job.id).all()
    return {n.metadata_["qualified_name"]: n for n in nodes}


def test_run_static_analysis_persists_nodes_and_tested_by_edge(db_session, settings, tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    _write(workspace, "app.py", "def add(a, b):\n    return a + b\n")
    _write(workspace, "test_app.py", "from app import add\n\ndef test_add():\n    add(1, 2)\n")

    repository = _make_repository(db_session, "octocat/calc", workspace)
    job = _make_job(db_session, repository)

    summary = run_static_analysis(db_session, job, repository, settings)

    assert job.analyzer_version == "ast-v1"
    assert summary.file_count == 2
    assert summary.files_with_parse_errors == 0

    nodes_by_qn = _nodes_by_qualified_name(db_session, job)
    assert nodes_by_qn["add"].type == NodeType.FUNCTION
    assert nodes_by_qn["test_add"].type == NodeType.TEST
    assert nodes_by_qn["add"].metadata_["relative_path"] == "app.py"
    assert nodes_by_qn["add"].repository_id == repository.id

    tested_by = db_session.query(Edge).filter(Edge.analysis_job_id == job.id, Edge.type == EdgeType.TESTED_BY).all()
    assert len(tested_by) == 1
    assert tested_by[0].src_node_id == nodes_by_qn["add"].id
    assert tested_by[0].dst_node_id == nodes_by_qn["test_add"].id
    assert tested_by[0].resolution_status == ResolutionStatus.RESOLVED

    calls_edge = db_session.query(Edge).filter(Edge.analysis_job_id == job.id, Edge.type == EdgeType.CALLS).one()
    assert calls_edge.src_node_id == nodes_by_qn["test_add"].id
    assert calls_edge.dst_node_id == nodes_by_qn["add"].id


def test_run_static_analysis_sets_parent_id_chain(db_session, settings, tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    _write(workspace, "mod.py", "class Foo:\n    def method(self):\n        pass\n")

    repository = _make_repository(db_session, "octocat/parent-chain", workspace)
    job = _make_job(db_session, repository)

    run_static_analysis(db_session, job, repository, settings)

    nodes_by_qn = _nodes_by_qualified_name(db_session, job)
    assert nodes_by_qn["Foo"].parent_id == nodes_by_qn["mod.py"].id
    assert nodes_by_qn["Foo.method"].parent_id == nodes_by_qn["Foo"].id


def test_run_static_analysis_records_parse_error_as_queryable_file_node(
    db_session, settings, tmp_path: Path
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    _write(workspace, "broken.py", "def broken(:\n    pass\n")

    repository = _make_repository(db_session, "octocat/broken", workspace)
    job = _make_job(db_session, repository)

    summary = run_static_analysis(db_session, job, repository, settings)

    assert summary.files_with_parse_errors == 1
    node = db_session.query(Node).filter(Node.analysis_job_id == job.id).one()
    assert node.type == NodeType.FILE
    assert node.metadata_["parse_status"] == "error"
    assert node.metadata_["parse_error_message"]


def test_run_static_analysis_persists_structural_facts_with_owner_node(
    db_session, settings, tmp_path: Path
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    _write(workspace, "mod.py", "def f(x):\n    if x:\n        pass\n")

    repository = _make_repository(db_session, "octocat/structural", workspace)
    job = _make_job(db_session, repository)

    run_static_analysis(db_session, job, repository, settings)

    nodes_by_qn = _nodes_by_qualified_name(db_session, job)
    facts = db_session.query(StructuralFact).filter(StructuralFact.analysis_job_id == job.id).all()
    if_fact = next(f for f in facts if f.fact_type.value == "if")
    assert if_fact.node_id == nodes_by_qn["f"].id


def test_repeated_analysis_of_same_repository_does_not_duplicate_or_merge_across_jobs(
    db_session, settings, tmp_path: Path
) -> None:
    # Simulates a repository being analyzed twice (e.g. the user
    # resubmits it for a fresh analysis): each run gets its own
    # AnalysisJob and must persist its own independent, non-duplicated
    # set of nodes/edges/facts scoped to that job_id — never doubling up
    # within a job, and never merging two jobs' rows together.
    workspace = tmp_path / "ws"
    workspace.mkdir()
    _write(workspace, "app.py", "def add(a, b):\n    return a + b\n")

    repository = _make_repository(db_session, "octocat/rerun", workspace)

    first_job = _make_job(db_session, repository)
    first_summary = run_static_analysis(db_session, first_job, repository, settings)

    second_job = _make_job(db_session, repository)
    second_summary = run_static_analysis(db_session, second_job, repository, settings)

    # app.py (file) + add (function) == 2 nodes per run.
    assert first_summary.node_count == second_summary.node_count == 2

    first_job_nodes = db_session.query(Node).filter(Node.analysis_job_id == first_job.id).all()
    second_job_nodes = db_session.query(Node).filter(Node.analysis_job_id == second_job.id).all()
    assert len(first_job_nodes) == 2
    assert len(second_job_nodes) == 2
    # Each run produced its own distinct node rows — not shared/reused ones.
    assert {n.id for n in first_job_nodes}.isdisjoint({n.id for n in second_job_nodes})

    all_nodes_for_repository = db_session.query(Node).filter(Node.repository_id == repository.id).all()
    assert len(all_nodes_for_repository) == 4


def test_unresolved_import_edge_is_persisted_with_no_dst_node(db_session, settings, tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    _write(workspace, "mod.py", "import os\n")

    repository = _make_repository(db_session, "octocat/unresolved", workspace)
    job = _make_job(db_session, repository)

    run_static_analysis(db_session, job, repository, settings)

    edges = db_session.query(Edge).filter(Edge.analysis_job_id == job.id).all()
    assert len(edges) == 1
    assert edges[0].resolution_status == ResolutionStatus.UNRESOLVED
    assert edges[0].dst_node_id is None
    assert edges[0].metadata_["target_reference"] == "os"
