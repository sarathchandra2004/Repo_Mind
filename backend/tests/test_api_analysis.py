"""Tests for app/api/routes/analysis.py. Nodes/edges/structural_facts
are created directly against db_session (bypassing the worker/pipeline,
already covered in test_static_analysis_pipeline.py) so these tests
focus purely on the HTTP layer: filtering, pagination, the
`analysis_available` flag, and 404s.
"""
import uuid
from datetime import datetime, timedelta, timezone

from app.models import (
    AnalysisJob,
    AnalysisJobStatus,
    Edge,
    EdgeType,
    EvidenceClassification,
    Node,
    NodeType,
    Repository,
    ResolutionStatus,
    StructuralFact,
    StructuralFactType,
)


def _make_repository(db_session, slug: str) -> Repository:
    owner, name = slug.split("/")
    repository = Repository(url=f"https://github.com/{owner}/{name}", owner=owner, name=name, slug=slug)
    db_session.add(repository)
    db_session.flush()
    return repository


def _make_analyzed_job(db_session, repository: Repository, **overrides) -> AnalysisJob:
    job = AnalysisJob(
        repository_id=repository.id,
        status=AnalysisJobStatus.READY,
        analyzer_version="ast-v1",
        commit_sha="c" * 40,
        **overrides,
    )
    db_session.add(job)
    db_session.commit()
    return job


def _make_node(db_session, job, repository, *, type, name, parent_id=None, metadata=None) -> Node:
    node = Node(
        analysis_job_id=job.id,
        repository_id=repository.id,
        type=type,
        name=name,
        parent_id=parent_id,
        metadata_=metadata or {"qualified_name": name},
    )
    db_session.add(node)
    db_session.flush()
    return node


def test_list_nodes_returns_empty_with_analysis_unavailable_when_no_job(client, db_session):
    repository = _make_repository(db_session, "octocat/no-analysis")
    db_session.commit()

    response = client.get(f"/api/v1/repositories/{repository.id}/nodes")

    assert response.status_code == 200
    body = response.json()
    assert body == {"items": [], "total": 0, "limit": 50, "offset": 0, "analysis_available": False}


def test_list_nodes_unknown_repository_returns_404(client):
    response = client.get(f"/api/v1/repositories/{uuid.uuid4()}/nodes")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "repository_not_found"


def test_list_nodes_filters_by_type_and_parent_id(client, db_session):
    repository = _make_repository(db_session, "octocat/filter-test")
    job = _make_analyzed_job(db_session, repository)
    file_node = _make_node(db_session, job, repository, type=NodeType.FILE, name="mod.py")
    class_node = _make_node(
        db_session, job, repository, type=NodeType.CLASS, name="Foo", parent_id=file_node.id
    )
    _make_node(db_session, job, repository, type=NodeType.FUNCTION, name="bar", parent_id=file_node.id)
    db_session.commit()

    response = client.get(f"/api/v1/repositories/{repository.id}/nodes", params={"type": "class"})
    body = response.json()
    assert body["analysis_available"] is True
    assert body["total"] == 1
    assert body["items"][0]["id"] == str(class_node.id)

    response = client.get(
        f"/api/v1/repositories/{repository.id}/nodes", params={"parent_id": str(file_node.id)}
    )
    body = response.json()
    assert body["total"] == 2
    assert {item["name"] for item in body["items"]} == {"Foo", "bar"}


def test_list_nodes_pagination(client, db_session):
    repository = _make_repository(db_session, "octocat/paginate")
    job = _make_analyzed_job(db_session, repository)
    for i in range(5):
        _make_node(db_session, job, repository, type=NodeType.FUNCTION, name=f"f{i}")
    db_session.commit()

    response = client.get(
        f"/api/v1/repositories/{repository.id}/nodes", params={"limit": 2, "offset": 2}
    )
    body = response.json()
    assert body["total"] == 5
    assert body["limit"] == 2
    assert body["offset"] == 2
    assert [item["name"] for item in body["items"]] == ["f2", "f3"]


