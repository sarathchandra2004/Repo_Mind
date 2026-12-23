"""DB-backed tests for app/services/semantic/validation.py: structural
evidence-reference validation against a SnapshotIndex built from real
persisted Node rows.
"""
from app.models import AnalysisJob, AnalysisJobStatus, Node, NodeType, Repository
from app.models.enums import EvidenceClassification
from app.schemas.semantic import EvidenceReference, ExplanationClaimDraft, SemanticExplanationDraft
from app.models.enums import ClaimCategory
from app.services.semantic.validation import build_snapshot_index, validate_draft, validate_evidence_reference


def _make_repository(db_session, slug: str) -> Repository:
    owner, name = slug.split("/")
    repository = Repository(url=f"https://github.com/{owner}/{name}", owner=owner, name=name, slug=slug)
    db_session.add(repository)
    db_session.flush()
    return repository


def _make_job(db_session, repository: Repository, commit_sha: str = "deadbeef") -> AnalysisJob:
    job = AnalysisJob(
        repository_id=repository.id, status=AnalysisJobStatus.ANALYZING_STRUCTURE, commit_sha=commit_sha
    )
    db_session.add(job)
    db_session.flush()
    return job


def _make_node(db_session, job, repository, *, qualified_name, relative_path, start_line, end_line, node_type=NodeType.FUNCTION):
    node = Node(
        analysis_job_id=job.id,
        repository_id=repository.id,
        type=node_type,
        name=qualified_name,
        metadata_={
            "qualified_name": qualified_name,
            "relative_path": relative_path,
            "start_line": start_line,
            "end_line": end_line,
        },
    )
    db_session.add(node)
    db_session.flush()
    return node


def _claim(category, classification, references):
    return ExplanationClaimDraft(
        category=category, text="some claim text", evidence_classification=classification, evidence_references=references
    )


def test_build_snapshot_index_scopes_by_job_and_repository(db_session):
    repo_a = _make_repository(db_session, "octocat/a")
    repo_b = _make_repository(db_session, "octocat/b")
    job_a = _make_job(db_session, repo_a)
    job_b = _make_job(db_session, repo_b)
    _make_node(db_session, job_a, repo_a, qualified_name="foo", relative_path="foo.py", start_line=1, end_line=5)
    _make_node(db_session, job_b, repo_b, qualified_name="bar", relative_path="bar.py", start_line=1, end_line=5)

    index = build_snapshot_index(db_session, analysis_job_id=job_a.id, repository_id=repo_a.id)
    assert "foo.py" in index.file_line_ranges
    assert "bar.py" not in index.file_line_ranges
    assert "foo.py::foo" in index.symbols
    assert "bar.py::bar" not in index.symbols


def test_validate_evidence_reference_accepts_valid_reference(db_session):
    repo = _make_repository(db_session, "octocat/valid")
    job = _make_job(db_session, repo)
    _make_node(db_session, job, repo, qualified_name="add", relative_path="app.py", start_line=1, end_line=3)
    index = build_snapshot_index(db_session, analysis_job_id=job.id, repository_id=repo.id)

    ref = EvidenceReference(file_path="app.py", start_line=1, end_line=2, symbol="add")
    assert validate_evidence_reference(ref, index) == []


def test_validate_evidence_reference_rejects_unknown_file(db_session):
    repo = _make_repository(db_session, "octocat/unknownfile")
    job = _make_job(db_session, repo)
    index = build_snapshot_index(db_session, analysis_job_id=job.id, repository_id=repo.id)

    ref = EvidenceReference(file_path="missing.py", start_line=1, end_line=2)
    errors = validate_evidence_reference(ref, index)
    assert len(errors) == 1
    assert "does not exist" in errors[0]


def test_validate_evidence_reference_rejects_line_range_outside_known_span(db_session):
    repo = _make_repository(db_session, "octocat/badrange")
    job = _make_job(db_session, repo)
    _make_node(db_session, job, repo, qualified_name="f", relative_path="mod.py", start_line=1, end_line=5)
    index = build_snapshot_index(db_session, analysis_job_id=job.id, repository_id=repo.id)

    ref = EvidenceReference(file_path="mod.py", start_line=10, end_line=20)
    errors = validate_evidence_reference(ref, index)
    assert any("falls outside" in e for e in errors)


def test_validate_evidence_reference_rejects_inverted_line_range(db_session):
    repo = _make_repository(db_session, "octocat/inverted")
    job = _make_job(db_session, repo)
    _make_node(db_session, job, repo, qualified_name="f", relative_path="mod.py", start_line=1, end_line=5)
    index = build_snapshot_index(db_session, analysis_job_id=job.id, repository_id=repo.id)

    ref = EvidenceReference(file_path="mod.py", start_line=5, end_line=2)
    errors = validate_evidence_reference(ref, index)
    assert any("invalid" in e for e in errors)


