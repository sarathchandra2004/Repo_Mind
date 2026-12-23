"""Unit tests for app/services/semantic/generation.py::merge_claim_outcomes
(Layer 4) — the deterministic merge of Layer 2 (deterministic_checks.py)
and Layer 3 (claim_verification.py) outcomes. Pure function, no DB.
"""
from app.models.enums import ClaimCategory, EvidenceClassification, VerificationStatus
from app.schemas.semantic import ClaimVerificationItem, ClaimVerificationResult, ExplanationClaimDraft
from app.services.semantic.deterministic_checks import ClaimCheckOutcome
from app.services.semantic.generation import merge_claim_outcomes


def _claim(classification=EvidenceClassification.CONFIRMED_BY_CODE, category=ClaimCategory.PURPOSE):
    return ExplanationClaimDraft(category=category, text="Some claim.", evidence_classification=classification, evidence_references=[])


def _verification_result(items):
    return ClaimVerificationResult(verifications=[ClaimVerificationItem(**item) for item in items])


def test_layer2_pass_and_no_layer3_marks_auto_validated_unchanged():
    claims = [_claim()]
    layer2 = [ClaimCheckOutcome("passed", ("known parameter",))]

    [outcome] = merge_claim_outcomes(claims, layer2=layer2, layer3=None)

    assert outcome.final_classification == EvidenceClassification.CONFIRMED_BY_CODE
    assert outcome.llm_evidence_classification is None
    assert outcome.verification_status == VerificationStatus.AUTO_VALIDATED


def test_layer2_contradicted_downgrades_confirmed_by_code_to_inferred():
    claims = [_claim(classification=EvidenceClassification.CONFIRMED_BY_CODE)]
    layer2 = [ClaimCheckOutcome("contradicted", ("mismatch",))]

    [outcome] = merge_claim_outcomes(claims, layer2=layer2, layer3=None)

    assert outcome.final_classification == EvidenceClassification.INFERRED
    assert outcome.llm_evidence_classification == EvidenceClassification.CONFIRMED_BY_CODE
    assert outcome.verification_status == VerificationStatus.CONTRADICTED
    assert "mismatch" in outcome.verification_notes[0]


def test_layer2_contradicted_downgrades_documented_to_inferred():
    claims = [_claim(classification=EvidenceClassification.DOCUMENTED)]
    layer2 = [ClaimCheckOutcome("contradicted", ("mismatch",))]

    [outcome] = merge_claim_outcomes(claims, layer2=layer2, layer3=None)

    assert outcome.final_classification == EvidenceClassification.INFERRED


def test_layer2_contradicted_downgrades_inferred_to_unknown():
    claims = [_claim(classification=EvidenceClassification.INFERRED)]
    layer2 = [ClaimCheckOutcome("contradicted", ("mismatch",))]

    [outcome] = merge_claim_outcomes(claims, layer2=layer2, layer3=None)

    assert outcome.final_classification == EvidenceClassification.UNKNOWN


def test_layer3_contradiction_alone_also_downgrades():
    claims = [_claim(classification=EvidenceClassification.CONFIRMED_BY_CODE)]
    layer2 = [ClaimCheckOutcome("not_applicable")]
    layer3 = _verification_result([{"claim_index": 0, "verdict": "contradicted", "notes": "source disagrees"}])

    [outcome] = merge_claim_outcomes(claims, layer2=layer2, layer3=layer3)

    assert outcome.final_classification == EvidenceClassification.INFERRED
    assert outcome.verification_status == VerificationStatus.CONTRADICTED
    assert any("source disagrees" in note for note in outcome.verification_notes)


def test_contradiction_from_either_layer_always_wins_over_a_pass_from_the_other():
    claims = [_claim(classification=EvidenceClassification.CONFIRMED_BY_CODE)]
    layer2 = [ClaimCheckOutcome("passed", ("known parameter",))]
    layer3 = _verification_result([{"claim_index": 0, "verdict": "contradicted", "notes": "actually wrong"}])

    [outcome] = merge_claim_outcomes(claims, layer2=layer2, layer3=layer3)

    assert outcome.verification_status == VerificationStatus.CONTRADICTED
    assert outcome.final_classification == EvidenceClassification.INFERRED


def test_layer3_supported_without_layer2_marks_auto_validated():
    claims = [_claim(classification=EvidenceClassification.INFERRED)]
    layer2 = [ClaimCheckOutcome("not_applicable")]
    layer3 = _verification_result([{"claim_index": 0, "verdict": "supported", "notes": "matches source"}])

    [outcome] = merge_claim_outcomes(claims, layer2=layer2, layer3=layer3)

    assert outcome.verification_status == VerificationStatus.AUTO_VALIDATED
    assert outcome.final_classification == EvidenceClassification.INFERRED
    assert outcome.llm_evidence_classification is None


def test_both_layers_not_applicable_or_unsupported_leaves_claim_unverified():
    claims = [_claim(classification=EvidenceClassification.INFERRED)]
    layer2 = [ClaimCheckOutcome("not_applicable")]
    layer3 = _verification_result([{"claim_index": 0, "verdict": "unsupported", "notes": "not enough evidence"}])

    [outcome] = merge_claim_outcomes(claims, layer2=layer2, layer3=layer3)

    assert outcome.verification_status == VerificationStatus.UNVERIFIED
    assert outcome.final_classification == EvidenceClassification.INFERRED
    assert outcome.verification_notes == []


def test_never_upgrades_classification_even_when_both_layers_pass():
    claims = [_claim(classification=EvidenceClassification.UNKNOWN)]
    layer2 = [ClaimCheckOutcome("passed", ("ok",))]
    layer3 = _verification_result([{"claim_index": 0, "verdict": "supported", "notes": "ok"}])

    [outcome] = merge_claim_outcomes(claims, layer2=layer2, layer3=layer3)

    assert outcome.final_classification == EvidenceClassification.UNKNOWN


def test_claim_with_no_matching_layer3_index_falls_back_to_layer2_only():
    claims = [_claim(), _claim()]
    layer2 = [ClaimCheckOutcome("passed", ("ok",)), ClaimCheckOutcome("not_applicable")]
    layer3 = _verification_result([{"claim_index": 0, "verdict": "supported", "notes": "ok"}])

    outcomes = merge_claim_outcomes(claims, layer2=layer2, layer3=layer3)

    assert outcomes[0].verification_status == VerificationStatus.AUTO_VALIDATED
    assert outcomes[1].verification_status == VerificationStatus.UNVERIFIED


def test_outcomes_returned_in_same_order_as_claims():
    claims = [_claim(), _claim(), _claim()]
    layer2 = [
        ClaimCheckOutcome("contradicted", ("bad",)),
        ClaimCheckOutcome("passed", ("ok",)),
        ClaimCheckOutcome("not_applicable"),
    ]

    outcomes = merge_claim_outcomes(claims, layer2=layer2, layer3=None)

    assert [o.verification_status for o in outcomes] == [
        VerificationStatus.CONTRADICTED,
        VerificationStatus.AUTO_VALIDATED,
        VerificationStatus.UNVERIFIED,
    ]
