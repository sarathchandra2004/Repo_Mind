"""Static-analysis pipeline entrypoint: discover -> analyze -> resolve ->
persist, for one job's already-cloned workspace.

Mirrors app.services.ingestion.process_ingestion_job's shape, but is
intentionally narrower in scope: it does not transition AnalysisJobStatus
or set started_at/completed_at — Task #8 wires those transitions
(QUEUED -> INGESTING -> ANALYZING_STRUCTURE -> READY) around this call
from the worker. Keeping that orchestration out of this module is what
makes run_static_analysis directly unit-testable against a real
workspace without a full job-lifecycle fixture.
"""
from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.logging import get_logger, log_extra
from app.models import AnalysisJob, Repository
from app.services.static_analysis.discovery import discover_python_files
from app.services.static_analysis.persistence import PersistenceSummary, persist_analysis_results
from app.services.static_analysis.python_analyzer import ANALYZER_VERSION, PythonAstAnalyzer
from app.services.static_analysis.relationships import resolve_relationships

logger = get_logger(__name__)


def run_static_analysis(
    db: Session, job: AnalysisJob, repository: Repository, settings: Settings
) -> PersistenceSummary:
    """Discovers every `.py` file under repository.workspace_path,
    analyzes each with PythonAstAnalyzer (never raises per-file — a
    syntax error becomes a parse_status="error" node, not an abort),
    resolves cross-file relationships, and persists everything for this
    job in one transaction. Caller commits (or rolls back on exception)
    around this call, same convention as ingestion.py.
    """
    workspace_root = Path(repository.workspace_path)
    discovery = discover_python_files(
        workspace_root,
        max_files=settings.max_analyzed_files,
        max_single_file_size_mb=settings.max_single_file_size_mb,
    )

    analyzer = PythonAstAnalyzer()
    file_results = [
        analyzer.analyze_file(discovered.absolute_path, discovered.relative_path)
        for discovered in discovery.files
    ]

    edge_facts = resolve_relationships(file_results)

    job.analyzer_version = ANALYZER_VERSION
    summary = persist_analysis_results(db, job, repository, file_results, edge_facts)
    db.commit()

    logger.info(
        "Static analysis persisted",
        extra=log_extra(
            job_id=str(job.id),
            repository=repository.slug,
            files_analyzed=summary.file_count,
            files_with_parse_errors=summary.files_with_parse_errors,
            files_skipped=len(discovery.skipped),
            nodes=summary.node_count,
            edges=summary.edge_count,
            edges_resolved=summary.resolved_edge_count,
            edges_unresolved=summary.unresolved_edge_count,
            edges_ambiguous=summary.ambiguous_edge_count,
            structural_facts=summary.structural_fact_count,
        ),
    )

    return summary