def test_validate_evidence_reference_rejects_unknown_symbol(db_session):
    repo = _make_repository(db_session, "octocat/unknownsymbol")
    job = _make_job(db_session, repo)
    _make_node(db_session, job, repo, qualified_name="f", relative_path="mod.py", start_line=1, end_line=5)
    index = build_snapshot_index(db_session, analysis_job_id=job.id, repository_id=repo.id)

    ref = EvidenceReference(file_path="mod.py", symbol="does_not_exist")
    errors = validate_evidence_reference(ref, index)
    assert any("was not found" in e for e in errors)


def test_validate_draft_flags_missing_evidence_for_documented_claim(db_session):
    repo = _make_repository(db_session, "octocat/missingevidence")
    job = _make_job(db_session, repo)
    index = build_snapshot_index(db_session, analysis_job_id=job.id, repository_id=repo.id)

    draft = SemanticExplanationDraft(
        claims=[
            _claim(ClaimCategory.PURPOSE, EvidenceClassification.DOCUMENTED, []),
            _claim(ClaimCategory.BEHAVIOR, EvidenceClassification.UNKNOWN, []),
        ]
    )
    result = validate_draft(draft, index=index)
    assert not result.ok
    assert len(result.missing_evidence_errors) == 1
    assert result.reference_errors == ()


def test_validate_draft_does_not_require_evidence_for_inferred_or_unknown_claims(db_session):
    repo = _make_repository(db_session, "octocat/noevidencerequired")
    job = _make_job(db_session, repo)
    index = build_snapshot_index(db_session, analysis_job_id=job.id, repository_id=repo.id)

    draft = SemanticExplanationDraft(
        claims=[
            _claim(ClaimCategory.PURPOSE, EvidenceClassification.INFERRED, []),
            _claim(ClaimCategory.BEHAVIOR, EvidenceClassification.UNKNOWN, []),
        ]
    )
    result = validate_draft(draft, index=index)
    assert result.ok


def test_build_snapshot_index_unions_supplemental_symbols(db_session):
    repo = _make_repository(db_session, "octocat/supplemental")
    job = _make_job(db_session, repo)
    _make_node(db_session, job, repo, qualified_name="add", relative_path="app.py", start_line=1, end_line=3)

    index = build_snapshot_index(
        db_session,
        analysis_job_id=job.id,
        repository_id=repo.id,
        supplemental_symbols=frozenset({"app.py::number", "app.py::session"}),
    )

    assert "app.py::add" in index.symbols
    assert "app.py::number" in index.symbols
    assert "app.py::session" in index.symbols


def test_validate_evidence_reference_accepts_supplemental_symbol(db_session):
    repo = _make_repository(db_session, "octocat/supplementalref")
    job = _make_job(db_session, repo)
    _make_node(db_session, job, repo, qualified_name="add", relative_path="app.py", start_line=1, end_line=3)
    index = build_snapshot_index(
        db_session,
        analysis_job_id=job.id,
        repository_id=repo.id,
        supplemental_symbols=frozenset({"app.py::number"}),
    )

    ref = EvidenceReference(file_path="app.py", symbol="number")
    assert validate_evidence_reference(ref, index) == []


def test_validate_evidence_reference_still_rejects_symbol_outside_supplemental_set(db_session):
    """Widening the vocabulary to include real given facts (parameters,
    call targets, ...) must never make a genuinely fabricated symbol pass
    — only strings actually present in supplemental_symbols are accepted."""
    repo = _make_repository(db_session, "octocat/stillrejects")
    job = _make_job(db_session, repo)
    _make_node(db_session, job, repo, qualified_name="add", relative_path="app.py", start_line=1, end_line=3)
    index = build_snapshot_index(
        db_session,
        analysis_job_id=job.id,
        repository_id=repo.id,
        supplemental_symbols=frozenset({"app.py::number"}),
    )

    ref = EvidenceReference(file_path="app.py", symbol="totally_fabricated_symbol")
    errors = validate_evidence_reference(ref, index)
    assert any("was not found" in e for e in errors)


def test_validate_draft_mixed_evidence_classifications_validated_independently(db_session):
    repo = _make_repository(db_session, "octocat/mixed")
    job = _make_job(db_session, repo)
    _make_node(db_session, job, repo, qualified_name="f", relative_path="mod.py", start_line=1, end_line=5)
    index = build_snapshot_index(db_session, analysis_job_id=job.id, repository_id=repo.id)

    good_ref = EvidenceReference(file_path="mod.py", start_line=1, end_line=2)
    bad_ref = EvidenceReference(file_path="nope.py")
    draft = SemanticExplanationDraft(
        claims=[
            _claim(ClaimCategory.PURPOSE, EvidenceClassification.CONFIRMED_BY_CODE, [good_ref]),
            _claim(ClaimCategory.BEHAVIOR, EvidenceClassification.DOCUMENTED, [bad_ref]),
            _claim(ClaimCategory.EDGE_CASE, EvidenceClassification.INFERRED, []),
        ]
    )
    result = validate_draft(draft, index=index)
    assert not result.ok
    assert result.missing_evidence_errors == ()
    assert len(result.reference_errors) == 1
    assert "claim[1]" in result.reference_errors[0]
