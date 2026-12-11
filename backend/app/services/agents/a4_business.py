from __future__ import annotations

import re
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import enforce_legal_safe_language, wrap_untrusted_content
from app.db.models import Evidence
from app.schemas.research import BusinessActivityReport, WebsiteReport
from app.services.agents.base import filter_valid_evidence_ids
from app.services.llm import llm_manager
from app.services.pipeline.curator import CuratedSource
from app.services.providers.crawl import CrawledPage

_CAPABILITY_KEYWORDS = {
    "Software & SaaS": ("software", "saas", "platform", "application", "cloud", "api", "enterprise"),
    "AI & Automation": ("ai", "machine learning", "automation", "llm", "analytics", "data science"),
    "Consulting & Services": ("consulting", "advisory", "implementation", "managed services", "agency"),
    "E-commerce & Retail": ("ecommerce", "e-commerce", "retail", "store", "shop", "marketplace"),
    "Fintech & Finance": ("fintech", "payments", "banking", "accounting", "insurance", "financial"),
    "Healthcare": ("healthcare", "medical", "clinic", "patient", "health tech"),
}


def run_a4_business_investigator(
    db: Session,
    *,
    company_name: str,
    country: str,
    stated_industry: str | None,
    website_report: WebsiteReport,
    pages: list[CrawledPage],
    curated_sources: list[CuratedSource],
    valid_evidence_ids: set[str],
) -> tuple[BusinessActivityReport, str, str, int]:
    """
    A4 Business Activity Investigator:
    Extracts structured BusinessActivityReport from sanitized website & curated sources.
    Falls back deterministically if all LLM providers are disabled/unavailable.
    """
    sources = db.scalars(select(Evidence).where(
        Evidence.id.in_([uuid.UUID(eid) for eid in valid_evidence_ids]),
        Evidence.verification_status != "UNVERIFIED",
    ).order_by(Evidence.is_primary_source.desc(), Evidence.confidence.desc(), Evidence.url)).all()
    curated_urls = {source.url for source in curated_sources}
    crawled_urls = {page.final_url for page in pages}
    inputs = [source for source in sources if source.excerpt and source.url in curated_urls | crawled_urls][:12]
    input_ids = {str(source.id) for source in inputs}
    snippets = "\n".join(wrap_untrusted_content(
        f"{source.id} {source.url}", f"{source.title}: {source.excerpt}", max_len=1100
    ) for source in inputs)

    system_prompt = (
        "You are a Business Activity Analyst. Extract factual business activity from the provided public evidence. "
        "Do NOT invent clients, projects, or metrics. Use ONLY facts present in the untrusted_data blocks. "
        "Cite valid evidence_ids from the provided list."
    )
    llm_res = llm_manager.generate_structured(
        system_prompt=system_prompt,
        context_payload={
            "company_name": company_name,
            "domain": website_report.domain,
            "country": country,
            "stated_industry": stated_industry,
            "available_evidence_ids": sorted(input_ids),
            "curated_snippets": snippets,
        },
        response_model=BusinessActivityReport,
    )

    if llm_res.available and isinstance(llm_res.parsed, BusinessActivityReport):
        rep = llm_res.parsed
        rep.evidence_ids = filter_valid_evidence_ids(rep.evidence_ids, input_ids)
        if rep.evidence_ids:
            rep.identity_consistency_notes = enforce_legal_safe_language(rep.identity_consistency_notes)
            rep.model_used = f"{llm_res.provider}:{llm_res.model}"
            return rep, llm_res.provider, llm_res.model, llm_res.tokens_used

    # Deterministic fallback when LLM unavailable/disabled
    primary_sources = [source for source in inputs if source.source_type == "official_website"]
    combined = " ".join(f"{source.title} {source.excerpt}" for source in primary_sources).lower()
    detected_industry = "Unknown"
    services: list[str] = []
    tech_caps: list[str] = []
    hiring_signals: list[str] = []

    for label, kws in _CAPABILITY_KEYWORDS.items():
        matched = [k for k in kws if re.search(rf"\b{re.escape(k)}\b", combined)]
        if matched:
            if detected_industry == "Unknown":
                detected_industry = label
            services.append(label)
            tech_caps.extend(matched[:3])

    if any(w in combined for w in ("careers", "hiring", "open positions", "join our team", "we are hiring")):
        hiring_signals.append("Active careers/hiring section detected on public site")
    model_guess = "B2B Services / Solutions" if any(w in combined for w in ("enterprise", "b2b", "clients", "solutions", "services")) else "General Commercial"
    matches_stated = None
    if stated_industry and re.search(rf"\b{re.escape(stated_industry.lower())}\b", combined):
        matches_stated = True

    rep = BusinessActivityReport(
        industry=detected_industry,
        business_model=model_guess if combined else "Unknown",
        services_and_products=sorted(set(services))[:8],
        identifiable_clients_or_projects=[],
        hiring_and_expansion_signals=hiring_signals,
        technology_and_ops_capabilities=sorted(set(tech_caps))[:8],
        matches_stated_identity=matches_stated,
        identity_consistency_notes=(
            "Inferred from public website excerpts using keyword matching."
            if combined
            else "Insufficient public website text to extract detailed business activities."
        ),
        evidence_ids=[str(source.id) for source in primary_sources],
        model_used="deterministic:rule-fallback",
    )
    return rep, "disabled", "deterministic", 0
