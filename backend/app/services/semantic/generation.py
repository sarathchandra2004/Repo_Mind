"""Orchestrates one semantic-explanation generation attempt for a single
node: build prompt -> call provider -> validate structured output ->
validate source references -> persist.

Deliberately standalone: not wired into app/services/ingestion.py's
pipeline, and exposes no new API route
(docs/DEVELOPMENT_PLAN.md Phase 3 — "APIs: none new for end users yet").
Callers (tests today; a future CLI/API in Phase 3B+) invoke
`generate_explanation()` directly.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.logging import get_logger, log_extra
from app.models.analysis_job import AnalysisJob
from app.models.enums import EvidenceClassification, SemanticValidationStatus, VerificationStatus
from app.models.node import Node
from app.models.repository import Repository
from app.models.semantic_explanation import SemanticExplanation, SemanticExplanationClaim
from app.schemas.semantic import ClaimVerificationResult, ExplanationClaimDraft, SemanticExplanationDraft
from app.services.llm.base import LLMProvider
from app.services.llm.errors import LLMError, LLMStructuredOutputError
from app.services.llm.pricing import estimate_cost_usd
from app.services.llm.structured import generate_structured
from app.services.llm.types import LLMUsage
from app.services.semantic import claim_verification, prompt as prompt_builder
from app.services.semantic.citation import citable_symbols
from app.services.semantic.deterministic_checks import ClaimCheckOutcome, run_deterministic_checks
from app.services.semantic.function_context import FunctionContext
from app.services.semantic.validation import build_snapshot_index, validate_draft

logger = get_logger(__name__)


@dataclass(frozen=True)
class ClaimVerificationOutcome:
    """Layer 4's per-claim merge of Layer 2 (deterministic) + Layer 3 (LLM
    evidence review) outcomes. Never upgrades a claim's classification —
    only holds it unchanged or downgrades it toward UNKNOWN.
    """

    final_classification: EvidenceClassification
    llm_evidence_classification: EvidenceClassification | None
    """Set only when final_classification differs from what the model
    originally emitted — i.e. only on downgrade."""
    verification_status: VerificationStatus
    verification_notes: list[str]


def _downgrade_one_step(classification: EvidenceClassification) -> EvidenceClassification:
    if classification in (EvidenceClassification.CONFIRMED_BY_CODE, EvidenceClassification.DOCUMENTED):
        return EvidenceClassification.INFERRED
    return EvidenceClassification.UNKNOWN


def merge_claim_outcomes(
    claims: list[ExplanationClaimDraft],
    *,
    layer2: list[ClaimCheckOutcome],
    layer3: ClaimVerificationResult | None,
) -> list[ClaimVerificationOutcome]:
    layer3_by_index = {item.claim_index: item for item in layer3.verifications} if layer3 is not None else {}

    outcomes: list[ClaimVerificationOutcome] = []
    for i, claim in enumerate(claims):
        l2 = layer2[i]
        l3 = layer3_by_index.get(i)

        contradicted = l2.status == "contradicted" or (l3 is not None and l3.verdict == "contradicted")
        passed = l2.status == "passed" or (l3 is not None and l3.verdict == "supported")

        notes: list[str] = []
        if contradicted:
            notes.extend(l2.notes)
            if l3 is not None and l3.verdict == "contradicted" and l3.notes:
                notes.append(f"layer3: {l3.notes}")
            final_classification = _downgrade_one_step(claim.evidence_classification)
            llm_evidence_classification = (
                claim.evidence_classification if final_classification != claim.evidence_classification else None
            )
            outcomes.append(
                ClaimVerificationOutcome(
                    final_classification=final_classification,
                    llm_evidence_classification=llm_evidence_classification,
                    verification_status=VerificationStatus.CONTRADICTED,
                    verification_notes=notes,
                )
            )
        elif passed:
            notes.extend(l2.notes)
            if l3 is not None and l3.verdict == "supported" and l3.notes:
                notes.append(f"layer3: {l3.notes}")
            outcomes.append(
                ClaimVerificationOutcome(
                    final_classification=claim.evidence_classification,
                    llm_evidence_classification=None,
                    verification_status=VerificationStatus.AUTO_VALIDATED,
                    verification_notes=notes,
                )
            )
        else:
            outcomes.append(
                ClaimVerificationOutcome(
                    final_classification=claim.evidence_classification,
                    llm_evidence_classification=None,
                    verification_status=VerificationStatus.UNVERIFIED,
                    verification_notes=[],
                )
            )
    return outcomes


class GenerationError(Exception):
    """Raised for preconditions the caller controls (e.g. an analysis job
    with no recorded commit_sha) rather than provider failures. A
    provider failing is an expected, recoverable outcome that still
    deserves a persisted record (see PROVIDER_ERROR); a missing
    precondition is a caller bug and is never persisted as a row.
    """


def generate_explanation(
    db: Session,
    *,
    node: Node,
    job: AnalysisJob,
    repository: Repository,
    provider: LLMProvider,
    settings: Settings,
    commit_sha: str | None = None,
    function_context: FunctionContext | None = None,
) -> SemanticExplanation:
    """Generates (or re-generates) the semantic explanation for `node`.

    `commit_sha` defaults to `job.commit_sha`; passing an explicit value
    that does not match is rejected before any LLM call is made (see
    REJECTED_SOURCE_REFERENCE below) — this is what lets the "incorrect
    commit references" scenario be tested deterministically without a
    provider call.

    On success, the new row's `is_current=True` and any previously
    current row for this node is flipped to `is_current=False` in the
    same transaction. Rows that fail validation are still persisted (for
    auditability of what was rejected and why) but are never marked
    `is_current`.

    `function_context`, when provided (Phase 3B — see
    app/services/semantic/function_context.py), both enriches the prompt
    with real source text and runs Layers 2-4 (deterministic fact-
    checking, bounded LLM evidence review, and their merge) against the
    resulting claims once they pass Layer 1 structural validation. When
    omitted, behavior is unchanged from Phase 3A: no source text in the
    prompt, no Layer 2/3/4 verification, claims persist at their
    verification-status default (UNVERIFIED).
    """
    if job.commit_sha is None:
        raise GenerationError(
            "analysis job has no commit_sha recorded; cannot generate a semantic explanation"
        )

    effective_commit_sha = commit_sha if commit_sha is not None else job.commit_sha

    if effective_commit_sha != job.commit_sha:
        return _persist(
            db,
            node=node,
            job=job,
            repository=repository,
            provider_name=provider.name,
            model=settings.llm_model,
            commit_sha=effective_commit_sha,
            validation_status=SemanticValidationStatus.REJECTED_SOURCE_REFERENCE,
            errors=[
                f"commit_sha '{effective_commit_sha}' does not match "
                f"analysis job commit '{job.commit_sha}'"
            ],
            claims=[],
            usage=LLMUsage(input_tokens=None, output_tokens=None),
        )

    request = prompt_builder.build_request(node, settings=settings, function_context=function_context)

    try:
        draft, response = generate_structured(
            provider,
            request,
            response_model=SemanticExplanationDraft,
            max_retries=settings.llm_max_retries,
            max_output_chars=settings.llm_max_output_tokens * 8,
        )
    except LLMStructuredOutputError as exc:
        logger.warning(
            "Semantic explanation generation rejected: schema validation failed",
            extra=log_extra(node_id=str(node.id), provider=provider.name, error=str(exc)),
        )
        return _persist(
            db,
            node=node,
            job=job,
            repository=repository,
            provider_name=provider.name,
            model=settings.llm_model,
            commit_sha=effective_commit_sha,
            validation_status=SemanticValidationStatus.REJECTED_SCHEMA,
            errors=[str(exc)],
            claims=[],
            usage=LLMUsage(input_tokens=None, output_tokens=None),
        )
    except LLMError as exc:
        logger.warning(
            "Semantic explanation generation failed: provider error",
            extra=log_extra(node_id=str(node.id), provider=provider.name, error=str(exc)),
        )
        return _persist(
            db,
            node=node,
            job=job,
            repository=repository,
            provider_name=provider.name,
            model=settings.llm_model,
            commit_sha=effective_commit_sha,
            validation_status=SemanticValidationStatus.PROVIDER_ERROR,
            errors=[str(exc)],
            claims=[],
            usage=LLMUsage(input_tokens=None, output_tokens=None),
        )

    supplemental_symbols: frozenset[str] = frozenset()
    if function_context is not None:
        supplemental_symbols = frozenset(
            f"{function_context.relative_path}::{symbol}"
            for symbol in citable_symbols(node, function_context)
        )
    index = build_snapshot_index(
        db,
        analysis_job_id=job.id,
        repository_id=repository.id,
        supplemental_symbols=supplemental_symbols,
    )
    result = validate_draft(draft, index=index)

    if result.reference_errors:
        validation_status = SemanticValidationStatus.REJECTED_SOURCE_REFERENCE
    elif result.missing_evidence_errors:
        validation_status = SemanticValidationStatus.REJECTED_EVIDENCE
    else:
        validation_status = SemanticValidationStatus.VALID

    claim_outcomes: list[ClaimVerificationOutcome] | None = None
    if validation_status == SemanticValidationStatus.VALID and function_context is not None:
        layer2 = run_deterministic_checks(draft.claims, context=function_context)
        layer3 = claim_verification.run_claim_verification(
            provider, draft.claims, node=node, function_context=function_context, settings=settings
        )
        claim_outcomes = merge_claim_outcomes(draft.claims, layer2=layer2, layer3=layer3)

    return _persist(
        db,
        node=node,
        job=job,
        repository=repository,
        provider_name=response.provider,
        model=response.model,
        commit_sha=effective_commit_sha,
        validation_status=validation_status,
        errors=list(result.errors),
        claims=draft.claims,
        usage=response.usage,
        claim_outcomes=claim_outcomes,
    )


def _persist(
    db: Session,
    *,
    node: Node,
    job: AnalysisJob,
    repository: Repository,
    provider_name: str,
    model: str,
    commit_sha: str,
    validation_status: SemanticValidationStatus,
    errors: list[str],
    claims: list[ExplanationClaimDraft],
    usage: LLMUsage,
    claim_outcomes: list[ClaimVerificationOutcome] | None = None,
) -> SemanticExplanation:
    is_current = validation_status == SemanticValidationStatus.VALID

    if is_current:
        # Supersede the previous current row for this node, if any — a
        # regeneration keeps history rather than deleting it (see the
        # partial unique index in alembic/versions/0003_semantic_explanations.py).
        db.execute(
            update(SemanticExplanation)
            .where(SemanticExplanation.target_node_id == node.id, SemanticExplanation.is_current.is_(True))
            .values(is_current=False)
        )

    explanation = SemanticExplanation(
        analysis_job_id=job.id,
        repository_id=repository.id,
        target_node_id=node.id,
        commit_sha=commit_sha,
        provider=provider_name,
        model=model,
        validation_status=validation_status,
        validation_errors=errors,
        is_current=is_current,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        estimated_cost_usd=estimate_cost_usd(model, usage),
        generated_at=datetime.now(timezone.utc),
    )
    if claim_outcomes is not None:
        explanation.claims = [
            SemanticExplanationClaim(
                category=claim.category,
                text=claim.text,
                evidence_classification=outcome.final_classification,
                evidence_references=[ref.model_dump(mode="json") for ref in claim.evidence_references],
                llm_evidence_classification=outcome.llm_evidence_classification,
                verification_status=outcome.verification_status,
                verification_notes=list(outcome.verification_notes),
            )
            for claim, outcome in zip(claims, claim_outcomes)
        ]
    else:
        explanation.claims = [
            SemanticExplanationClaim(
                category=claim.category,
                text=claim.text,
                evidence_classification=claim.evidence_classification,
                evidence_references=[ref.model_dump(mode="json") for ref in claim.evidence_references],
            )
            for claim in claims
        ]

    db.add(explanation)
    db.flush()

    logger.info(
        "Semantic explanation generated",
        extra=log_extra(
            node_id=str(node.id),
            explanation_id=str(explanation.id),
            validation_status=validation_status.value,
            is_current=is_current,
            claim_count=len(claims),
        ),
    )
    return explanation
