"""Structural validation of a generated SemanticExplanationDraft against
the actual analyzed snapshot (Phase 3A's "Source Evidence Validation"
requirement).

Checks performed, exactly:
  - the referenced file exists in the analyzed snapshot for this
    analysis_job_id/repository_id
  - the referenced line range is valid and falls within that file's
    known line span
  - the referenced symbol, when given, resolves either to a node in the
    analyzed snapshot (functions/classes/methods) or, for the specific
    node a function-level (Phase 3B) explanation was generated for, to
    one of that node's `citable_symbols()` (app/services/semantic/
    citation.py) — its own parameters, parent class, call targets, or
    imports, i.e. something the model was actually given as a named
    fact, never an invented or free-form expression
  - every lookup is scoped by (analysis_job_id, repository_id), so
    evidence can never be silently matched against a different
    repository's snapshot

Commit consistency (does this explanation's commit_sha match the
analysis job it claims to be generated against) is checked separately by
app/services/semantic/generation.py, before any LLM call is made — a
mismatched commit is a caller precondition failure, not a property of
the model's output.

Passing these checks means a citation is STRUCTURALLY VALID — it does
NOT mean the cited content actually supports the claim text attached to
it. Confirming that would require comparing the claim's meaning against
the cited source, which this phase does not attempt (see
app/schemas/semantic.py's EvidenceReference docstring).
"""
from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.enums import EvidenceClassification
from app.models.node import Node
from app.schemas.semantic import EvidenceReference, SemanticExplanationDraft

_EVIDENCE_REQUIRED_CLASSIFICATIONS = frozenset(
    {EvidenceClassification.DOCUMENTED, EvidenceClassification.CONFIRMED_BY_CODE}
)


@dataclass(frozen=True)
class SnapshotIndex:
    file_line_ranges: dict[str, tuple[int, int]]
    symbols: frozenset[str]


def build_snapshot_index(
    db: Session,
    *,
    analysis_job_id: UUID,
    repository_id: UUID,
    supplemental_symbols: frozenset[str] = frozenset(),
) -> SnapshotIndex:
    """`supplemental_symbols` extends the symbol vocabulary beyond parsed
    AST node qualified names — pass `{relative_path}::{symbol}` keys from
    `citation.citable_symbols()` when validating a function-level
    (Phase 3B) explanation, so a citation naming the target function's
    own parameters, call targets, or imports is recognized as legitimate
    rather than rejected for not being a qualified name. This never
    widens what's accepted beyond facts the model was actually given —
    see `citation.py`'s docstring.
    """
    rows = (
        db.query(Node)
        .filter(Node.analysis_job_id == analysis_job_id, Node.repository_id == repository_id)
        .all()
    )
    file_line_ranges: dict[str, tuple[int, int]] = {}
    symbols: set[str] = set(supplemental_symbols)
    for node in rows:
        relative_path = node.metadata_.get("relative_path")
        if relative_path is None:
            continue
        start = node.metadata_.get("start_line")
        end = node.metadata_.get("end_line")
        if isinstance(start, int) and isinstance(end, int):
            lo, hi = file_line_ranges.get(relative_path, (start, end))
            file_line_ranges[relative_path] = (min(lo, start), max(hi, end))
        qualified_name = node.metadata_.get("qualified_name")
        if qualified_name:
            symbols.add(f"{relative_path}::{qualified_name}")
    return SnapshotIndex(file_line_ranges=file_line_ranges, symbols=frozenset(symbols))


def validate_evidence_reference(ref: EvidenceReference, index: SnapshotIndex) -> list[str]:
    errors: list[str] = []

    line_range = index.file_line_ranges.get(ref.file_path)
    if line_range is None:
        return [f"referenced file '{ref.file_path}' does not exist in the analyzed snapshot"]

    if ref.start_line is not None or ref.end_line is not None:
        start = ref.start_line if ref.start_line is not None else ref.end_line
        end = ref.end_line if ref.end_line is not None else ref.start_line
        if start is None or end is None or start < 1 or end < start:
            errors.append(
                f"referenced line range ({ref.start_line}-{ref.end_line}) in '{ref.file_path}' is invalid"
            )
        else:
            lo, hi = line_range
            if start < lo or end > hi:
                errors.append(
                    f"referenced line range ({start}-{end}) in '{ref.file_path}' falls outside the "
                    f"analyzed snapshot's known range ({lo}-{hi}) for that file"
                )

    if ref.symbol is not None:
        key = f"{ref.file_path}::{ref.symbol}"
        if key not in index.symbols:
            errors.append(
                f"referenced symbol '{ref.symbol}' in '{ref.file_path}' was not found in the analyzed snapshot"
            )

    return errors


@dataclass(frozen=True)
class ValidationResult:
    missing_evidence_errors: tuple[str, ...]
    reference_errors: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.missing_evidence_errors and not self.reference_errors

    @property
    def errors(self) -> tuple[str, ...]:
        return self.missing_evidence_errors + self.reference_errors


def validate_draft(draft: SemanticExplanationDraft, *, index: SnapshotIndex) -> ValidationResult:
    missing_evidence_errors: list[str] = []
    reference_errors: list[str] = []

    for i, claim in enumerate(draft.claims):
        if claim.evidence_classification in _EVIDENCE_REQUIRED_CLASSIFICATIONS and not claim.evidence_references:
            missing_evidence_errors.append(
                f"claim[{i}] ({claim.category.value}) is classified "
                f"'{claim.evidence_classification.value}' but cites no evidence references"
            )
        for ref in claim.evidence_references:
            for error in validate_evidence_reference(ref, index):
                reference_errors.append(f"claim[{i}] ({claim.category.value}): {error}")

    return ValidationResult(
        missing_evidence_errors=tuple(missing_evidence_errors),
        reference_errors=tuple(reference_errors),
    )
