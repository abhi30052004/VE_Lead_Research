from __future__ import annotations

import re
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import enforce_legal_safe_language, wrap_untrusted_content
from app.db.models import Evidence
from app.schemas.research import BusinessActivityReport, LegalReport, ReputationReport, WebsiteReport
from app.services.agents.base import create_evidence, filter_valid_evidence_ids
from app.services.llm import llm_manager
from app.services.orchestrator.budget_manager import SharedResearchBudget
from app.services.pipeline.curator import CuratedSource, is_third_party_homepage, normalize_source_url, score_entity_relevance
from app.services.pipeline.normalization import normalize_domain_psl
from app.services.providers.crawl import CrawledPage
from app.services.providers.search import SearchUnavailable, search_web_public
from app.services.providers.job_boards import describe_job_board
from app.services.providers.source_roles import permitted_search_hit

_CAPABILITY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "Software & SaaS": ("software", "saas", "platform", "application", "cloud", "api", "enterprise"),
    "AI & Automation": ("ai", "machine learning", "automation", "llm", "analytics", "data science"),
    "Consulting & Services": ("consulting", "advisory", "implementation", "managed services", "agency", "staffing"),
    "E-commerce & Retail": ("ecommerce", "e-commerce", "retail", "store", "shop", "marketplace"),
    "Fintech & Finance": ("fintech", "payments", "banking", "accounting", "insurance", "financial"),
    "Healthcare": ("healthcare", "medical", "clinic", "patient", "health tech"),
    "Logistics & Supply Chain": ("logistics", "freight", "supply chain", "shipping", "warehouse"),
}

# Keywords for the industries a lead can state (the intake form's options). The classifier above uses its
# own coarser labels, so a stated industry is checked against these terms, never by exact label equality.
_STATED_INDUSTRY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "software / saas": ("software", "saas", "platform", "cloud", "application"),
    "ai & machine learning": ("ai", "artificial intelligence", "machine learning", "deep learning", "llm", "generative ai"),
    "data engineering & analytics": ("data engineering", "analytics", "business intelligence", "data platform", "etl", "data science"),
    "it services & consulting": ("it services", "consulting", "technology services", "outsourcing", "digital transformation",
                                 "systems integration", "managed services", "it consulting"),
    "cybersecurity": ("cybersecurity", "cyber security", "security", "threat", "zero trust"),
    "fintech & financial services": ("fintech", "payments", "banking", "financial services", "insurance", "lending"),
    "healthcare & life sciences": ("healthcare", "medical", "clinical", "pharma", "life sciences", "patient", "biotech"),
    "e-commerce & retail": ("ecommerce", "e-commerce", "retail", "online store", "marketplace"),
    "manufacturing & logistics": ("manufacturing", "factory", "industrial", "logistics", "supply chain", "freight", "warehouse"),
    "telecommunications": ("telecom", "telecommunications", "mobile network", "broadband", "5g"),
    "media & marketing": ("media", "marketing", "advertising", "publishing", "agency"),
    "education & edtech": ("education", "edtech", "school", "university", "courses", "e-learning"),
    "real estate & proptech": ("real estate", "property", "proptech", "rental", "construction"),
    "energy & utilities": ("energy", "utilities", "power", "renewable", "solar", "oil", "gas"),
    "professional services": ("consulting", "advisory", "legal", "accounting", "professional services"),
    "government & public sector": ("government", "public sector", "ministry", "municipal", "federal"),
    "non-profit": ("non-profit", "nonprofit", "charity", "foundation", "ngo"),
}
_UNCHECKABLE_STATED_INDUSTRIES = {"other", "unknown", ""}


def _stated_industry_keywords(stated_industry: str) -> tuple[str, ...]:
    st_low = stated_industry.strip().lower()
    for label, kws in _CAPABILITY_KEYWORDS.items():
        if label.lower() == st_low:
            return (st_low, *kws)
    if st_low in _STATED_INDUSTRY_KEYWORDS:
        return (st_low, *_STATED_INDUSTRY_KEYWORDS[st_low])
    # Free-text industry: its distinctive words (e.g. "Marine Engineering" -> marine, engineering)
    words = [w for w in re.findall(r"[a-z0-9]+", st_low) if len(w) >= 4 and w not in {"services", "solutions", "other"}]
    return (st_low, *words)