def test_list_nodes_job_id_override(client, db_session):
    # Postgres's now() (AnalysisJob.created_at's server_default) is constant
    # for the whole outer transaction in this test's savepoint-mode session,
    # so two jobs created back-to-back here would otherwise tie on
    # created_at — set explicit, distinct timestamps to simulate the
    # real-world case where each job is created in its own transaction.
    repository = _make_repository(db_session, "octocat/override")
    now = datetime.now(timezone.utc)
    old_job = _make_analyzed_job(db_session, repository, created_at=now - timedelta(minutes=5))
    _make_node(db_session, old_job, repository, type=NodeType.FUNCTION, name="old")
    new_job = _make_analyzed_job(db_session, repository, created_at=now)
    _make_node(db_session, new_job, repository, type=NodeType.FUNCTION, name="new")
    db_session.commit()

    response = client.get(f"/api/v1/repositories/{repository.id}/nodes")
    assert response.json()["items"][0]["name"] == "new"

    response = client.get(
        f"/api/v1/repositories/{repository.id}/nodes", params={"job_id": str(old_job.id)}
    )
    assert response.json()["items"][0]["name"] == "old"


def test_list_nodes_unknown_job_id_override_returns_404(client, db_session):
    repository = _make_repository(db_session, "octocat/bad-job-id")
    db_session.commit()

    response = client.get(
        f"/api/v1/repositories/{repository.id}/nodes", params={"job_id": str(uuid.uuid4())}
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "analysis_job_not_found"


def test_get_node_detail_includes_parent_chain_facts_and_edges(client, db_session):
    repository = _make_repository(db_session, "octocat/detail")
    job = _make_analyzed_job(db_session, repository)
    file_node = _make_node(db_session, job, repository, type=NodeType.FILE, name="mod.py")
    class_node = _make_node(
        db_session, job, repository, type=NodeType.CLASS, name="Foo", parent_id=file_node.id
    )
    method_node = _make_node(
        db_session,
        job,
        repository,
        type=NodeType.METHOD,
        name="method",
        parent_id=class_node.id,
    )
    db_session.add(
        StructuralFact(
            analysis_job_id=job.id,
            repository_id=repository.id,
            node_id=method_node.id,
            fact_type=StructuralFactType.IF,
            start_line=2,
            end_line=3,
        )
    )
    db_session.add(
        Edge(
            analysis_job_id=job.id,
            repository_id=repository.id,
            src_node_id=method_node.id,
            dst_node_id=file_node.id,
            type=EdgeType.CALLS,
            evidence_classification=EvidenceClassification.CONFIRMED_BY_CODE,
            resolution_status=ResolutionStatus.RESOLVED,
        )
    )
    db_session.commit()

    response = client.get(f"/api/v1/nodes/{method_node.id}")

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(method_node.id)
    assert [p["id"] for p in body["parent_chain"]] == [str(class_node.id), str(file_node.id)]
    assert body["structural_fact_count"] == 1
    assert len(body["edges"]) == 1
    assert body["edges"][0]["src_node_id"] == str(method_node.id)


def test_get_node_detail_incident_edge_uses_real_caller_name_not_self_reference(client, db_session):
    # Regression test mirroring pypa/sampleproject's noxfile.py: `tests()`
    # calls `build_and_check_dists()`, so the literal call-site text
    # inside `tests` is the string "build_and_check_dists" — the same as
    # the callee's own name. A node-detail response that surfaced that
    # raw call text instead of the real caller's identity would make this
    # look like a self-referencing/recursive call, which it is not.
    repository = _make_repository(db_session, "octocat/self-ref-regression")
    job = _make_analyzed_job(db_session, repository)
    file_node = _make_node(db_session, job, repository, type=NodeType.FILE, name="noxfile.py")
    callee = _make_node(
        db_session, job, repository, type=NodeType.FUNCTION, name="build_and_check_dists", parent_id=file_node.id
    )
    caller = _make_node(
        db_session, job, repository, type=NodeType.FUNCTION, name="tests", parent_id=file_node.id
    )
    db_session.add(
        Edge(
            analysis_job_id=job.id,
            repository_id=repository.id,
            src_node_id=caller.id,
            dst_node_id=callee.id,
            type=EdgeType.CALLS,
            evidence_classification=EvidenceClassification.CONFIRMED_BY_CODE,
            resolution_status=ResolutionStatus.RESOLVED,
            start_line=46,
            end_line=46,
            metadata_={"target_reference": "build_and_check_dists"},
        )
    )
    db_session.commit()

    response = client.get(f"/api/v1/nodes/{callee.id}")

    assert response.status_code == 200
    body = response.json()
    assert len(body["edges"]) == 1
    edge = body["edges"][0]
    assert edge["direction"] == "incoming"
    assert edge["other_node_name"] == "tests"
    assert edge["other_node_name"] != "build_and_check_dists"


def test_list_nodes_relative_path_disambiguates_same_named_files(client, db_session):
    repository = _make_repository(db_session, "octocat/dup-filenames")
    job = _make_analyzed_job(db_session, repository)
    _make_node(
        db_session,
        job,
        repository,
        type=NodeType.FILE,
        name="__init__.py",
        metadata={"qualified_name": "__init__.py", "relative_path": "src/pkg_a/__init__.py"},
    )
    _make_node(
        db_session,
        job,
        repository,
        type=NodeType.FILE,
        name="__init__.py",
        metadata={"qualified_name": "__init__.py", "relative_path": "src/pkg_b/__init__.py"},
    )
    db_session.commit()

    response = client.get(f"/api/v1/repositories/{repository.id}/nodes", params={"type": "file"})

    body = response.json()
    assert body["total"] == 2
    relative_paths = {item["relative_path"] for item in body["items"]}
    assert relative_paths == {"src/pkg_a/__init__.py", "src/pkg_b/__init__.py"}


def test_get_node_unknown_returns_404(client):
    response = client.get(f"/api/v1/nodes/{uuid.uuid4()}")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "node_not_found"


def test_list_node_structural_facts(client, db_session):
    repository = _make_repository(db_session, "octocat/facts")
    job = _make_analyzed_job(db_session, repository)
    node = _make_node(db_session, job, repository, type=NodeType.FUNCTION, name="f")
    db_session.add(
        StructuralFact(
            analysis_job_id=job.id,
            repository_id=repository.id,
            node_id=node.id,
            fact_type=StructuralFactType.FOR,
            start_line=5,
            end_line=6,
        )
    )
    db_session.commit()

    response = client.get(f"/api/v1/nodes/{node.id}/structural-facts")

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["fact_type"] == "for"


def test_list_node_structural_facts_unknown_node_returns_404(client):
    response = client.get(f"/api/v1/nodes/{uuid.uuid4()}/structural-facts")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "node_not_found"


def test_list_edges_filters_and_empty_without_analysis(client, db_session):
    repository = _make_repository(db_session, "octocat/edges")
    job = _make_analyzed_job(db_session, repository)
    a = _make_node(db_session, job, repository, type=NodeType.FUNCTION, name="a")
    b = _make_node(db_session, job, repository, type=NodeType.FUNCTION, name="b")
    db_session.add(
        Edge(
            analysis_job_id=job.id,
            repository_id=repository.id,
            src_node_id=a.id,
            dst_node_id=b.id,
            type=EdgeType.CALLS,
            evidence_classification=EvidenceClassification.CONFIRMED_BY_CODE,
            resolution_status=ResolutionStatus.RESOLVED,
        )
    )
    db_session.add(
        Edge(
            analysis_job_id=job.id,
            repository_id=repository.id,
            src_node_id=a.id,
            dst_node_id=None,
            type=EdgeType.DEPENDS_ON,
            evidence_classification=EvidenceClassification.CONFIRMED_BY_CODE,
            resolution_status=ResolutionStatus.UNRESOLVED,
            metadata_={"target_reference": "os"},
        )
    )
    db_session.commit()

    response = client.get(f"/api/v1/repositories/{repository.id}/edges", params={"type": "calls"})
    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["type"] == "calls"

    response = client.get(
        f"/api/v1/repositories/{repository.id}/edges", params={"resolution_status": "unresolved"}
    )
    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["metadata"]["target_reference"] == "os"

    other_repo = _make_repository(db_session, "octocat/no-edges")
    db_session.commit()
    response = client.get(f"/api/v1/repositories/{other_repo.id}/edges")
    assert response.json() == {"items": [], "total": 0, "limit": 50, "offset": 0, "analysis_available": False}


def test_list_parse_errors(client, db_session):
    repository = _make_repository(db_session, "octocat/parse-errors")
    job = _make_analyzed_job(db_session, repository)
    _make_node(
        db_session,
        job,
        repository,
        type=NodeType.FILE,
        name="broken.py",
        metadata={"qualified_name": "broken.py", "parse_status": "error", "parse_error_message": "boom"},
    )
    _make_node(
        db_session,
        job,
        repository,
        type=NodeType.FILE,
        name="ok.py",
        metadata={"qualified_name": "ok.py", "parse_status": "ok"},
    )
    db_session.commit()

    response = client.get(f"/api/v1/repositories/{repository.id}/parse-errors")

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["name"] == "broken.py"


def test_analysis_summary_counts_and_unavailable_state(client, db_session):
    repository = _make_repository(db_session, "octocat/summary")
    job = _make_analyzed_job(db_session, repository)
    a = _make_node(db_session, job, repository, type=NodeType.FUNCTION, name="a")
    b = _make_node(db_session, job, repository, type=NodeType.FUNCTION, name="b")
    _make_node(
        db_session,
        job,
        repository,
        type=NodeType.FILE,
        name="broken.py",
        metadata={"qualified_name": "broken.py", "parse_status": "error"},
    )
    db_session.add(
        Edge(
            analysis_job_id=job.id,
            repository_id=repository.id,
            src_node_id=a.id,
            dst_node_id=b.id,
            type=EdgeType.CALLS,
            evidence_classification=EvidenceClassification.CONFIRMED_BY_CODE,
            resolution_status=ResolutionStatus.RESOLVED,
        )
    )
    db_session.add(
        StructuralFact(
            analysis_job_id=job.id,
            repository_id=repository.id,
            node_id=a.id,
            fact_type=StructuralFactType.CALL,
            start_line=1,
            end_line=1,
        )
    )
    db_session.commit()

    response = client.get(f"/api/v1/repositories/{repository.id}/analysis-summary")

    assert response.status_code == 200
    body = response.json()
    assert body["analysis_available"] is True
    assert body["job_id"] == str(job.id)
    assert body["commit_sha"] == "c" * 40
    assert body["analyzer_version"] == "ast-v1"
    assert body["node_counts_by_type"] == {"function": 2, "file": 1}
    assert body["edge_counts_by_type"] == {"calls": 1}
    assert body["edge_counts_by_resolution_status"] == {"resolved": 1}
    assert body["structural_fact_count"] == 1
    assert body["files_with_parse_errors"] == 1

    no_analysis_repo = _make_repository(db_session, "octocat/summary-unavailable")
    db_session.commit()
    response = client.get(f"/api/v1/repositories/{no_analysis_repo.id}/analysis-summary")
    assert response.json() == {
        "analysis_available": False,
        "job_id": None,
        "commit_sha": None,
        "analyzer_version": None,
        "started_at": None,
        "completed_at": None,
        "node_counts_by_type": {},
        "edge_counts_by_type": {},
        "edge_counts_by_resolution_status": {},
        "structural_fact_count": 0,
        "files_with_parse_errors": 0,
    }
