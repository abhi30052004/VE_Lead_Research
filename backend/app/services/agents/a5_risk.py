from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import enforce_legal_safe_language
from app.db.models import RiskFlag
from app.schemas.research import (
    BusinessActivityReport,
    LegalReport,
    ReputationReport,
    RiskFlagOut,
    RiskReport,
    WebsiteReport,
)
from app.services.agents.base import filter_valid_evidence_ids
from app.services.llm import llm_manager
from app.services.pipeline.cross_verifier import ConflictDraft
from app.services.pipeline.normalization import analyze_email_domain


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
) -> tuple[RiskReport, str, str, int]:
    """
    A5 Risk Investigator:
    Evaluates all collected evidence & cross-verification conflicts.
    Every flag cites evidence_ids; missing info is classified UNKNOWN, never negative.
    """
    settings = get_settings()
    flags: list[RiskFlagOut] = []
    unknowns: list[str] = []

    email_info = analyze_email_domain(lead_email, website_report.domain)

    # 1. Website availability & authenticity
    if not website_report.reachable:
        if website_report.http_status == 404:
            flags.append(
                RiskFlagOut(
                    category="website_authenticity",
                    severity="LOW",
                    status="UNKNOWN",
                    title="Website page returned HTTP 404",
                    description="The supplied URL returned HTTP 404 (page not found). A 404 response alone is not treated as an adverse integrity signal.",
                    evidence_ids=filter_valid_evidence_ids(website_report.evidence_ids[:2], valid_evidence_ids),
                    confidence=0.75,
                )
            )
        elif website_report.http_status in (401, 403, 429):
            flags.append(
                RiskFlagOut(
                    category="website_authenticity",
                    severity="LOW",
                    status="UNKNOWN",
                    title=f"Public website access restricted (HTTP {website_report.http_status})",
                    description="Automated crawler access was restricted by the target website; human verification is recommended.",
                    evidence_ids=filter_valid_evidence_ids(website_report.evidence_ids[:2], valid_evidence_ids),
                    confidence=0.75,
                )
            )
        else:
            flags.append(
                RiskFlagOut(
                    category="website_authenticity",
                    severity="HIGH",
                    status="PRESENT",
                    title="Website unreachable or unverified",
                    description="No reachable official website could be verified for this lead.",
                    evidence_ids=filter_valid_evidence_ids(website_report.evidence_ids[:2], valid_evidence_ids),
                    confidence=0.85,
                )
            )
    if website_report.is_parked:
        flags.append(
            RiskFlagOut(
                category="website_authenticity",
                severity="HIGH",
                status="PRESENT",
                title="Parked domain indicators",
                description="Website content matches parked-domain or domain-for-sale patterns.",
                evidence_ids=filter_valid_evidence_ids(website_report.evidence_ids[:2], valid_evidence_ids),
                confidence=0.9,
            )
        )
    if website_report.has_placeholder_text:
        flags.append(
            RiskFlagOut(
                category="website_authenticity",
                severity="MEDIUM",
                status="PRESENT",
                title="Placeholder website copy detected",
                description="Website contains placeholder or unfinished template copy.",
                evidence_ids=filter_valid_evidence_ids(website_report.evidence_ids[:2], valid_evidence_ids),
                confidence=0.85,
            )
        )
    if "missing_public_contact_details" in website_report.authenticity_flags and website_report.reachable:
        flags.append(
            RiskFlagOut(
                category="contact_transparency",
                severity="LOW",
                status="PRESENT",
                title="Missing public contact information on crawled pages",
                description="No public email address or phone number was detected on crawled pages.",
                evidence_ids=filter_valid_evidence_ids(website_report.evidence_ids[:2], valid_evidence_ids),
                confidence=0.7,
            )
        )

    # 2. Domain age
    if website_report.domain_age_days is None:
        unknowns.append("Domain registration age (RDAP unavailable)")
        flags.append(
            RiskFlagOut(
                category="domain_age",
                severity="UNKNOWN",
                status="UNKNOWN",
                title="Domain registration age unavailable",
                description="RDAP registration date could not be retrieved; classified as UNKNOWN.",
                evidence_ids=filter_valid_evidence_ids(website_report.evidence_ids[:1], valid_evidence_ids),
                confidence=0.5,
            )
        )
    elif website_report.domain_age_days < settings.domain_new_age_days:
        flags.append(
            RiskFlagOut(
                category="domain_age",
                severity="HIGH",
                status="PRESENT",
                title="Newly registered domain",
                description=f"Domain age is {website_report.domain_age_days} days (< {settings.domain_new_age_days} days).",
                evidence_ids=filter_valid_evidence_ids(website_report.evidence_ids[:2], valid_evidence_ids),
                confidence=0.9,
            )
        )

    # 3. Email-domain checks
    if email_info["is_free_mail"]:
        flags.append(
            RiskFlagOut(
                category="email_domain",
                severity="MEDIUM",
                status="PRESENT",
                title="Free-mail contact address",
                description=f"Lead contact uses public free-mail provider (@{email_info['email_domain']}).",
                evidence_ids=[],
                confidence=0.95,
            )
        )
    elif email_info["matches_website_domain"] is False:
        flags.append(
            RiskFlagOut(
                category="email_domain",
                severity="HIGH",
                status="PRESENT",
                title="Email domain mismatch",
                description=f"Lead email domain (@{email_info['email_domain']}) differs from website domain ({website_report.domain}).",
                evidence_ids=filter_valid_evidence_ids(website_report.evidence_ids[:1], valid_evidence_ids),
                confidence=0.9,
            )
        )

    # 4. Legal & registry
    if legal_report.official_warnings:
        flags.append(
            RiskFlagOut(
                category="legal_regulatory",
                severity="HIGH",
                status="PRESENT",
                title="Official registry/regulatory warning",
                description="; ".join(legal_report.official_warnings),
                evidence_ids=filter_valid_evidence_ids(legal_report.evidence_ids, valid_evidence_ids),
                confidence=0.95,
            )
        )
    elif not legal_report.match_found:
        if legal_report.coverage_status == "NOT_COVERED":
            unknowns.append(f"Corporate registry for {legal_report.country} is NOT_COVERED")
            flags.append(
                RiskFlagOut(
                    category="legal_registry",
                    severity="UNKNOWN",
                    status="UNKNOWN",
                    title=f"Registry not covered for {legal_report.country}",
                    description="National registry is outside automated free-tier coverage; missing registry match is UNKNOWN, not negative.",
                    evidence_ids=filter_valid_evidence_ids(legal_report.evidence_ids, valid_evidence_ids),
                    confidence=0.6,
                )
            )
        else:
            flags.append(
                RiskFlagOut(
                    category="legal_registry",
                    severity="LOW",
                    status="UNKNOWN",
                    title="No automated registry match found",
                    description=legal_report.match_reasoning or "Entity did not match covered public registry index.",
                    evidence_ids=filter_valid_evidence_ids(legal_report.evidence_ids, valid_evidence_ids),
                    confidence=0.6,
                )
            )

    # 5. Cross-verification conflicts
    for c in conflicts:
        flags.append(
            RiskFlagOut(
                category="identity_conflict",
                severity=c.severity if c.severity in ("LOW", "MEDIUM", "HIGH") else "MEDIUM",
                status="PRESENT",
                title=f"Cross-source conflict on {c.field}",
                description=c.description,
                evidence_ids=filter_valid_evidence_ids(c.evidence_ids, valid_evidence_ids),
                confidence=c.confidence,
            )
        )

    # 6. Reputation adverse signals
    for item in reputation_report.complaints_or_news[:2]:
        flags.append(
            RiskFlagOut(
                category="adverse_media",
                severity="MEDIUM",
                status="PRESENT",
                title="Public adverse mention or review indicator",
                description=enforce_legal_safe_language(item),
                evidence_ids=filter_valid_evidence_ids(reputation_report.evidence_ids[:2], valid_evidence_ids),
                confidence=0.65,
            )
        )

    # Optional LLM narrative synthesis (never invents flags or overrides UNKNOWN semantics)
    summary_text = (
        f"Identified {sum(1 for f in flags if f.status == 'PRESENT')} active risk indicator(s) "
        f"and {len(unknowns)} unknown/uncovered item(s)."
    )
    prov, model, tokens = "disabled", "deterministic", 0
    llm_res = llm_manager.generate_structured(
        system_prompt=(
            "You summarize verified risk indicators using legally cautious language. "
            "Never use words like fraud, scam, or illegal. Missing data is UNKNOWN."
        ),
        context_payload={
            "flags": [f.model_dump() for f in flags],
            "unknowns": unknowns,
            "business_industry": business_report.industry,
        },
        response_model=RiskReport,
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
            unknown_items=unknowns,
            summary=summary_text,
            evidence_ids=all_ev,
            model_used=f"{prov}:{model}",
        ),
        prov,
        model,
        tokens,
    )