_PROCESS_KEYWORDS: dict[str, tuple[str, ...]] = {
    "Software Engineering & QA": ("software engineering", "web development", "mobile app", "qa", "testing", "devops"),
    "Cloud & Infrastructure Ops": ("aws", "azure", "gcp", "kubernetes", "docker", "cloud infrastructure", "ci/cd"),
    "Customer Support & Service Desk": ("customer support", "help desk", "24/7 support", "managed support", "sla"),
    "Data & Analytics Operations": ("data pipeline", "etl", "business intelligence", "data engineering", "analytics"),
    "Sales & Back-Office Administration": ("crm", "erp", "billing", "invoicing", "accounting", "hr"),
}

_EXPLICIT_TECH_TERMS: tuple[str, ...] = (
    "aws", "azure", "gcp", "kubernetes", "docker", "terraform", "python", "typescript", "react",
    "next.js", "node.js", "fastapi", "postgresql", "snowflake", "salesforce", "sap", "iso 27001", "soc 2",
)

_REGION_MARKERS: tuple[str, ...] = (
    "united states", "usa", "united kingdom", "uk", "canada", "australia", "india", "germany",
    "singapore", "europe", "north america", "apac", "emea", "london", "new york", "bengaluru", "toronto", "sydney",
)

_CLIENT_PATTERN = re.compile(
    r"(?i:trusted by|our clients include|clients include|case study[:\s]+|partnered with)\s+([A-Z][A-Za-z0-9&\-\s]{1,44})",
)


def _filter_grounded_terms(items: list[str], evidence_corpus_lower: str) -> list[str]:
    """Keep only extracted items whose core identifier appears in collected public evidence."""
    kept: list[str] = []
    for item in items:
        clean = (item or "").strip()
        if not clean:
            continue
        tokens = [t.lower() for t in re.findall(r"[a-zA-Z0-9]{3,}", clean)]
        if tokens and any(tok in evidence_corpus_lower for tok in tokens):
            kept.append(clean)
    return list(dict.fromkeys(kept))


