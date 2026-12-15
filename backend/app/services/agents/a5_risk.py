from __future__ import annotations

import re
import uuid

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import enforce_legal_safe_language
from app.db.models import RiskFlag
from app.schemas.research import (
    BusinessActivityReport,
    EntityResolutionResult,
    FinancialReport,
    LegalReport,
    RegulatoryNewsReport,
    ReputationReport,
    RiskFlagOut,
    RiskReport,
    WebsiteReport,
)
from app.services.agents.base import filter_valid_evidence_ids
from app.services.llm import llm_manager
from app.services.pipeline.cross_verifier import ConflictDraft
from app.services.pipeline.normalization import analyze_email_domain

_INACTIVE_STATUSES = ("dissolved", "liquidation", "struck off", "inactive", "revoked", "cancelled")
_BENIGN_ONLY_CATEGORIES = {"email_domain", "domain_age", "contact_transparency"}


def _norm_key(text: str) -> str:
    return re.sub(r"\W+", " ", (text or "").casefold()).strip()[:80]


def run_a5_risk_investigator(
    db: Session,
    *,
    company_id: uuid.UUID,
    job_id: uuid.UUID,
    lead_email: str,
    website_report: WebsiteReport,
    legal_report: LegalReport,
    reputation_report: ReputationReport,
    business_report: BusinessActivityReport,
    conflicts: list[ConflictDraft],
    valid_evidence_ids: set[str],
    financial_report: FinancialReport | None = None,
    regulatory_news_report: RegulatoryNewsReport | None = None,
    entity_resolution: EntityResolutionResult | None = None,
) -> tuple[RiskReport, str, str, int]:
    """
    A5 Risk Investigator:
    Consumes validated pipeline findings without repeating general research.
    Separates technical uncertainty from negative evidence, prevents duplicate
    penalties for the same underlying finding, categorizes by severity and
    evidence strength, and escalates serious evidence-backed findings.
    """
    settings = get_settings()
    flags: list[RiskFlagOut] = []
    seen_keys: set[str] = set()
    unknowns: list[str] = []
    technical_uncertainties: list[str] = []
    unsupported_claims: list[str] = []

    def add_flag(key: str, flag: RiskFlagOut) -> None:
        if key in seen_keys:
            return
        seen_keys.add(key)
        flags.append(flag)

    def valid_evs(ids: list[str]) -> list[str]:
        return filter_valid_evidence_ids(ids, valid_evidence_ids)

    email_info = analyze_email_domain(lead_email, website_report.domain)

    # 1. Website & Domain findings (separating technical uncertainty from negative evidence)
    if not website_report.reachable:
        web_evs = valid_evs(website_report.evidence_ids[:2])
        if website_report.http_status == 404:
            msg = "Supplied URL returned HTTP 404; treated as technical uncertainty rather than adverse integrity evidence."
            technical_uncertainties.append(msg)
            add_flag(
                "website:unreachable",
                RiskFlagOut(
                    category="website_authenticity",
                    severity="LOW",
                    status="UNKNOWN",
                    title="Website page returned HTTP 404",
                    description=msg,
                    evidence_ids=web_evs,
                    confidence=0.75,
                    signal_type="TECHNICAL_UNCERTAINTY",
                    evidence_strength="WEAK" if web_evs else "NONE",
                ),
            )
        elif (
            website_report.http_status in (401, 403, 429)
            or website_report.access_status in ("RESTRICTED", "BLOCKED", "RATE_LIMITED", "TIMEOUT")
            or website_report.failure_classification in ("ACCESS_RESTRICTED", "TECHNICAL_FAILURE", "TECHNICAL_ERROR", "TRANSIENT_FAILURE")
        ):
            status_note = f"HTTP {website_report.http_status}" if website_report.http_status else website_report.access_status
            if website_report.failure_classification == "TECHNICAL_FAILURE":
                flag_title = f"Public website could not be read ({status_note})"
                msg = f"Automated website access failed for technical reasons ({status_note}); this is technical uncertainty, not negative evidence."
            else:
                flag_title = f"Public website access restricted ({status_note})"
                msg = f"Automated website access was restricted ({status_note}); provider/access block is technical uncertainty, not negative evidence."
            technical_uncertainties.append(msg)
            add_flag(
                "website:unreachable",
                RiskFlagOut(
                    category="website_authenticity",
                    severity="LOW",
                    status="UNKNOWN",
                    title=flag_title,
                    description=msg,
                    evidence_ids=web_evs,
                    confidence=0.75,
                    signal_type="TECHNICAL_UNCERTAINTY",
                    evidence_strength="WEAK" if web_evs else "NONE",
                ),
            )
        else:
            add_flag(
                "website:unreachable",
                RiskFlagOut(
                    category="website_authenticity",
                    severity="HIGH" if website_report.dns_resolved is False else "MEDIUM",
                    status="PRESENT",
                    title="Website unreachable or unverified",
                    description="No reachable official website could be verified for this lead.",
                    evidence_ids=web_evs,
                    confidence=0.85,
                    signal_type="NEGATIVE_EVIDENCE",
                    evidence_strength="MODERATE" if web_evs else "WEAK",
                ),
            )

    if website_report.is_parked:
        web_evs = valid_evs(website_report.evidence_ids[:2])
        add_flag(
            "website:parked",
            RiskFlagOut(
                category="website_authenticity",
                severity="HIGH",
                status="PRESENT",
                title="Parked domain indicators",
                description="Website content matches parked-domain or domain-for-sale patterns.",
                evidence_ids=web_evs,
                confidence=0.9,
                signal_type="NEGATIVE_EVIDENCE",
                evidence_strength="STRONG" if web_evs else "MODERATE",
                escalate_for_review=bool(web_evs),
            ),
        )

    if website_report.has_placeholder_text:
        web_evs = valid_evs(website_report.evidence_ids[:2])
        add_flag(
            "website:placeholder",
            RiskFlagOut(
                category="website_authenticity",
                severity="MEDIUM",
                status="PRESENT",
                title="Placeholder website copy detected",
                description="Website contains placeholder or unfinished template copy.",
                evidence_ids=web_evs,
                confidence=0.85,
                signal_type="NEGATIVE_EVIDENCE",
                evidence_strength="MODERATE" if web_evs else "WEAK",
            ),
        )

    if (
        website_report.duplicate_template_signals
        or "generic_template_boilerplate" in website_report.authenticity_flags
        or "identical_content_across_pages" in website_report.authenticity_flags
    ):
        web_evs = valid_evs(website_report.evidence_ids[:2])
        add_flag(
            "website:template_duplication",
            RiskFlagOut(
                category="website_authenticity",
                severity="MEDIUM",
                status="PRESENT",
                title="Template or duplicated website copy detected",
                description="Crawled pages show generic template boilerplate or identical copy across distinct URLs.",
                evidence_ids=web_evs,
                confidence=0.8,
                signal_type="NEGATIVE_EVIDENCE",
                evidence_strength="MODERATE" if web_evs else "WEAK",
            ),
        )

    if website_report.reachable and website_report.tls_valid is False:
        web_evs = valid_evs(website_report.evidence_ids[:2])
        add_flag(
            "website:tls_invalid",
            RiskFlagOut(
                category="website_authenticity",
                severity="MEDIUM",
                status="PRESENT",
                title="TLS certificate validation failed",
                description="Official website TLS certificate could not be validated.",
                evidence_ids=web_evs,
                confidence=0.85,
                signal_type="NEGATIVE_EVIDENCE",
                evidence_strength="STRONG" if web_evs else "MODERATE",
            ),
        )

    if "missing_public_contact_details" in website_report.authenticity_flags and website_report.reachable:
        web_evs = valid_evs(website_report.evidence_ids[:2])
        add_flag(
            "website:missing_contact",
            RiskFlagOut(
                category="contact_transparency",
                severity="LOW",
                status="PRESENT",
                title="Missing public contact information on crawled pages",
                description="No public email address or phone number was detected on crawled pages.",
                evidence_ids=web_evs,
                confidence=0.7,
                signal_type="NEGATIVE_EVIDENCE",
                evidence_strength="MODERATE" if web_evs else "WEAK",
            ),
        )

    # 2. Domain age (never treat missing RDAP or young domain alone as fraud)
    if website_report.domain_age_days is None:
        msg = "Domain registration age (RDAP unavailable)"
        unknowns.append(msg)
        technical_uncertainties.append(msg)
        add_flag(
            "domain:age_unknown",
            RiskFlagOut(
                category="domain_age",
                severity="UNKNOWN",
                status="UNKNOWN",
                title="Domain registration age unavailable",
                description="RDAP registration date could not be retrieved; classified as technical uncertainty (UNKNOWN).",
                evidence_ids=valid_evs(website_report.evidence_ids[:1]),
                confidence=0.5,
                signal_type="TECHNICAL_UNCERTAINTY",
                evidence_strength="NONE",
            ),
        )
    elif website_report.domain_age_days < settings.domain_new_age_days:
        web_evs = valid_evs(website_report.evidence_ids[:2])
        add_flag(
            "domain:newly_registered",
            RiskFlagOut(
                category="domain_age",
                severity="HIGH",
                status="PRESENT",
                title="Newly registered domain",
                description=(
                    f"Domain age is {website_report.domain_age_days} days (< {settings.domain_new_age_days} days). "
                    "Young domain age alone does not establish misconduct."
                ),
                evidence_ids=web_evs,
                confidence=0.9,
                signal_type="NEGATIVE_EVIDENCE",
                evidence_strength="STRONG" if web_evs else "MODERATE",
            ),
        )

    # 3. Identity & Email-domain checks (deduplicated against CrossVerifier email conflicts)
    if entity_resolution is not None and entity_resolution.status in ("AMBIGUOUS", "UNRESOLVED"):
        msg = f"Entity resolution status is {entity_resolution.status}: {entity_resolution.reasoning or 'human confirmation required.'}"
        unknowns.append(msg)
        technical_uncertainties.append(msg)
        er_evs = valid_evs(entity_resolution.evidence_ids[:2])
        add_flag(
            "identity:entity_resolution",
            RiskFlagOut(
                category="identity_uncertainty",
                severity="LOW",
                status="UNKNOWN",
                title=f"Company identity {entity_resolution.status.lower()}",
                description=msg,
                evidence_ids=er_evs,
                confidence=max(0.4, entity_resolution.confidence),
                signal_type="TECHNICAL_UNCERTAINTY",
                evidence_strength="WEAK" if er_evs else "NONE",
            ),
        )

    if website_report.identity_alignment == "MISMATCH":
        web_evs = valid_evs(website_report.evidence_ids[:2])
        has_supplied_or_resolved = bool(website_report.supplied_url) or (
            entity_resolution is not None and entity_resolution.status == "RESOLVED"
        )
        add_flag(
            "identity:website_alignment_mismatch",
            RiskFlagOut(
                category="identity_conflict",
                severity="HIGH" if has_supplied_or_resolved else "MEDIUM",
                status="PRESENT",
                title="Website identity mismatch",
                description=website_report.identity_comparison_notes or "Crawled website identity does not align with submitted company details.",
                evidence_ids=web_evs,
                confidence=0.85 if has_supplied_or_resolved else 0.65,
                signal_type="CONFLICT",
                evidence_strength="MODERATE" if web_evs else "WEAK",
                escalate_for_review=bool(web_evs and has_supplied_or_resolved),
            ),
        )

    if email_info["is_free_mail"]:
        add_flag(
            "email:free_mail",
            RiskFlagOut(
                category="email_domain",
                severity="MEDIUM",
                status="PRESENT",
                title="Free-mail contact address",
                description=(
                    f"Lead contact uses public free-mail provider (@{email_info['email_domain']}). "
                    "Free-mail usage alone does not indicate adverse intent."
                ),
                evidence_ids=[],
                confidence=0.95,
                signal_type="NEGATIVE_EVIDENCE",
                evidence_strength="MODERATE",
            ),
        )
    elif email_info["matches_website_domain"] is False:
        web_evs = valid_evs(website_report.evidence_ids[:1])
        add_flag(
            "email:domain_mismatch",
            RiskFlagOut(
                category="email_domain",
                severity="HIGH",
                status="PRESENT",
                title="Email domain mismatch",
                description=f"Lead email domain (@{email_info['email_domain']}) differs from website domain ({website_report.domain}).",
                evidence_ids=web_evs,
                confidence=0.9,
                signal_type="CONFLICT",
                evidence_strength="STRONG" if web_evs else "MODERATE",
                escalate_for_review=bool(web_evs),
            ),
        )

    # 4. Legal & Registry findings
    leg_evs = valid_evs(legal_report.evidence_ids)
    if legal_report.official_warnings:
        warn_text = "; ".join(legal_report.official_warnings)
        add_flag(
            f"warning:{_norm_key(warn_text)}",
            RiskFlagOut(
                category="legal_regulatory",
                severity="HIGH",
                status="PRESENT",
                title="Official registry/regulatory warning",
                description=warn_text,
                evidence_ids=leg_evs,
                confidence=0.95,
                signal_type="NEGATIVE_EVIDENCE",
                evidence_strength="STRONG" if leg_evs else "MODERATE",
                escalate_for_review=bool(leg_evs),
            ),
        )
    elif legal_report.match_found and (
        legal_report.company_active is False
        or any(tok in (legal_report.legal_status or "").lower() for tok in _INACTIVE_STATUSES)
    ):
        add_flag(
            "legal:inactive_entity",
            RiskFlagOut(
                category="legal_regulatory",
                severity="HIGH",
                status="PRESENT",
                title="Registry record indicates inactive or dissolved status",
                description=f"Matched registry entity '{legal_report.legal_name or 'record'}' has status '{legal_report.legal_status or 'inactive'}'.",
                evidence_ids=leg_evs,
                confidence=0.92,
                signal_type="NEGATIVE_EVIDENCE",
                evidence_strength="STRONG" if leg_evs else "MODERATE",
                escalate_for_review=bool(leg_evs),
            ),
        )
    elif not legal_report.match_found:
        if legal_report.lookup_outcome == "REGISTRY_UNAVAILABLE":
            msg = f"Corporate registry provider unavailable for {legal_report.country}"
            unknowns.append(msg)
            technical_uncertainties.append(msg)
            add_flag(
                "legal:unavailable_or_uncovered",
                RiskFlagOut(
                    category="legal_registry",
                    severity="UNKNOWN",
                    status="UNKNOWN",
                    title=f"Registry provider unavailable for {legal_report.country}",
                    description="Automated registry lookup failed due to provider unavailability; classified as technical uncertainty without risk penalty.",
                    evidence_ids=leg_evs,
                    confidence=0.5,
                    signal_type="TECHNICAL_UNCERTAINTY",
                    evidence_strength="NONE",
                ),
            )
        elif legal_report.coverage_status == "NOT_COVERED" or legal_report.lookup_outcome == "JURISDICTION_NOT_COVERED":
            msg = f"Corporate registry for {legal_report.country} is NOT_COVERED"
            unknowns.append(msg)
            technical_uncertainties.append(msg)
            add_flag(
                "legal:unavailable_or_uncovered",
                RiskFlagOut(
                    category="legal_registry",
                    severity="UNKNOWN",
                    status="UNKNOWN",
                    title=f"Registry not covered for {legal_report.country}",
                    description="National registry is outside automated free-tier coverage; missing registry match is UNKNOWN, not negative.",
                    evidence_ids=leg_evs,
                    confidence=0.6,
                    signal_type="TECHNICAL_UNCERTAINTY",
                    evidence_strength="NONE",
                ),
            )
        elif legal_report.lookup_outcome == "AMBIGUOUS_MATCH":
            msg = legal_report.match_reasoning or "Multiple registry candidates matched; exact entity unconfirmed."
            unknowns.append(msg)
            technical_uncertainties.append(msg)
            add_flag(
                "legal:ambiguous_match",
                RiskFlagOut(
                    category="legal_registry",
                    severity="LOW",
                    status="UNKNOWN",
                    title="Ambiguous public registry match",
                    description=msg,
                    evidence_ids=leg_evs,
                    confidence=0.6,
                    signal_type="TECHNICAL_UNCERTAINTY",
                    evidence_strength="WEAK" if leg_evs else "NONE",
                ),
            )
        else:
            add_flag(
                "legal:not_found",
                RiskFlagOut(
                    category="legal_registry",
                    severity="LOW",
                    status="UNKNOWN",
                    title="No automated registry match found",
                    description=legal_report.match_reasoning or "Entity did not match covered public registry index.",
                    evidence_ids=leg_evs,
                    confidence=0.6,
                    signal_type="TECHNICAL_UNCERTAINTY",
                    evidence_strength="WEAK" if leg_evs else "NONE",
                ),
            )

    # 5. Cross-verification conflicts (deduplicated against email & alignment checks)
    for c in conflicts:
        if c.field == "business_email":
            key = "email:free_mail"
        elif c.field == "email_vs_website_domain":
            key = "email:domain_mismatch"
        else:
            key = f"conflict:{c.field}"
        c_evs = valid_evs(c.evidence_ids)
        sev = c.severity if c.severity in ("LOW", "MEDIUM", "HIGH") else "MEDIUM"
        add_flag(
            key,
            RiskFlagOut(
                category="identity_conflict",
                severity=sev,  # type: ignore[arg-type]
                status="PRESENT",
                title=f"Cross-source conflict on {c.field}",
                description=c.description,
                evidence_ids=c_evs,
                confidence=c.confidence,
                signal_type="CONFLICT",
                evidence_strength="STRONG" if (sev == "HIGH" and c_evs) else ("MODERATE" if c_evs else "WEAK"),
                escalate_for_review=(sev == "HIGH" and bool(c_evs)),
            ),
        )

    # 6. Regulatory & News findings (A8) — provider unavailability never increases risk
    if regulatory_news_report is not None:
        if not regulatory_news_report.news_available or not regulatory_news_report.gdelt_available:
            msg = "Public news/GDELT screening partially unavailable; absence of records is not treated as an adverse signal."
            unknowns.append(msg)
            technical_uncertainties.append(msg)

        reg_evs = valid_evs(regulatory_news_report.evidence_ids)
        for action in regulatory_news_report.material_regulatory_actions[:3]:
            add_flag(
                f"warning:{_norm_key(action)}",
                RiskFlagOut(
                    category="legal_regulatory",
                    severity="HIGH",
                    status="PRESENT",
                    title="Confirmed regulatory action or official notice",
                    description=enforce_legal_safe_language(action),
                    evidence_ids=reg_evs[:3],
                    confidence=0.92,
                    signal_type="NEGATIVE_EVIDENCE",
                    evidence_strength="STRONG" if reg_evs else "MODERATE",
                    escalate_for_review=bool(reg_evs),
                ),
            )

        for allegation in regulatory_news_report.unresolved_allegations[:2]:
            add_flag(
                f"adverse:{_norm_key(allegation)}",
                RiskFlagOut(
                    category="adverse_media",
                    severity="MEDIUM",
                    status="PRESENT",
                    title="Unverified public allegation or investigation mention",
                    description=enforce_legal_safe_language(
                        f"Public report (not a final regulatory determination): {allegation}"
                    ),
                    evidence_ids=reg_evs[:2],
                    confidence=0.65,
                    signal_type="NEGATIVE_EVIDENCE",
                    evidence_strength="WEAK",
                ),
            )

    # 7. Reputation findings (A3) — provider unavailability never increases risk
    if not reputation_report.search_available:
        msg = "Public reputation search unavailable; missing social or review coverage is UNKNOWN."
        unknowns.append(msg)
        technical_uncertainties.append(msg)

    if reputation_report.inconsistent_profiles:
        rep_evs = valid_evs(reputation_report.evidence_ids[:2])
        add_flag(
            "conflict:social_profiles",
            RiskFlagOut(
                category="identity_conflict",
                severity="MEDIUM",
                status="PRESENT",
                title="Inconsistent public social profile detected",
                description="; ".join(reputation_report.inconsistent_profiles[:2]),
                evidence_ids=rep_evs,
                confidence=0.72,
                signal_type="CONFLICT",
                evidence_strength="MODERATE" if rep_evs else "WEAK",
            ),
        )

    for item in reputation_report.complaints_or_news[:2]:
        rep_evs = valid_evs(reputation_report.evidence_ids[:2])
        add_flag(
            f"adverse:{_norm_key(item)}",
            RiskFlagOut(
                category="adverse_media",
                severity="MEDIUM",
                status="PRESENT",
                title="Public adverse mention or review indicator",
                description=enforce_legal_safe_language(item),
                evidence_ids=rep_evs,
                confidence=0.65,
                signal_type="NEGATIVE_EVIDENCE",
                evidence_strength="WEAK" if not rep_evs else "MODERATE",
            ),
        )

    # 8. Unsupported business claims (A4 & A7)
    if business_report.matches_stated_identity is False:
        b_evs = valid_evs(business_report.evidence_ids[:2])
        msg = business_report.identity_consistency_notes or "Observed business activity does not match stated lead identity."
        unsupported_claims.append(msg)
        add_flag(
            "conflict:business_activity",
            RiskFlagOut(
                category="unsupported_claim",
                severity="MEDIUM",
                status="PRESENT",
                title="Business activity diverges from stated profile",
                description=msg,
                evidence_ids=b_evs,
                confidence=0.75,
                signal_type="UNSUPPORTED_CLAIM",
                evidence_strength="MODERATE" if b_evs else "WEAK",
            ),
        )

    if business_report.self_reported_claims and not business_report.corroborated_facts:
        b_evs = valid_evs(business_report.evidence_ids[:2])
        msg = "Business claims are self-reported on the company website and lack independent third-party corroboration."
        unsupported_claims.append(msg)
        add_flag(
            "claims:uncorroborated_self_reported",
            RiskFlagOut(
                category="unsupported_claim",
                severity="LOW",
                status="UNKNOWN",
                title="Uncorroborated self-reported business claims",
                description=msg,
                evidence_ids=b_evs,
                confidence=0.6,
                signal_type="UNSUPPORTED_CLAIM",
                evidence_strength="WEAK",
            ),
        )

    if financial_report is not None and financial_report.disclosure_status == "NOT_AVAILABLE":
        unknowns.append("Public financial disclosures are not available.")

    # Escalation & safe-language guardrails
    escalation_reasons = [
        f.title for f in flags if f.escalate_for_review and f.status == "PRESENT"
    ]
    escalation_recommended = bool(escalation_reasons)

    present_flags = [f for f in flags if f.status == "PRESENT"]
    only_benign_indicators = bool(present_flags) and all(f.category in _BENIGN_ONLY_CATEGORIES for f in present_flags)

    if only_benign_indicators:
        summary_text = (
            f"Recorded {len(present_flags)} preliminary indicator(s) (e.g., domain age, free-mail, or contact details) "
            f"and {len(technical_uncertainties)} technical/coverage uncertainty item(s). "
            "These signals alone do not indicate misconduct or adverse intent."
        )
    else:
        summary_text = (
            f"Identified {len(present_flags)} active risk indicator(s) "
            f"and {len(unknowns)} unknown/uncovered item(s)."
        )

    prov, model, tokens = "disabled", "deterministic", 0
    llm_res = llm_manager.generate_structured(
        system_prompt=(
            "You summarize verified risk indicators using legally cautious language. "
            "Never use words like fraud, scam, or illegal. Missing or unavailable provider data is UNKNOWN, never negative."
        ),
        context_payload={
            "flags": [f.model_dump() for f in flags],
            "unknowns": unknowns,
            "technical_uncertainties": technical_uncertainties,
            "unsupported_claims": unsupported_claims,
            "business_industry": business_report.industry,
        },
        response_model=RiskReport,
        db=db, job_id=job_id, valid_evidence_ids=set(valid_evidence_ids),
    )
    if llm_res.available and isinstance(llm_res.parsed, RiskReport) and llm_res.parsed.summary:
        summary_text = enforce_legal_safe_language(llm_res.parsed.summary)
        prov, model, tokens = llm_res.provider, llm_res.model, llm_res.tokens_used

    for f in flags:
        db.add(
            RiskFlag(
                company_id=company_id,
                job_id=job_id,
                category=f.category,
                severity=f.severity,
                status=f.status,
                title=enforce_legal_safe_language(f.title),
                description=enforce_legal_safe_language(f.description),
                evidence_ids=f.evidence_ids,
                confidence=f.confidence,
            )
        )
    db.flush()

    all_ev = sorted({eid for f in flags for eid in f.evidence_ids})
    return (
        RiskReport(
            flags=flags,
            unknown_items=list(dict.fromkeys(unknowns)),
            technical_uncertainties=list(dict.fromkeys(technical_uncertainties)),
            unsupported_claims=list(dict.fromkeys(unsupported_claims)),
            escalation_recommended=escalation_recommended,
            escalation_reasons=list(dict.fromkeys(escalation_reasons)),
            summary=enforce_legal_safe_language(summary_text),
            evidence_ids=all_ev,
            model_used=f"{prov}:{model}",
        ),
        prov,
        model,
        tokens,
    )
