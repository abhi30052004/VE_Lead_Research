from __future__ import annotations

from dataclasses import dataclass

from app.core.config import get_settings
from app.schemas.research import LegalReport, RegulatoryNewsReport, RiskReport
from app.services.pipeline.cross_verifier import ConflictDraft
from app.services.pipeline.scoring import ScorecardDraft

TRIAGE_RULE_VERSION = "2026.12.phase9"


@dataclass
class TriageDraft:
    tier: str  # LOW | MEDIUM | HIGH
    action: str  # PROCEED | REVIEW | ESCALATE
    insufficient_data: bool
    rule_fired: str
    rule_version: str = TRIAGE_RULE_VERSION


def evaluate_triage(
    scorecard: ScorecardDraft,
    legal_report: LegalReport,
    conflicts: list[ConflictDraft],
    risk_report: RiskReport | None = None,
    regulatory_news_report: RegulatoryNewsReport | None = None,
) -> TriageDraft:
    """
    Deterministic triage engine evaluating provisional configured rules.
    High opportunity never lowers risk or overrides High risk / identity uncertainty.
    """
    settings = get_settings()
    validated_adverse = bool(risk_report and any(f.status == "PRESENT" and f.evidence_ids and f.confidence >= 0.7 for f in risk_report.flags))
    has_official_warning = bool(legal_report.official_warnings and legal_report.evidence_ids and legal_report.match_found) or bool(
        regulatory_news_report and regulatory_news_report.verification_status == "VERIFIED" and regulatory_news_report.evidence_ids and regulatory_news_report.material_regulatory_actions)
    material_conflicts = [c for c in conflicts if c.severity in ("MEDIUM", "HIGH")]

    # Rule 1: Official warning with identity confidence >= 80
    if has_official_warning and scorecard.identity_confidence >= settings.triage_official_warning_identity_threshold:
        return TriageDraft(
            tier="HIGH",
            action="ESCALATE",
            insufficient_data=False,
            rule_fired=f"RULE_1_OFFICIAL_WARNING_AND_IDENTITY_GE_{settings.triage_official_warning_identity_threshold}",
        )

    # Rule 2: Risk >= 65
    if scorecard.risk >= settings.triage_high_risk_threshold and (validated_adverse or has_official_warning):
        return TriageDraft(
            tier="HIGH",
            action="ESCALATE",
            insufficient_data=False,
            rule_fired=f"RULE_2_RISK_GE_{settings.triage_high_risk_threshold}",
        )

    # Rule 2B: Serious evidence-backed findings escalated by A5
    if risk_report is not None and risk_report.escalation_recommended:
        has_high_escalated = any(
            f.escalate_for_review and f.severity == "HIGH" and f.status == "PRESENT" and bool(f.evidence_ids) and f.confidence >= 0.7
            for f in risk_report.flags
        )
        if has_high_escalated:
            return TriageDraft(
                tier="HIGH",
                action="ESCALATE",
                insufficient_data=False,
                rule_fired="RULE_2B_SERIOUS_EVIDENCE_BACKED_RISK",
            )

    # Rule 3: Risk 35-64 or material conflicts
    if scorecard.risk >= settings.triage_medium_risk_threshold or bool(material_conflicts):
        return TriageDraft(
            tier="MEDIUM",
            action="REVIEW",
            insufficient_data=scorecard.research_coverage < settings.triage_min_coverage_threshold,
            rule_fired=(
                f"RULE_3_RISK_GE_{settings.triage_medium_risk_threshold}_OR_MATERIAL_CONFLICTS"
            ),
        )

    # Rule 4: Coverage < 50% or identity confidence < 60
    if (
        scorecard.research_coverage < settings.triage_min_coverage_threshold
        or scorecard.identity_confidence < settings.triage_min_identity_review_threshold
    ):
        return TriageDraft(
            tier="MEDIUM",
            action="REVIEW",
            insufficient_data=True,
            rule_fired=(
                f"RULE_4_INSUFFICIENT_DATA_COV_LT_{settings.triage_min_coverage_threshold}"
                f"_OR_ID_LT_{settings.triage_min_identity_review_threshold}"
            ),
        )

    # Rule 5: Risk < 35 and identity confidence >= 70
    if (
        scorecard.risk < settings.triage_medium_risk_threshold
        and scorecard.identity_confidence >= settings.triage_low_identity_min_threshold
    ):
        return TriageDraft(
            tier="LOW",
            action="PROCEED",
            insufficient_data=False,
            rule_fired=f"RULE_5_RISK_LT_{settings.triage_medium_risk_threshold}_AND_IDENTITY_GE_{settings.triage_low_identity_min_threshold}",
        )

    # Safe fallback: route to human review
    return TriageDraft(
        tier="MEDIUM",
        action="REVIEW",
        insufficient_data=False,
        rule_fired="RULE_6_DEFAULT_HUMAN_REVIEW",
    )