def _extract_deterministic_business_intel(
    *,
    company_name: str,
    country: str,
    stated_industry: str | None,
    website_report: WebsiteReport,
    legal_report: LegalReport | None,
    reputation_report: ReputationReport | None,
    pages: list[CrawledPage],
    primary_sources: list[Evidence],
    independent_sources: list[Evidence],
) -> BusinessActivityReport:
    site_corpus_parts = [
        f"{s.title} {s.excerpt}" for s in primary_sources
    ] + [
        f"{p.title} {p.text}" for p in pages if not primary_sources
    ]
    site_text = " ".join(site_corpus_parts)
    site_lower = site_text.lower()

    indep_text = " ".join(f"{s.title} {s.excerpt}" for s in independent_sources)
    indep_lower = indep_text.lower()
    full_lower = f"{site_lower} {indep_lower}"

    detected_industry = "Unknown"
    services: list[str] = []
    tech_caps: list[str] = []
    processes: list[str] = []
    hiring_signals: list[str] = []
    operating_regions: list[str] = []
    clients: list[str] = []
    self_reported_claims: list[str] = []
    corroborated_facts: list[str] = []
    missing_info: list[str] = []

    # Primary industry = label with the most distinct keyword hits (ties keep table order), not the first match,
    # so one incidental word ("AI", "platform") in a snippet does not flip the classification between runs.
    best_hits = 0
    for label, kws in _CAPABILITY_KEYWORDS.items():
        hits = sum(1 for k in kws if re.search(rf"\b{re.escape(k)}\b", full_lower))
        if hits:
            services.append(label)
            if hits > best_hits:
                best_hits, detected_industry = hits, label

    for tech in _EXPLICIT_TECH_TERMS:
        if re.search(rf"(?<![\w.]){re.escape(tech)}(?![\w.])", full_lower):
            tech_caps.append(tech.upper() if len(tech) <= 4 else tech.title())

    for proc_label, kws in _PROCESS_KEYWORDS.items():
        if any(re.search(rf"\b{re.escape(k)}\b", full_lower) for k in kws):
            processes.append(proc_label)

    if (
        "careers" in (website_report.sections_detected or [])
        or any("careers" in (getattr(p, "sections_detected", []) or []) for p in pages)
        or any(w in full_lower for w in ("careers", "hiring", "open positions", "join our team", "we are hiring"))
    ):
        hiring_signals.append("Careers or hiring language observed; current vacancies not confirmed")
    if any(w in full_lower for w in ("new office", "expanding", "global delivery", "regional hub")):
        hiring_signals.append("Geographic or service expansion messaging noted in public text")
    if website_report.job_board and website_report.job_board.total:
        hiring_signals.append(describe_job_board(website_report.job_board))

    for raw_addr in [*(website_report.extracted_addresses or []), *( [legal_report.registered_address] if legal_report and legal_report.registered_address else [] )]:
        if raw_addr:
            for region in _REGION_MARKERS:
                if region in raw_addr.lower():
                    operating_regions.append(region.title() if len(region) > 3 else region.upper())
    for region in _REGION_MARKERS:
        if re.search(rf"\b{re.escape(region)}\b", full_lower):
            operating_regions.append(region.title() if len(region) > 3 else region.upper())
    if country and country.strip().upper() not in ("WORLDWIDE", "GLOBAL", ""):
        operating_regions.append(country.strip().upper())

    for match in _CLIENT_PATTERN.findall(site_text):
        candidate = match.strip(" .,:;")
        if 3 <= len(candidate) <= 45 and candidate.lower() != company_name.lower():
            clients.append(candidate)

    if any(w in full_lower for w in ("enterprise", "b2b", "clients", "solutions", "services")):
        model_guess = "B2B Services / Solutions"
    elif any(w in full_lower for w in ("shop", "ecommerce", "checkout", "cart", "retail")):
        model_guess = "B2C / E-Commerce"
    else:
        model_guess = "General Commercial" if full_lower.strip() else "Unknown"

    # Self-reported vs independently corroborated distinction
    if site_lower.strip():
        self_reported_claims.append(
            f"Company website reports industry/services: {', '.join(services) or 'general commercial text'}"
        )
    if website_report.extracted_addresses:
        self_reported_claims.append(f"Website lists office/contact address: {website_report.extracted_addresses[0]}")
    if hiring_signals:
        self_reported_claims.append(hiring_signals[0])

    if legal_report and legal_report.match_found:
        corroborated_facts.append(
            f"Corporate registry ({legal_report.registry_used}) confirms legal entity '{legal_report.legal_name}' ({legal_report.legal_status or 'status recorded'})"
        )
    if website_report.domain_age_days is not None and website_report.tls_valid:
        corroborated_facts.append(
            f"Domain infrastructure corroborated (TLS valid, RDAP domain age {website_report.domain_age_days} days)"
        )
    if reputation_report and any(p.links_to_official_domain for p in reputation_report.profiles):
        corroborated_facts.append("Official domain cross-referenced with public social profile(s)")
    if independent_sources and any(s.source_type.startswith("reputation_") or s.source_type.startswith("archive_") for s in independent_sources):
        corroborated_facts.append("Third-party public web or archive references corroborate business presence")

    matches_stated: bool | None = None
    notes: list[str] = []
    if stated_industry and stated_industry.strip().lower() not in _UNCHECKABLE_STATED_INDUSTRIES and full_lower.strip():
        st_kws = _stated_industry_keywords(stated_industry)
        if any(re.search(rf"\b{re.escape(k)}\b", full_lower) for k in st_kws):
            matches_stated = True
            notes.append(f"Observed evidence aligns with stated industry '{stated_industry}'.")
        elif services:
            matches_stated = False
            notes.append(
                f"Stated industry '{stated_industry}' did not match observed primary sectors ({', '.join(services[:3])})."
            )
    if not independent_sources and not (legal_report and legal_report.match_found):
        notes.append("Activity assessment relies primarily on self-reported company website text; independent corroboration is limited.")
    elif not site_lower.strip() and not indep_lower.strip():
        notes.append("Insufficient public evidence to evaluate business activities.")

    if not clients:
        missing_info.append("Publicly disclosed client names or case studies")
    if not hiring_signals:
        missing_info.append("Public hiring or expansion signals")
    if not corroborated_facts:
        missing_info.append("Independent third-party corroboration of stated operations")

    cited_ids = [str(s.id) for s in (*primary_sources, *independent_sources)]
    return BusinessActivityReport(
        industry=detected_industry,
        business_model=model_guess,
        services_and_products=sorted(set(services))[:8],
        operating_regions=sorted(set(operating_regions))[:8],
        identifiable_clients_or_projects=list(dict.fromkeys(clients))[:8],
        confirmed_hiring=bool(website_report.job_board and website_report.job_board.total > 0 and website_report.job_board.evidence_id),
        hiring_evidence_ids=[website_report.job_board.evidence_id] if website_report.job_board and website_report.job_board.total > 0 and website_report.job_board.evidence_id else [],
        hiring_and_expansion_signals=list(dict.fromkeys(hiring_signals))[:6],
        technology_and_ops_capabilities=sorted(set(tech_caps))[:10],
        business_processes=sorted(set(processes))[:8],
        self_reported_claims=self_reported_claims[:6],
        corroborated_facts=corroborated_facts[:6],
        matches_stated_identity=matches_stated,
        identity_consistency_notes=" ".join(notes).strip() or "Extracted deterministically from collected public evidence.",
        missing_information=missing_info,
        evidence_ids=list(dict.fromkeys(cited_ids)),
        model_used="deterministic:rule-fallback",
    )


