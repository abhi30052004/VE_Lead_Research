from __future__ import annotations

from app.schemas.research import (
    BusinessActivityReport,
    OpportunityRecommendation,
    OpportunityReport,
    ReputationReport,
    WebsiteReport,
)
from app.services.agents.base import filter_valid_evidence_ids
from app.services.llm import llm_manager

VE_SERVICE_CATALOG = [
    ("Software Development", ("software", "saas", "platform", "app", "web", "mobile", "engineering")),
    ("Dedicated Developers", ("team", "hiring", "scale", "engineering", "developer", "product")),
    ("AI/ML", ("ai", "machine learning", "nlp", "predictive", "model", "analytics")),
    ("AI Automation", ("automation", "workflow", "rpa", "bot", "ai", "efficiency")),
    ("Data Engineering", ("data", "analytics", "bi", "pipeline", "cloud", "warehouse")),
    ("QA & Testing", ("software", "platform", "release", "saas", "quality", "app")),
    ("IT Support", ("cloud", "infrastructure", "enterprise", "operations", "managed")),
    ("Customer Support", ("ecommerce", "saas", "clients", "support", "customers", "global")),
    ("Back-Office Operations", ("operations", "finance", "accounting", "admin", "logistics")),
    ("Digital Marketing", ("marketing", "seo", "growth", "ecommerce", "brand", "agency")),
]


def run_a6_opportunity_investigator(
    *,
    company_name: str,
    country: str,
    website_report: WebsiteReport,
    reputation_report: ReputationReport,
    business_report: BusinessActivityReport,
    valid_evidence_ids: set[str],
) -> tuple[OpportunityReport, str, str, int]:
    """
    A6 Opportunity Investigator:
    Consumes real structured output from A4 (BusinessActivityReport) and A3 hiring/employee signals.
    """
    assert isinstance(business_report, BusinessActivityReport)
    ev_pool = filter_valid_evidence_ids(
        list(dict.fromkeys(business_report.evidence_ids + website_report.evidence_ids[:3] + reputation_report.evidence_ids[:2])),
        valid_evidence_ids,
    )

    llm_res = llm_manager.generate_structured(
        system_prompt=(
            "You evaluate outsourcing & technology partnership opportunities for Virtual Employee across: "
            "Software Development, Dedicated Developers, AI/ML, AI Automation, Data Engineering, QA & Testing, "
            "IT Support, Customer Support, Back-Office Operations, Digital Marketing. "
            "Base every recommendation strictly on the provided BusinessActivityReport and evidence IDs."
        ),
        context_payload={
            "company_name": company_name,
            "country": country,
            "business_activity": business_report.model_dump(),
            "employee_signals": reputation_report.employee_presence_signals,
            "website_pages_count": len(website_report.pages_crawled),
            "available_evidence_ids": ev_pool,
        },
        response_model=OpportunityReport,
    )

    if llm_res.available and isinstance(llm_res.parsed, OpportunityReport) and llm_res.parsed.recommendations:
        rep = llm_res.parsed
        rep.evidence_ids = filter_valid_evidence_ids(rep.evidence_ids, valid_evidence_ids) or ev_pool
        for rec in rep.recommendations:
            rec.evidence_ids = filter_valid_evidence_ids(rec.evidence_ids, valid_evidence_ids) or ev_pool[:2]
        rep.model_used = f"{llm_res.provider}:{llm_res.model}"
        return rep, llm_res.provider, llm_res.model, llm_res.tokens_used

    # Deterministic structured evaluation from real A4 output
    activity_blob = " ".join(
        [
            business_report.industry,
            business_report.business_model,
            *business_report.services_and_products,
            *business_report.technology_and_ops_capabilities,
            *business_report.hiring_and_expansion_signals,
        ]
    ).lower()

    recs: list[OpportunityRecommendation] = []
    for service_name, kws in VE_SERVICE_CATALOG:
        hits = [k for k in kws if k in activity_blob]
        if len(hits) >= 2:
            suitability = "HIGH"
            conf = 0.78
        elif len(hits) == 1 or business_report.hiring_and_expansion_signals:
            suitability = "MEDIUM"
            conf = 0.62
        else:
            suitability = "LOW"
            conf = 0.45

        if suitability in ("HIGH", "MEDIUM"):
            recs.append(
                OpportunityRecommendation(
                    service_area=service_name,
                    suitability=suitability,  # type: ignore[arg-type]
                    reasoning=(
                        f"Aligned with A4 business activity ({business_report.industry}); matched signals: "
                        f"{', '.join(hits) if hits else 'active hiring/expansion'}."
                    ),
                    confidence=conf,
                    evidence_ids=ev_pool[:2],
                )
            )

    # Estimate size band & maturity conservatively from observed evidence
    if reputation_report.employee_presence_signals:
        size_band = f"Estimated from public signals: {reputation_report.employee_presence_signals[0]}"
        size_conf = 0.65
    elif len(website_report.pages_crawled) >= 4 and (website_report.domain_age_days or 0) >= 730:
        size_band = "11-200 employees (established web footprint)"
        size_conf = 0.5
    elif website_report.reachable:
        size_band = "1-50 employees (small/growing footprint)"
        size_conf = 0.4
    else:
        size_band = "Unknown"
        size_conf = 0.2

    maturity = (
        "Established"
        if (website_report.domain_age_days or 0) >= 1095 and len(website_report.pages_crawled) >= 3
        else ("Growth / Emerging" if website_report.reachable else "Unknown")
    )
    overall_fit = "HIGH" if any(r.suitability == "HIGH" for r in recs) else ("MEDIUM" if recs else "LOW")

    return (
        OpportunityReport(
            company_size_band=size_band,
            size_confidence=size_conf,
            business_maturity=maturity,
            operational_complexity="Moderate-High" if len(business_report.operating_regions) > 1 else "Standard",
            technology_needs=business_report.technology_and_ops_capabilities[:5],
            hiring_potential="Active" if business_report.hiring_and_expansion_signals else "Unclear / Not publicly advertised",
            outsourcing_suitability=overall_fit if website_report.reachable else "UNKNOWN",  # type: ignore[arg-type]
            recommendations=recs[:6],
            evidence_ids=ev_pool,
            model_used="deterministic:a4-derived",
        ),
        "disabled",
        "deterministic",
        0,
    )
