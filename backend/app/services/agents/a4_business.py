from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.security import enforce_legal_safe_language, wrap_untrusted_content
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
    del db  # read-only over curated inputs
    corpus = "\n\n".join(
        wrap_untrusted_content(f"page:{p.url}", f"{p.title}\n{p.text}", max_len=2500) for p in pages[:5]
    )
    snippets = "\n".join(
        wrap_untrusted_content(f"source:{s.url}", f"{s.title}: {s.snippet}", max_len=600) for s in curated_sources[:8]
    )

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
            "available_evidence_ids": sorted(valid_evidence_ids)[:20],
            "website_content": corpus,
            "curated_snippets": snippets,
        },
        response_model=BusinessActivityReport,
    )

    if llm_res.available and isinstance(llm_res.parsed, BusinessActivityReport):
        rep = llm_res.parsed
        rep.evidence_ids = filter_valid_evidence_ids(rep.evidence_ids, valid_evidence_ids) or list(website_report.evidence_ids[:3])
        rep.identity_consistency_notes = enforce_legal_safe_language(rep.identity_consistency_notes)
        rep.model_used = f"{llm_res.provider}:{llm_res.model}"
        return rep, llm_res.provider, llm_res.model, llm_res.tokens_used

    # Deterministic fallback when LLM unavailable/disabled
    combined = " ".join([p.title + " " + p.text for p in pages] + [s.snippet for s in curated_sources]).lower()
    detected_industry = stated_industry or "Unknown"
    services: list[str] = []
    tech_caps: list[str] = []
    hiring_signals: list[str] = []
    regions: list[str] = [country] if country else []

    for label, kws in _CAPABILITY_KEYWORDS.items():
        matched = [k for k in kws if k in combined]
        if matched:
            if detected_industry == "Unknown":
                detected_industry = label
            services.append(label)
            tech_caps.extend(matched[:3])

    if any(w in combined for w in ("careers", "hiring", "open positions", "join our team", "we are hiring")):
        hiring_signals.append("Active careers/hiring section detected on public site")
    if any(w in combined for w in ("global", "worldwide", "international", "north america", "europe", "uk", "india")):
        regions.append("International / Multi-region")

    model_guess = "B2B Services / Solutions" if any(w in combined for w in ("enterprise", "b2b", "clients", "solutions", "services")) else "General Commercial"
    matches_stated = None
    if stated_industry and detected_industry != "Unknown":
        matches_stated = stated_industry.lower() in combined or detected_industry.lower() in stated_industry.lower()

    rep = BusinessActivityReport(
        industry=detected_industry,
        business_model=model_guess if pages else "Unknown",
        services_and_products=sorted(set(services))[:8],
        operating_regions=list(dict.fromkeys(regions)),
        identifiable_clients_or_projects=[],
        hiring_and_expansion_signals=hiring_signals,
        technology_and_ops_capabilities=sorted(set(tech_caps))[:8],
        matches_stated_identity=matches_stated,
        identity_consistency_notes=(
            "Extracted deterministically from public website & search content (LLM disabled/unavailable)."
            if pages
            else "Insufficient public website text to extract detailed business activities."
        ),
        evidence_ids=list(website_report.evidence_ids[:3]),
        model_used="deterministic:rule-fallback",
    )
    return rep, "disabled", "deterministic", 0