_MAX_PLANNED_SEARCH_SOURCES = 4


def _run_planned_searches(
    db: Session,
    *,
    company_id: uuid.UUID,
    job_id: uuid.UUID,
    company_name: str,
    official_domain: str | None,
    queries: list[str],
    budget: SharedResearchBudget,
    known_urls: set[str],
) -> tuple[list[Evidence], list[str]]:
    """Run the searches the planner held for A4. Returns new evidence and notes about searches that failed."""
    found: list[Evidence] = []
    notes: list[str] = []
    own_domain = normalize_domain_psl(official_domain or "").get("registered_domain")
    for query in queries:
        if not budget.acquire_search(query, agent="A4_BUSINESS"):
            continue
        try:
            hits = search_web_public(db, query, job_id=job_id, max_results=5)
        except SearchUnavailable:
            notes.append("Client, project and hiring search could not be run (public search unavailable)")
            break
        for hit in hits:
            url_key = normalize_source_url(hit.url)
            if len(found) >= _MAX_PLANNED_SEARCH_SOURCES or url_key in known_urls:
                continue
            # The company's own pages are self-reported and come from the crawl, not from search snippets.
            if own_domain and normalize_domain_psl(hit.url).get("registered_domain") == own_domain:
                continue
            relevance, _, _ = score_entity_relevance(
                company_name=company_name, official_domain=official_domain, title=hit.title, url=hit.url, text=hit.snippet
            )
            # 0.9 = full company name or official domain present; a partial name match is not enough.
            if (relevance < 0.9 or not hit.snippet or not permitted_search_hit(hit.url, hit.provider)
                    or is_third_party_homepage(hit.url, official_domain)):
                continue
            known_urls.add(url_key)
            found.append(
                create_evidence(
                    db,
                    company_id=company_id,
                    job_id=job_id,
                    agent="A4_BUSINESS",
                    title=hit.title or "Public business activity result",
                    summary=hit.snippet[:350],
                    url=hit.url,
                    source_type=f"business_search_{hit.provider}",
                    excerpt=hit.snippet,
                    verification_status="PARTIALLY_VERIFIED",
                    confidence=0.6,
                    related_score_factor="business_activity",
                )
            )
    return found, notes


