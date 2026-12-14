from __future__ import annotations

import re
import uuid
from sqlalchemy.orm import Session

from app.schemas.research import (
    BusinessActivityReport,
    FinancialReport,
    OpportunityRecommendation,
    OpportunityReport,
    ReputationReport,
    WebsiteReport,
)
from app.services.agents.base import filter_valid_evidence_ids
from app.services.llm import llm_manager

VE_OPPORTUNITY_ANALYST_PROMPT = (
    "You are a B2B sales intelligence analyst for Virtual Employee.\n"
    "Analyze the validated company research findings and identify potential outsourcing or technology service opportunities.\n"
    "Available VE services:\n"
    "Dedicated Developers, Software Development, AI/ML, AI Automation, Data Engineering, QA & Testing, "
    "IT Support, Customer Support, Back-Office Operations, and Digital Marketing.\n"
    "For each recommendation provide:\n"
    "- Recommended service (service_area).\n"
    "- Observed business signal (observed_signal).\n"
    "- Evidence IDs (evidence_ids).\n"
    "- Potential business need (potential_requirement).\n"
    "- Suggested discovery question (suggested_discovery_question).\n"
    "- Recommended sales approach (suggested_sales_approach).\n"
    "- Confidence level (confidence_level and confidence).\n"
    "- Limitations (assumptions_and_limitations).\n"
    "Only recommend services that have a reasonable connection to observed evidence.\n"
    "Never invent budgets, buying intentions, hiring plans or project requirements.\n"
    "Do not use opportunity analysis to reduce company risk."
)

VE_SERVICE_CATALOG: list[tuple[str, tuple[str, ...]]] = [
    ("Dedicated Developers", ("team", "hiring", "scale", "engineering", "developer", "product", "careers", "software")),
    ("Software Development", ("software", "saas", "platform", "app", "web", "mobile", "engineering", "api")),
    ("AI/ML", ("ai", "machine learning", "nlp", "predictive", "model", "llm", "analytics")),
    ("AI Automation", ("automation", "workflow", "rpa", "bot", "ai", "efficiency", "agent")),
    ("Data Engineering", ("data", "analytics", "bi", "pipeline", "cloud", "warehouse", "etl")),
    ("QA & Testing", ("software", "platform", "release", "saas", "quality", "app", "testing", "qa")),
    ("IT Support", ("cloud", "infrastructure", "enterprise", "operations", "managed", "it", "devops", "security")),
    ("Customer Support", ("ecommerce", "saas", "clients", "support", "customers", "global", "service", "helpdesk")),
    ("Back-Office Operations", ("operations", "finance", "accounting", "admin", "logistics", "back-office", "procurement")),
    ("Digital Marketing", ("marketing", "seo", "growth", "ecommerce", "brand", "agency", "content", "campaigns")),
]

