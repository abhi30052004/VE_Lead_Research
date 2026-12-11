from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.core.config import get_settings
from app.schemas.research import (
    BusinessActivityReport,
    LegalReport,
    OpportunityReport,
    ReputationReport,
    RiskReport,
    WebsiteReport,
)
from app.services.pipeline.cross_verifier import ConflictDraft
from app.services.pipeline.normalization import analyze_email_domain


@dataclass
class ScoreFactorDraft:
    score_name: str
    factor: str
    weight: float
    contribution: float
    reasoning: str
    evidence_ids: list[str]
    confidence: float
    missing_info: str | None = None


@dataclass
class ScorecardDraft:
    identity_confidence: float
    credibility: float
    risk: float
    opportunity: float
    research_coverage: float
    rationale: str
    missing_information: list[str] = field(default_factory=list)
    factors: list[ScoreFactorDraft] = field(default_factory=list)


def _clamp(val: float) -> float:
    return round(max(0.0, min(100.0, val)), 1)


def compute_deterministic_scores(
    *,
    lead_email: str,
    website_report: WebsiteReport,
    legal_report: LegalReport,
    reputation_report: ReputationReport,
    business_report: BusinessActivityReport,
    risk_report: RiskReport,
    opportunity_report: OpportunityReport,
    conflicts: list[ConflictDraft],
    total_evidence_count: int,
) -> ScorecardDraft:
    """
    Deterministic Python scoring across all 5 dimensions (0-100).
    Rule: High opportunity NEVER reduces risk. Missing/uncovered data reduces coverage, never inflates risk.
    """
    settings = get_settings()
    factors: list[ScoreFactorDraft] = []
    missing_info: list[str] = []

    email_check = analyze_email_domain(lead_email, website_report.domain)

    # --- 1. Identity Confidence (0-100) ---
    id_score = 15.0  # base from lead input
    if website_report.reachable and website_report.dns_resolved:
        contrib = 25.0
        id_score += contrib
        factors.append(
            ScoreFactorDraft(
                score_name="identity_confidence",
                factor="Reachable official website & DNS",
                weight=0.25,
                contribution=contrib,
                reasoning=f"Domain '{website_report.domain}' resolved and returned HTTP {website_report.http_status}.",
                evidence_ids=website_report.evidence_ids[:2],
                confidence=0.9,
            )
        )
    else:
        missing_info.append("Official website could not be reached or verified.")
        factors.append(
            ScoreFactorDraft(
                score_name="identity_confidence",
                factor="Website reachability",
                weight=0.25,
                contribution=0.0,
                reasoning="Website unavailable or unverified.",
                evidence_ids=[],
                confidence=0.7,
                missing_info="Reachable website",
            )
        )

    if email_check["matches_website_domain"] is True and not email_check["is_free_mail"]:
        contrib = 20.0
        id_score += contrib
        factors.append(
            ScoreFactorDraft(
                score_name="identity_confidence",
                factor="Corporate email-domain match",
                weight=0.20,
                contribution=contrib,
                reasoning="Lead email domain matches official website domain.",
                evidence_ids=website_report.evidence_ids[:1],
                confidence=0.95,
            )
        )
    elif email_check["matches_website_domain"] is False and not email_check["is_free_mail"]:
        id_score -= 10.0
        factors.append(
            ScoreFactorDraft(
                score_name="identity_confidence",
                factor="Email-domain mismatch",
                weight=0.20,
                contribution=-10.0,
                reasoning="Business email domain differs from website domain.",
                evidence_ids=website_report.evidence_ids[:1],
                confidence=0.9,
            )
        )

    if legal_report.match_found:
        contrib = round(30.0 * max(0.4, legal_report.match_confidence), 1)
        id_score += contrib
        factors.append(
            ScoreFactorDraft(
                score_name="identity_confidence",
                factor="Public registry verification",
                weight=0.30,
                contribution=contrib,
                reasoning=legal_report.match_reasoning or "Matched public registry record.",
                evidence_ids=legal_report.evidence_ids[:2],
                confidence=legal_report.match_confidence,
            )
        )
    elif legal_report.coverage_status == "NOT_COVERED":
        # Unknown registry coverage is not negative; award partial web-identity allowance when domain is established & TLS-valid
        if website_report.reachable and website_report.tls_valid and (website_report.domain_age_days or 0) >= 365:
            id_score += 15.0
        missing_info.append(f"National corporate registry for {legal_report.country} is not covered.")
        factors.append(
            ScoreFactorDraft(
                score_name="identity_confidence",
                factor="Registry coverage",
                weight=0.30,
                contribution=15.0 if (website_report.reachable and website_report.tls_valid and (website_report.domain_age_days or 0) >= 365) else 0.0,
                reasoning=f"Registry for {legal_report.country} is NOT_COVERED; treated as unknown (non-negative).",
                evidence_ids=legal_report.evidence_ids[:1],
                confidence=0.6,
                missing_info=f"Registry coverage for {legal_report.country}",
            )
        )

    linked_socials = [p for p in reputation_report.profiles if p.links_to_official_domain]
    if linked_socials:
        contrib = 15.0
        id_score += contrib
        factors.append(
            ScoreFactorDraft(
                score_name="identity_confidence",
                factor="Verified social profile backlinks",
                weight=0.15,
                contribution=contrib,
                reasoning=f"Found {len(linked_socials)} social profile(s) linking to the official domain.",
                evidence_ids=reputation_report.evidence_ids[:2],
                confidence=0.85,
            )
        )
    elif reputation_report.profiles:
        id_score += 7.0

    # --- 2. Credibility (0-100) ---
    cred_score = 20.0
    if website_report.tls_valid:
        cred_score += 15.0
        factors.append(
            ScoreFactorDraft(
                score_name="credibility",
                factor="Valid TLS certificate",
                weight=0.15,
                contribution=15.0,
                reasoning="HTTPS TLS certificate validated.",
                evidence_ids=website_report.evidence_ids[:1],
                confidence=0.95,
            )
        )
    if website_report.domain_age_days is not None:
        if website_report.domain_age_days >= 365:
            cred_score += 20.0
            factors.append(
                ScoreFactorDraft(
                    score_name="credibility",
                    factor="Established domain age",
                    weight=0.20,
                    contribution=20.0,
                    reasoning=f"Domain age is {website_report.domain_age_days} days (>= 1 year).",
                    evidence_ids=website_report.evidence_ids[:1],
                    confidence=0.9,
                )
            )
        elif website_report.domain_age_days >= settings.domain_new_age_days:
            cred_score += 10.0
    else:
        missing_info.append("Domain registration age (RDAP) unavailable.")

    if len(website_report.pages_crawled) >= 2 and not website_report.is_parked and not website_report.has_placeholder_text:
        cred_score += 20.0
        factors.append(
            ScoreFactorDraft(
                score_name="credibility",
                factor="Substantive multi-page website content",
                weight=0.20,
                contribution=20.0,
                reasoning=f"Crawled {len(website_report.pages_crawled)} substantive pages without placeholder/parked signals.",
                evidence_ids=website_report.evidence_ids[:2],
                confidence=0.85,
            )
        )

    if legal_report.match_found and (legal_report.legal_status or "").lower() not in ("dissolved", "liquidation"):
        cred_score += 15.0
    if business_report.identifiable_clients_or_projects:
        cred_score += 10.0

    # --- 3. Risk (0-100) — High opportunity NEVER reduces risk ---
    risk_score = 10.0  # baseline low residual uncertainty
    if not website_report.reachable:
        risk_score += 25.0
        factors.append(
            ScoreFactorDraft(
                score_name="risk",
                factor="Website unreachable",
                weight=0.25,
                contribution=25.0,
                reasoning="Supplied/discovered website could not be reached.",
                evidence_ids=website_report.evidence_ids[:1],
                confidence=0.85,
            )
        )
    if website_report.is_parked:
        risk_score += 35.0
        factors.append(
            ScoreFactorDraft(
                score_name="risk",
                factor="Parked domain detected",
                weight=0.35,
                contribution=35.0,
                reasoning="Website exhibits parked-domain sale/placeholder signals.",
                evidence_ids=website_report.evidence_ids[:1],
                confidence=0.9,
            )
        )
    if website_report.has_placeholder_text:
        risk_score += 20.0
        factors.append(
            ScoreFactorDraft(
                score_name="risk",
                factor="Placeholder website text",
                weight=0.20,
                contribution=20.0,
                reasoning="Website contains placeholder or unfinished template copy.",
                evidence_ids=website_report.evidence_ids[:1],
                confidence=0.85,
            )
        )
    if website_report.domain_age_days is not None and website_report.domain_age_days < settings.domain_new_age_days:
        age_risk = 30.0 if website_report.domain_age_days < 60 else 25.0
        risk_score += age_risk
        factors.append(
            ScoreFactorDraft(
                score_name="risk",
                factor="Newly registered domain",
                weight=0.25,
                contribution=age_risk,
                reasoning=f"Domain age ({website_report.domain_age_days} days) is below {settings.domain_new_age_days}-day threshold.",
                evidence_ids=website_report.evidence_ids[:1],
                confidence=0.9,
            )
        )
    if (
        legal_report.coverage_status == "COVERED"
        and not legal_report.match_found
        and (email_check["is_free_mail"] or (website_report.domain_age_days is not None and website_report.domain_age_days < settings.domain_new_age_days))
    ):
        risk_score += 5.0
    if email_check["is_free_mail"]:
        risk_score += 15.0
        factors.append(
            ScoreFactorDraft(
                score_name="risk",
                factor="Free-mail contact address",
                weight=0.15,
                contribution=15.0,
                reasoning=f"Lead uses free-mail domain '{email_check['email_domain']}'.",
                evidence_ids=[],
                confidence=0.95,
            )
        )
    elif email_check["matches_website_domain"] is False:
        risk_score += 20.0
        factors.append(
            ScoreFactorDraft(
                score_name="risk",
                factor="Email vs website domain mismatch",
                weight=0.20,
                contribution=20.0,
                reasoning="Business email domain differs from company website domain.",
                evidence_ids=website_report.evidence_ids[:1],
                confidence=0.9,
            )
        )
    if "missing_public_contact_details" in website_report.authenticity_flags and website_report.reachable:
        risk_score += 10.0

    for c in conflicts:
        if c.field == "business_activity":
            continue
        add = 15.0 if c.severity == "HIGH" else (8.0 if c.severity == "MEDIUM" else 4.0)
        risk_score += add
        factors.append(
            ScoreFactorDraft(
                score_name="risk",
                factor=f"Cross-verification conflict: {c.field}",
                weight=0.15,
                contribution=add,
                reasoning=c.description,
                evidence_ids=c.evidence_ids[:2],
                confidence=c.confidence,
            )
        )

    if legal_report.official_warnings:
        risk_score += 35.0
        factors.append(
            ScoreFactorDraft(
                score_name="risk",
                factor="Official registry/regulatory warning",
                weight=0.35,
                contribution=35.0,
                reasoning="; ".join(legal_report.official_warnings),
                evidence_ids=legal_report.evidence_ids[:2],
                confidence=0.95,
            )
        )

    if "generic_template_boilerplate" in website_report.authenticity_flags or "identical_content_across_pages" in website_report.authenticity_flags:
        risk_score += 15.0

    # --- 4. Opportunity (0-100) ---
    opp_score = 20.0
    high_recs = [r for r in opportunity_report.recommendations if r.suitability == "HIGH"]
    med_recs = [r for r in opportunity_report.recommendations if r.suitability == "MEDIUM"]
    opp_contrib = min(45.0, len(high_recs) * 15.0 + len(med_recs) * 8.0)
    opp_score += opp_contrib
    if opp_contrib > 0:
        factors.append(
            ScoreFactorDraft(
                score_name="opportunity",
                factor="Matched VE service & tech opportunities",
                weight=0.45,
                contribution=opp_contrib,
                reasoning=f"Identified {len(high_recs)} HIGH and {len(med_recs)} MEDIUM suitability service opportunities.",
                evidence_ids=opportunity_report.evidence_ids[:3],
                confidence=0.75,
            )
        )
    if business_report.hiring_and_expansion_signals:
        opp_score += 15.0
        factors.append(
            ScoreFactorDraft(
                score_name="opportunity",
                factor="Hiring & expansion signals",
                weight=0.15,
                contribution=15.0,
                reasoning=f"Observed {len(business_report.hiring_and_expansion_signals)} active hiring/growth signal(s).",
                evidence_ids=business_report.evidence_ids[:2],
                confidence=0.8,
            )
        )
    if business_report.technology_and_ops_capabilities:
        opp_score += 10.0

    # --- 5. Research Coverage (0-100) ---
    cov = 0.0
    if website_report.reachable:
        cov += 25.0
    if website_report.domain_age_days is not None:
        cov += 15.0
    if legal_report.match_found:
        cov += 25.0
    elif legal_report.coverage_status == "NOT_COVERED":
        cov += 10.0  # registry attempted & explicitly documented as uncovered
    if reputation_report.profiles or reputation_report.public_reviews_summary:
        cov += 15.0
    if business_report.services_and_products or business_report.industry != "Unknown":
        cov += 10.0
    if total_evidence_count >= 3:
        cov += 10.0

    factors.append(
        ScoreFactorDraft(
            score_name="research_coverage",
            factor="Multi-pillar public data coverage",
            weight=1.0,
            contribution=_clamp(cov),
            reasoning=f"Collected {total_evidence_count} evidence record(s) across website, domain, registry ({legal_report.coverage_status}), social, and business activity.",
            evidence_ids=[],
            confidence=0.95,
        )
    )

    id_final = _clamp(id_score)
    cred_final = _clamp(cred_score)
    risk_final = _clamp(risk_score)
    opp_final = _clamp(opp_score)
    cov_final = _clamp(cov)

    rationale = (
        f"Identity Confidence={id_final}, Credibility={cred_final}, Risk={risk_final}, "
        f"Opportunity={opp_final}, Coverage={cov_final}. "
        f"Conflicts={len(conflicts)}, Evidence records={total_evidence_count}."
    )
    return ScorecardDraft(
        identity_confidence=id_final,
        credibility=cred_final,
        risk=risk_final,
        opportunity=opp_final,
        research_coverage=cov_final,
        rationale=rationale,
        missing_information=sorted(set(missing_info)),
        factors=factors,
    )
