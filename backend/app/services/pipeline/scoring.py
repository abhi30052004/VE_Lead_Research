from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from app.core.config import get_settings
from app.schemas.research import (
    BusinessActivityReport,
    LegalReport,
    OpportunityReport,
    RegulatoryNewsReport,
    ReputationReport,
    RiskReport,
    WebsiteReport,
)
from app.services.pipeline.cross_verifier import ConflictDraft
from app.services.pipeline.curator import parse_publication_date
from app.services.pipeline.normalization import analyze_email_domain

SCORING_RULE_VERSION = "2026.12.evidence-coverage"

_VERIFICATION_MULTIPLIER = {
    "VERIFIED": 1.0,
    "CORROBORATED": 0.95,
    "PARTIALLY_VERIFIED": 0.85,
    "SELF_REPORTED": 0.65,
    "INFERRED": 0.60,
    "UNVERIFIED": 0.40,
}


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
    rule_version: str = SCORING_RULE_VERSION


def _clamp(val: float) -> float:
    return round(max(0.0, min(100.0, val)), 1)


def _evidence_weight(evidence_ids: list[str], ev_map: dict[str, Any]) -> tuple[float, list[str]]:
    """
    Weight evidence by relevance, authority, entity match, and verification status,
    while deduplicating correlated/syndicated evidence groups.
    """
    if not ev_map or not evidence_ids:
        return 1.0, evidence_ids

    dedup_eids: list[str] = []
    seen_groups: set[str] = set()
    weights: list[float] = []

    for eid in evidence_ids:
        ev = ev_map.get(eid)
        if ev is None:
            continue
        rel = float(getattr(ev, "entity_relevance_score", 1.0))
        if rel < 0.35:
            continue  # Exclude irrelevant sources from boosting scores
        gid = getattr(ev, "dedup_group_id", None) or eid
        if gid in seen_groups:
            continue  # Prevent duplicated contributions from syndicated/correlated evidence
        seen_groups.add(gid)
        dedup_eids.append(eid)

        auth = float(getattr(ev, "authority_rank", 0.7))
        vstat = str(getattr(ev, "verification_status", "PARTIALLY_VERIFIED")).upper()
        v_mult = _VERIFICATION_MULTIPLIER.get(vstat, 0.75)
        weights.append(max(0.4, min(1.0, 0.5 * auth + 0.5 * v_mult)) * max(0.5, rel))

    if not weights:
        return 0.5, []
    return round(sum(weights) / len(weights), 3), dedup_eids