_SERVICE_TEMPLATES: dict[str, tuple[str, str]] = {
    "Dedicated Developers": (
        "Potential need to augment software engineering capacity for ongoing product delivery (inferred, not a confirmed hiring mandate).",
        "Lead with a consultative discovery call exploring engineering roadmap bottlenecks and flexible dedicated-developer models.",
    ),
    "Software Development": (
        "Potential need for custom web, mobile, or platform application development support (inferred from stated product/service offerings).",
        "Share relevant software delivery case studies and ask about upcoming feature or modernization priorities.",
    ),
    "AI/ML": (
        "Potential interest in applied AI/ML modeling or intelligent product features (inferred from stated technology focus).",
        "Discuss practical AI/ML pilot scoping without assuming an active procurement budget.",
    ),
    "AI Automation": (
        "Potential opportunity to automate repetitive operational or customer workflows (inferred from workflow/automation signals).",
        "Offer an exploratory workflow-automation assessment to identify candidate processes during discovery.",
    ),
    "Data Engineering": (
        "Potential need for data pipeline, analytics, or cloud warehouse engineering support (inferred from data/analytics signals).",
        "Explore current data infrastructure challenges and reporting needs in an initial technical discovery conversation.",
    ),
    "QA & Testing": (
        "Potential need for dedicated QA automation or release-testing coverage (inferred from active software/platform delivery).",
        "Position QA & testing capacity as a low-friction way to accelerate release cycles once delivery cadence is confirmed.",
    ),
    "IT Support": (
        "Potential need for managed IT, cloud operations, or infrastructure support (inferred from enterprise/cloud signals).",
        "Ask about internal IT coverage hours and support tiers before proposing any staffing model.",
    ),
    "Customer Support": (
        "Potential need for multi-channel or extended-hours customer support coverage (inferred from customer-facing/SaaS/ecommerce footprint).",
        "Explore current support volume and time-zone coverage gaps without assuming outsourcing intent.",
    ),
    "Back-Office Operations": (
        "Potential need for back-office, finance/admin, or operational coordination support (inferred from operations/logistics signals).",
        "Discuss operational scalability and administrative workload pain points during discovery.",
    ),
    "Digital Marketing": (
        "Potential need for SEO, content, or performance marketing execution (inferred from growth/ecommerce/agency signals).",
        "Review public digital presence and ask about customer-acquisition priorities before proposing campaign scope.",
    ),
}

_FORBIDDEN_INTENT_PATTERNS = (
    (re.compile(r"\bconfirmed\s+(purchasing|buying|outsourcing|hiring)\s+intent(ion)?\b", re.I), "unconfirmed potential fit"),
    (re.compile(r"\bready\s+to\s+(buy|purchase|sign|outsource)\b", re.I), "potentially open to exploratory discussion"),
    (re.compile(r"\bguaranteed\s+(deal|requirement|budget)\b", re.I), "inferred potential requirement"),
    (re.compile(r"\$\s?\d[\d,]*(?:\.\d+)?\s*(?:k|m|b|million|thousand)?\s*(?:budget|deal|contract)\b", re.I), "undisclosed budget"),
)

_DEFAULT_ASSUMPTIONS = [
    "Inferred from public website and business-activity signals; does not represent a confirmed purchasing intention.",
    "No outsourcing budget, project size, headcount requirement, or decision-maker was confirmed from public data.",
]


def _sanitize_opportunity_text(text: str, fallback: str) -> str:
    cleaned = (text or "").strip()
    if not cleaned:
        return fallback
    for pattern, replacement in _FORBIDDEN_INTENT_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


def _confidence_level(score: float) -> str:
    if score >= 0.75:
        return "HIGH"
    if score >= 0.55:
        return "MEDIUM"
    return "LOW"


def _build_deterministic_recommendations(
    *,
    website_report: WebsiteReport,
    reputation_report: ReputationReport,
    business_report: BusinessActivityReport,
    financial_report: FinancialReport | None,
    ev_pool: list[str],
) -> list[OpportunityRecommendation]:
    signal_parts = [
        business_report.industry,
        business_report.business_model,
        *business_report.services_and_products,
        *business_report.technology_and_ops_capabilities,
        *business_report.hiring_and_expansion_signals,
        *business_report.business_processes,
        *reputation_report.employee_presence_signals,
        *website_report.sections_detected,
    ]
    if financial_report is not None:
        signal_parts.extend(financial_report.expansion_and_hiring_signals)
    activity_blob = " ".join(p for p in signal_parts if p).lower()

    recs: list[OpportunityRecommendation] = []
    for service_name, kws in VE_SERVICE_CATALOG:
        hits = [k for k in kws if re.search(rf"\b{re.escape(k)}\b", activity_blob)]
        if not hits:
            continue
        if len(hits) >= 2:
            suitability = "HIGH"
            conf = 0.78
        else:
            suitability = "MEDIUM"
            conf = 0.62

        potential_req, sales_approach = _SERVICE_TEMPLATES[service_name]
        observed = (
            f"Observed public signals in {business_report.industry or 'company'} profile: "
            f"{', '.join(hits[:5])}."
        )
        recs.append(
            OpportunityRecommendation(
                service_area=service_name,
                suitability=suitability,  # type: ignore[arg-type]
                observed_signal=observed,
                potential_requirement=potential_req,
                suggested_discovery_question=f"How do you currently support {', '.join(hits[:2])}, and are there capacity gaps worth exploring?",
                procurement_barriers=["Supplier onboarding, security requirements, budget and procurement ownership are unverified."],
                suggested_sales_approach=sales_approach,
                reasoning=f"{observed} {potential_req}",
                confidence=conf,
                confidence_level=_confidence_level(conf),  # type: ignore[arg-type]
                evidence_ids=ev_pool[:2],
                assumptions_and_limitations=list(_DEFAULT_ASSUMPTIONS),
            )
        )
    return recs