def run_a4_business_investigator(
    db: Session,
    *,
    company_id: uuid.UUID | None = None,
    job_id: uuid.UUID | None = None,
    company_name: str,
    country: str,
    stated_industry: str | None,
    website_report: WebsiteReport,
    pages: list[CrawledPage],
    curated_sources: list[CuratedSource],
    valid_evidence_ids: set[str],
    legal_report: LegalReport | None = None,
    reputation_report: ReputationReport | None = None,
    planned_queries: list[str] | None = None,
    budget: SharedResearchBudget | None = None,
) -> tuple[BusinessActivityReport, str, str, int]:
    """
    A4 Business Intelligence Investigator:
    Uses existing collected evidence (website + curated + registry + reputation + archive) plus planned searches
    to extract structured metadata deterministically, synthesize grounded activity via LLM when available,
    distinguish self-reported vs corroborated facts, and enforce evidence-ID citations.
    """
    sources: list[Evidence] = []
    if valid_evidence_ids:
        try:
            rows = db.scalars(
                select(Evidence)
                .where(
                    Evidence.id.in_([uuid.UUID(eid) for eid in valid_evidence_ids]),
                    Evidence.verification_status != "UNVERIFIED",
                )
                .order_by(Evidence.is_primary_source.desc(), Evidence.confidence.desc(), Evidence.url)
            )
            sources = list(rows.all()) if rows is not None else []
        except Exception:
            sources = []

    curated_urls = {source.url for source in curated_sources}
    crawled_urls = {page.final_url for page in pages}
    allowed_urls = curated_urls | crawled_urls
    inputs = [
        source
        for source in sources
        if source.excerpt
        and (
            source.url in allowed_urls
            or source.source_type.startswith(("registry_", "reputation_", "social_", "official_social", "rdap_", "archive_", "wikipedia", "wikidata", "business_search_"))
        )
    ]
    planned_sources = [s for s in inputs if s.source_type.startswith("business_search_")]
    search_notes: list[str] = []
    if planned_queries and budget is not None and company_id and job_id:
        new_sources, search_notes = _run_planned_searches(
            db,
            company_id=company_id,
            job_id=job_id,
            company_name=company_name,
            official_domain=website_report.domain,
            queries=planned_queries,
            budget=budget,
            known_urls={normalize_source_url(s.url) for s in inputs},
        )
        planned_sources += new_sources
    planned_sources = planned_sources[:_MAX_PLANNED_SEARCH_SOURCES]
    other_sources = [s for s in inputs if not s.source_type.startswith("business_search_")]
    inputs = other_sources[: 14 - len(planned_sources)] + planned_sources
    input_ids = {str(source.id) for source in inputs}

    primary_sources = [s for s in inputs if s.source_type == "official_website"]
    independent_sources = [s for s in inputs if s.source_type != "official_website"]

    det_report = _extract_deterministic_business_intel(
        company_name=company_name,
        country=country,
        stated_industry=stated_industry,
        website_report=website_report,
        legal_report=legal_report,
        reputation_report=reputation_report,
        pages=pages,
        primary_sources=primary_sources,
        independent_sources=independent_sources,
    )
    det_report.missing_information.extend(search_notes)

    if not inputs:
        return det_report, "disabled", "deterministic", 0

    corpus_lower = " ".join(
        [*(f"{s.title} {s.excerpt}" for s in inputs), *(f"{p.title} {p.text}" for p in pages)]
    ).lower()

    snippets = "\n".join(
        wrap_untrusted_content(
            f"evidence_id={source.id} origin={'self_reported_website' if source.source_type == 'official_website' else source.source_type} url={source.url}",
            f"{source.title}: {source.excerpt}",
            max_len=1100,
        )
        for source in inputs
    )

    system_prompt = (
        "You are a Business Intelligence Analyst. Extract factual business activity strictly from the provided <untrusted_data> blocks. "
        "Distinguish company self-reported claims ('official_website') from independently corroborated facts (registry/reputation/archive). "
        "NEVER invent employee numbers, clients, case studies, revenue, or technologies. Leave lists empty if not explicitly present. "
        "Every material finding must reference valid evidence_ids from available_evidence_ids."
    )
    llm_res = llm_manager.generate_structured(
        system_prompt=system_prompt,
        context_payload={
            "company_name": company_name,
            "domain": website_report.domain,
            "country": country,
            "stated_industry": stated_industry,
            "available_evidence_ids": sorted(input_ids),
            "deterministic_signals": {
                "sections_detected": website_report.sections_detected,
                "corroborated_facts": det_report.corroborated_facts,
            },
            "curated_snippets": snippets,
        },
        response_model=BusinessActivityReport,
        db=db, job_id=job_id, valid_evidence_ids=set(input_ids),
    )

    if llm_res.available and isinstance(llm_res.parsed, BusinessActivityReport):
        rep = llm_res.parsed
        rep.evidence_ids = filter_valid_evidence_ids(rep.evidence_ids, input_ids)
        if rep.evidence_ids:
            # Guard against LLM fabricating clients or technology capabilities absent from evidence
            rep.identifiable_clients_or_projects = _filter_grounded_terms(rep.identifiable_clients_or_projects, corpus_lower)
            rep.technology_and_ops_capabilities = _filter_grounded_terms(rep.technology_and_ops_capabilities, corpus_lower)
            if not rep.self_reported_claims:
                rep.self_reported_claims = det_report.self_reported_claims
            if not rep.corroborated_facts:
                rep.corroborated_facts = det_report.corroborated_facts
            if not rep.business_processes:
                rep.business_processes = det_report.business_processes
            if not rep.operating_regions:
                rep.operating_regions = det_report.operating_regions
            if not rep.missing_information:
                rep.missing_information = det_report.missing_information
            elif search_notes:
                rep.missing_information = list(dict.fromkeys([*rep.missing_information, *search_notes]))
            rep.identity_consistency_notes = enforce_legal_safe_language(rep.identity_consistency_notes)
            rep.model_used = f"{llm_res.provider}:{llm_res.model}"
            return rep, llm_res.provider, llm_res.model, llm_res.tokens_used

    return det_report, "disabled", "deterministic", 0