def _incorporation_age_days(incorporation_date: str | None) -> int | None:
    dt = parse_publication_date(incorporation_date)
    if dt is None:
        return None
    return max(0, (datetime.now(timezone.utc) - dt).days)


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
    evidence_items: list[Any] | None = None,
    regulatory_news_report: RegulatoryNewsReport | None = None,
) -> ScorecardDraft:
    """
    Deterministic Python scoring across all 5 independent dimensions (0-100).
    - Provisional heuristic thresholds (not calibrated probabilities).
    - LLM-generated numbers never directly determine final scores.
    - High opportunity NEVER reduces risk.
    - Missing/unavailable data reduces research_coverage, NEVER inflates risk.
    """
    settings = get_settings()
    factors: list[ScoreFactorDraft] = []
    missing_info: list[str] = []
    ev_map: dict[str, Any] = {str(getattr(ev, "id", "")): ev for ev in (evidence_items or [])}

    email_check = analyze_email_domain(lead_email, website_report.domain)
    inc_age_days = _incorporation_age_days(legal_report.incorporation_date)

    # --- 1. Identity Confidence (0-100) ---
    id_score = 15.0  # base from lead input
    if website_report.reachable and website_report.dns_resolved:
        w_mult, w_evs = _evidence_weight(website_report.evidence_ids[:2], ev_map)
        contrib = round(25.0 * (0.7 + 0.3 * w_mult), 1)
        id_score += contrib
        factors.append(
            ScoreFactorDraft(
                score_name="identity_confidence",
                factor="Reachable official website & DNS",
                weight=0.25,
                contribution=contrib,
                reasoning=f"Domain '{website_report.domain}' resolved and returned HTTP {website_report.http_status}.",
                evidence_ids=w_evs,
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
        _, em_evs = _evidence_weight(website_report.evidence_ids[:1], ev_map)
        contrib = 20.0
        id_score += contrib
        factors.append(
            ScoreFactorDraft(
                score_name="identity_confidence",
                factor="Corporate email-domain match",
                weight=0.20,
                contribution=contrib,
                reasoning="Lead email domain matches official website domain.",
                evidence_ids=em_evs,
                confidence=0.95,
            )
        )
    elif email_check["matches_website_domain"] is False and not email_check["is_free_mail"]:
        _, em_evs = _evidence_weight(website_report.evidence_ids[:1], ev_map)
        id_score -= 10.0
        factors.append(
            ScoreFactorDraft(
                score_name="identity_confidence",
                factor="Email-domain mismatch",
                weight=0.20,
                contribution=-10.0,
                reasoning="Business email domain differs from website domain.",
                evidence_ids=em_evs,
                confidence=0.9,
            )
        )

    if legal_report.match_found:
        l_mult, l_evs = _evidence_weight(legal_report.evidence_ids[:2], ev_map)
        contrib = round(30.0 * max(0.4, legal_report.match_confidence) * (0.75 + 0.25 * l_mult), 1)
        id_score += contrib
        factors.append(
            ScoreFactorDraft(
                score_name="identity_confidence",
                factor="Public registry verification",
                weight=0.30,
                contribution=contrib,
                reasoning=legal_report.match_reasoning or "Matched public registry record.",
                evidence_ids=l_evs,
                confidence=legal_report.match_confidence,
            )
        )
    elif legal_report.coverage_status == "NOT_COVERED":
        web_allowance = 0.0
        id_score += web_allowance
        missing_info.append(f"National corporate registry for {legal_report.country} is not covered.")
        factors.append(
            ScoreFactorDraft(
                score_name="identity_confidence",
                factor="Registry coverage",
                weight=0.30,
                contribution=web_allowance,
                reasoning=f"Registry for {legal_report.country} is NOT_COVERED; treated as unknown (non-negative).",
                evidence_ids=legal_report.evidence_ids[:1],
                confidence=0.6,
                missing_info=f"Registry coverage for {legal_report.country}",
            )
        )

    linked_socials = [
        p for p in reputation_report.profiles
        if p.links_to_official_domain and not getattr(p, "outbound_from_official_site", False)
    ]
    if linked_socials:
        backlink_ids = [p.evidence_id for p in linked_socials if p.evidence_id]
        _, s_evs = _evidence_weight(backlink_ids[:2], ev_map)
        contrib = 15.0
        id_score += contrib
        factors.append(
            ScoreFactorDraft(
                score_name="identity_confidence",
                factor="Verified social profile backlinks",
                weight=0.15,
                contribution=contrib,
                reasoning=f"Found {len(linked_socials)} social profile(s) linking to the official domain.",
                evidence_ids=s_evs,
                confidence=0.85,
            )
        )
    elif reputation_report.profiles:
        _, s_evs = _evidence_weight(reputation_report.evidence_ids[:1], ev_map)
        id_score += 7.0
        factors.append(
            ScoreFactorDraft(
                score_name="identity_confidence",
                factor="Unverified public social profile",
                weight=0.07,
                contribution=7.0,
                reasoning="Public social profile discovered without confirmed backlink to official domain.",
                evidence_ids=s_evs,
                confidence=0.6,
            )
        )

    # --- 2. Credibility (0-100) ---
    cred_score = 20.0
    if website_report.tls_valid:
        _, tls_evs = _evidence_weight(website_report.evidence_ids[:1], ev_map)
        cred_score += 15.0
        factors.append(
            ScoreFactorDraft(
                score_name="credibility",
                factor="Valid TLS certificate (transport hygiene only)",
                weight=0.15,
                contribution=15.0,
                reasoning="HTTPS TLS certificate validated (technical transport hygiene only; does not prove business legitimacy).",
                evidence_ids=tls_evs,
                confidence=0.95,
            )
        )

    # Distinguish domain age from company incorporation age
    if website_report.domain_age_days is not None:
        _, age_evs = _evidence_weight(website_report.evidence_ids[:1], ev_map)
        if website_report.domain_age_days >= 365:
            cred_score += 20.0
            factors.append(
                ScoreFactorDraft(
                    score_name="credibility",
                    factor="Established domain age",
                    weight=0.20,
                    contribution=20.0,
                    reasoning=f"Domain age is {website_report.domain_age_days} days (>= 1 year; distinct from corporate incorporation age).",
                    evidence_ids=age_evs,
                    confidence=0.9,
                )
            )
        elif website_report.domain_age_days >= settings.domain_new_age_days:
            cred_score += 10.0
            factors.append(
                ScoreFactorDraft(
                    score_name="credibility",
                    factor="Moderate domain age",
                    weight=0.10,
                    contribution=10.0,
                    reasoning=f"Domain age is {website_report.domain_age_days} days.",
                    evidence_ids=age_evs,
                    confidence=0.85,
                )
            )
    else:
        missing_info.append("Domain registration age (RDAP) unavailable.")

    if legal_report.match_found and inc_age_days is not None and inc_age_days >= 730:
        _, inc_evs = _evidence_weight(legal_report.evidence_ids[:1], ev_map)
        cred_score += 10.0
        factors.append(
            ScoreFactorDraft(
                score_name="credibility",
                factor="Established corporate incorporation age",
                weight=0.10,
                contribution=10.0,
                reasoning=f"Corporate incorporation age is {inc_age_days} days (>= 2 years), evaluated independently of domain age.",
                evidence_ids=inc_evs,
                confidence=0.92,
            )
        )

    if len(website_report.pages_crawled) >= 2 and not website_report.is_parked and not website_report.has_placeholder_text:
        _, page_evs = _evidence_weight(website_report.evidence_ids[:2], ev_map)
        cred_score += 20.0
        factors.append(
            ScoreFactorDraft(
                score_name="credibility",
                factor="Substantive multi-page website content",
                weight=0.20,
                contribution=20.0,
                reasoning=f"Crawled {len(website_report.pages_crawled)} substantive pages without placeholder/parked signals.",
                evidence_ids=page_evs,
                confidence=0.85,
            )
        )

    if legal_report.match_found and (legal_report.legal_status or "").lower() not in ("dissolved", "liquidation", "struck off", "inactive", "revoked"):
        _, reg_evs = _evidence_weight(legal_report.evidence_ids[:2], ev_map)
        cred_score += 15.0
        factors.append(
            ScoreFactorDraft(
                score_name="credibility",
                factor="Active corporate registry standing",
                weight=0.15,
                contribution=15.0,
                reasoning=f"Registry status is '{legal_report.legal_status or 'Active'}'.",
                evidence_ids=reg_evs,
                confidence=0.9,
            )
        )

    if business_report.identifiable_clients_or_projects:
        _, cli_evs = _evidence_weight(business_report.evidence_ids[:2], ev_map)
        cred_score += 10.0
        factors.append(
            ScoreFactorDraft(
                score_name="credibility",
                factor="Publicly described clients or projects",
                weight=0.10,
                contribution=10.0,
                reasoning=f"Identified {len(business_report.identifiable_clients_or_projects)} publicly described client/project reference(s).",
                evidence_ids=cli_evs,
                confidence=0.7,
            )
        )

    # --- 3. Risk (0-100) — Independent of Opportunity; missing/unavailable data NEVER inflates risk ---
    risk_score = 0.0  # Missing information is coverage, not adverse evidence.
    if not website_report.reachable:
        is_technical_or_restricted = (
            website_report.http_status in (401, 403, 404, 429)
            or website_report.access_status in ("RESTRICTED", "BLOCKED", "RATE_LIMITED", "TIMEOUT")
            or website_report.failure_classification in ("ACCESS_RESTRICTED", "TECHNICAL_FAILURE", "TECHNICAL_ERROR", "TRANSIENT_FAILURE")
        )
        if website_report.dns_resolved is False and not is_technical_or_restricted and website_report.domain:
            risk_score += 25.0
            factors.append(
                ScoreFactorDraft(
                    score_name="risk",
                    factor="Domain failed public DNS resolution",
                    weight=0.25,
                    contribution=25.0,
                    reasoning="Target website domain did not resolve via public DNS.",
                    evidence_ids=website_report.evidence_ids[:1],
                    confidence=0.85,
                )
            )
        else:
            missing_info.append("Website availability could not be established; no adverse risk penalty.")

    if "website_identity_mismatch" in website_report.authenticity_flags:
        risk_score += 20.0
        factors.append(
            ScoreFactorDraft(
                score_name="risk",
                factor="Website identity mismatch",
                weight=0.20,
                contribution=20.0,
                reasoning="Crawled website content/domain conflicts with the stated company identity.",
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
        # Distinguish young domain on an established incorporated company vs uncorroborated new entity
        if legal_report.match_found and inc_age_days is not None and inc_age_days >= 730:
            age_risk = 10.0
            age_reason = (
                f"Domain age ({website_report.domain_age_days} days) is recent, though corporate entity was incorporated "
                f"{inc_age_days} days ago; young domain alone is not proof of misconduct."
            )
        else:
            age_risk = 30.0 if website_report.domain_age_days < 60 else 25.0
            age_reason = (
                f"Domain age ({website_report.domain_age_days} days) is below {settings.domain_new_age_days}-day threshold. "
                "Young domain age alone is not proof of fraud."
            )
        risk_score += age_risk
        factors.append(
            ScoreFactorDraft(
                score_name="risk",
                factor="Newly registered domain",
                weight=0.25,
                contribution=age_risk,
                reasoning=age_reason,
                evidence_ids=website_report.evidence_ids[:1],
                confidence=0.9,
            )
        )

    if email_check["is_free_mail"]:
        risk_score += 15.0
        factors.append(
            ScoreFactorDraft(
                score_name="risk",
                factor="Free-mail contact address",
                weight=0.15,
                contribution=15.0,
                reasoning=f"Lead uses free-mail domain '{email_check['email_domain']}'. Free-mail alone is not proof of fraud.",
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

    if "missing_public_contact_details" in website_report.authenticity_flags:
        missing_info.append("Public contact details not found on the pages examined.")

    seen_conflict_fields: set[str] = set()
    for c in conflicts:
        if c.field in seen_conflict_fields:
            continue
        seen_conflict_fields.add(c.field)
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
    elif regulatory_news_report is not None and regulatory_news_report.material_regulatory_actions:
        risk_score += 30.0
        factors.append(
            ScoreFactorDraft(
                score_name="risk",
                factor="Material regulatory action",
                weight=0.30,
                contribution=30.0,
                reasoning="; ".join(regulatory_news_report.material_regulatory_actions[:2]),
                evidence_ids=regulatory_news_report.evidence_ids[:2],
                confidence=0.9,
            )
        )

    if legal_report.match_found and (
        legal_report.company_active is False
        or any(tok in (legal_report.legal_status or "").lower() for tok in ("dissolved", "liquidation", "struck off", "inactive", "revoked"))
    ):
        risk_score += 30.0
        factors.append(
            ScoreFactorDraft(
                score_name="risk",
                factor="Inactive or dissolved registry status",
                weight=0.30,
                contribution=30.0,
                reasoning=f"Registry entity status is '{legal_report.legal_status or 'inactive'}'.",
                evidence_ids=legal_report.evidence_ids[:2],
                confidence=0.92,
            )
        )

    if "generic_template_boilerplate" in website_report.authenticity_flags or "identical_content_across_pages" in website_report.authenticity_flags:
        risk_score += 15.0
        factors.append(
            ScoreFactorDraft(
                score_name="risk",
                factor="Template or duplicated website copy",
                weight=0.15,
                contribution=15.0,
                reasoning="Website exhibits generic template boilerplate or identical copy across distinct URLs.",
                evidence_ids=website_report.evidence_ids[:1],
                confidence=0.8,
            )
        )

    adverse_risk_added = 0.0
    seen_adverse_titles: set[str] = set()
    for flag in risk_report.flags:
        if (
            flag.category != "adverse_media"
            or flag.status != "PRESENT"
            or flag.signal_type != "NEGATIVE_EVIDENCE"
            or not flag.evidence_ids
        ):
            continue
        norm_title = flag.title.strip().casefold()
        if norm_title in seen_adverse_titles or adverse_risk_added >= 30.0:
            continue
        seen_adverse_titles.add(norm_title)
        pts = 20.0 if flag.severity == "HIGH" else (12.0 if flag.severity == "MEDIUM" else 6.0)
        contrib = min(pts, 30.0 - adverse_risk_added)
        adverse_risk_added += contrib
        risk_score += contrib
        factors.append(
            ScoreFactorDraft(
                score_name="risk",
                factor=f"Adverse media finding: {flag.title[:80]}",
                weight=round(contrib / 100.0, 2),
                contribution=contrib,
                reasoning=flag.description,
                evidence_ids=flag.evidence_ids[:2],
                confidence=flag.confidence,
            )
        )

    # --- 4. Opportunity (0-100) — Deterministic & completely independent of Risk ---
    opp_score = 20.0
    high_recs = [r for r in opportunity_report.recommendations if r.suitability == "HIGH"]
    med_recs = [r for r in opportunity_report.recommendations if r.suitability == "MEDIUM"]
    opp_contrib = min(45.0, len(high_recs) * 15.0 + len(med_recs) * 8.0)
    opp_score += opp_contrib
    if opp_contrib > 0:
        _, opp_evs = _evidence_weight(opportunity_report.evidence_ids[:3], ev_map)
        factors.append(
            ScoreFactorDraft(
                score_name="opportunity",
                factor="Matched VE service & tech opportunities",
                weight=0.45,
                contribution=opp_contrib,
                reasoning=f"Identified {len(high_recs)} HIGH and {len(med_recs)} MEDIUM suitability service opportunities.",
                evidence_ids=opp_evs,
                confidence=0.75,
            )
        )
    if business_report.confirmed_hiring and business_report.hiring_evidence_ids:
        _, hire_evs = _evidence_weight(business_report.hiring_evidence_ids, ev_map)
        opp_score += 15.0
        factors.append(
            ScoreFactorDraft(
                score_name="opportunity",
                factor="Hiring & expansion signals",
                weight=0.15,
                contribution=15.0,
                reasoning=f"Observed {len(business_report.hiring_and_expansion_signals)} confirmed hiring signal(s).",
                evidence_ids=hire_evs,
                confidence=0.8,
            )
        )
    if business_report.technology_and_ops_capabilities:
        _, tech_evs = _evidence_weight(business_report.evidence_ids[:2], ev_map)
        opp_score += 10.0
        factors.append(
            ScoreFactorDraft(
                score_name="opportunity",
                factor="Technology & operations capabilities",
                weight=0.10,
                contribution=10.0,
                reasoning=f"Observed {len(business_report.technology_and_ops_capabilities)} technology/ops capability signal(s).",
                evidence_ids=tech_evs,
                confidence=0.75,
            )
        )

    # --- 5. Research Coverage (0-100) ---
    cov = 0.0
    if website_report.reachable:
        cov += 25.0
    if website_report.domain_age_days is not None:
        cov += 15.0
    if legal_report.match_found:
        cov += 25.0
    elif legal_report.coverage_status == "NOT_COVERED":
        missing_info.append("Registry coverage unavailable; no coverage credit awarded.")
    elif legal_report.lookup_outcome == "REGISTRY_UNAVAILABLE":
        missing_info.append(f"Registry provider unavailable for {legal_report.country}.")
    # The summary text is always populated, so it only counts when a search actually completed.
    if reputation_report.profiles or reputation_report.mentions or (
        reputation_report.search_available
        and not getattr(reputation_report, "search_budget_exhausted", False)
        and reputation_report.public_reviews_summary
    ):
        cov += 15.0
    elif not reputation_report.search_available:
        missing_info.append("Public reputation search unavailable.")
    elif getattr(reputation_report, "search_budget_exhausted", False):
        missing_info.append("Public reputation search skipped due to job budget.")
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
            reasoning=f"Collected {total_evidence_count} evidence record(s). Website available: {website_report.reachable}; domain age available: {website_report.domain_age_days is not None}; registry matched: {legal_report.match_found}; social profiles: {len(reputation_report.profiles)}. Unavailable registry data earns no coverage credit.",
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
        f"[rules={SCORING_RULE_VERSION}; provisional heuristic scores, not calibrated probabilities] "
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
        rule_version=SCORING_RULE_VERSION,
    )