def run_a6_opportunity_investigator(
    *,
    db: Session | None = None,
    job_id: uuid.UUID | None = None,
    company_name: str,
    country: str,
    website_report: WebsiteReport,
    reputation_report: ReputationReport,
    business_report: BusinessActivityReport,
    valid_evidence_ids: set[str],
    financial_report: FinancialReport | None = None,
) -> tuple[OpportunityReport, str, str, int]:
    """
    A6 VE Opportunity Investigator:
    Consumes validated pipeline findings (A1, A3, A4, A7) independently of risk/conflicts.
    Maps observed signals to Virtual Employee's 10-service catalog without inventing
    budgets, project sizes, hiring mandates, or decision-makers.
    """
    assert isinstance(business_report, BusinessActivityReport)
    fin_evs = financial_report.evidence_ids[:2] if financial_report is not None else []
    ev_pool = filter_valid_evidence_ids(
        list(
            dict.fromkeys(
                business_report.evidence_ids
                + website_report.evidence_ids[:3]
                + reputation_report.evidence_ids[:2]
                + fin_evs
            )
        ),
        valid_evidence_ids,
    )
    if not ev_pool:
        return (
            OpportunityReport(
                assumptions_and_limitations=[
                    "Insufficient verified public evidence to map Virtual Employee services.",
                    *_DEFAULT_ASSUMPTIONS,
                ],
                model_used="deterministic:insufficient-evidence",
            ),
            "disabled",
            "deterministic",
            0,
        )

    llm_res = llm_manager.generate_structured(
        system_prompt=VE_OPPORTUNITY_ANALYST_PROMPT,
        context_payload={
            "company_name": company_name,
            "country": country,
            "company_profile": {
                "company_name": company_name,
                "country": country,
                "website_pages_count": len(website_report.pages_crawled),
                "employee_signals": reputation_report.employee_presence_signals,
                "financial_signals": {
                    "business_maturity": financial_report.business_maturity if financial_report else "Unknown",
                    "estimated_company_size_range": financial_report.estimated_company_size_range if financial_report else None,
                    "expansion_and_hiring_signals": financial_report.expansion_and_hiring_signals if financial_report else [],
                },
            },
            "validated_claims": business_report.model_dump(),
            "risk_assessment": "Evaluated independently; opportunity analysis must never reduce company risk.",
            "available_evidence_ids": ev_pool,
        },
        response_model=OpportunityReport,
        db=db, job_id=job_id, valid_evidence_ids=set(ev_pool),
    )

    if llm_res.available and isinstance(llm_res.parsed, OpportunityReport) and llm_res.parsed.recommendations:
        rep = llm_res.parsed
        allowed_ids = set(ev_pool)
        catalog_names = {name for name, _ in VE_SERVICE_CATALOG}
        rep.evidence_ids = filter_valid_evidence_ids(rep.evidence_ids, allowed_ids)
        cleaned_recs: list[OpportunityRecommendation] = []
        for rec in rep.recommendations:
            rec.evidence_ids = filter_valid_evidence_ids(rec.evidence_ids, allowed_ids)
            if not rec.evidence_ids or rec.service_area not in catalog_names:
                continue
            default_req, default_approach = _SERVICE_TEMPLATES[rec.service_area]
            rec.observed_signal = _sanitize_opportunity_text(rec.observed_signal, rec.reasoning or "Observed public company signal.")
            rec.potential_requirement = _sanitize_opportunity_text(rec.potential_requirement, default_req)
            rec.suggested_sales_approach = _sanitize_opportunity_text(rec.suggested_sales_approach, default_approach)
            rec.reasoning = _sanitize_opportunity_text(rec.reasoning, f"{rec.observed_signal} {rec.potential_requirement}")
            rec.confidence = round(max(0.0, min(1.0, rec.confidence)), 2)
            rec.confidence_level = _confidence_level(rec.confidence)  # type: ignore[arg-type]
            if not rec.suggested_discovery_question:
                rec.suggested_discovery_question = "How is this activity currently supported, and where would additional capacity help?"
            if not rec.procurement_barriers:
                rec.procurement_barriers = ["Procurement process and supplier eligibility have not been verified."]
            if not rec.assumptions_and_limitations:
                rec.assumptions_and_limitations = list(_DEFAULT_ASSUMPTIONS)
            cleaned_recs.append(rec)
        rep.recommendations = cleaned_recs
        if not rep.assumptions_and_limitations:
            rep.assumptions_and_limitations = list(_DEFAULT_ASSUMPTIONS)
        if rep.evidence_ids and rep.recommendations:
            rep.model_used = f"{llm_res.provider}:{llm_res.model}"
            return rep, llm_res.provider, llm_res.model, llm_res.tokens_used

    # Deterministic structured mapping when AI inference is unavailable
    recs = _build_deterministic_recommendations(
        website_report=website_report,
        reputation_report=reputation_report,
        business_report=business_report,
        financial_report=financial_report,
        ev_pool=ev_pool,
    )

    if reputation_report.employee_presence_signals:
        size_band = f"Estimated from public signals: {reputation_report.employee_presence_signals[0]}"
        size_conf = 0.65
    elif financial_report is not None and financial_report.estimated_company_size_range:
        size_band = financial_report.estimated_company_size_range
        size_conf = 0.55
    else:
        size_band = "Unknown"
        size_conf = 0.0

    maturity = (
        "Established web presence (inference from domain age and crawl coverage)"
        if (website_report.domain_age_days or 0) >= 1095 and len(website_report.pages_crawled) >= 3
        else (financial_report.business_maturity if financial_report is not None else "Unknown")
    )
    overall_fit = "HIGH" if any(r.suitability == "HIGH" for r in recs) else ("MEDIUM" if recs else "LOW")

    hiring_signals = list(business_report.hiring_and_expansion_signals)
    if financial_report is not None:
        hiring_signals.extend(financial_report.expansion_and_hiring_signals)

    return (
        OpportunityReport(
            company_size_band=size_band,
            size_confidence=size_conf,
            business_maturity=maturity,
            operational_complexity="Moderate-High" if len(business_report.operating_regions) > 1 else "Standard",
            technology_needs=business_report.technology_and_ops_capabilities[:5],
            hiring_potential="Public growth signals observed (unconfirmed hiring need)" if hiring_signals else "Unclear / Not publicly advertised",
            outsourcing_suitability=overall_fit if website_report.reachable else "UNKNOWN",  # type: ignore[arg-type]
            recommendations=recs[:6],
            assumptions_and_limitations=list(_DEFAULT_ASSUMPTIONS),
            evidence_ids=ev_pool,
            model_used="deterministic:a4-derived",
        ),
        "disabled",
        "deterministic",
        0,
    )


def run_a6_with_session(*, job_id, **kwargs):
    """Worker thread owns its SQLAlchemy session; never share the A5 session."""
    from app.db.session import SessionLocal
    with SessionLocal() as db:
        result = run_a6_opportunity_investigator(db=db, job_id=job_id, **kwargs)
        db.commit()
        return result
