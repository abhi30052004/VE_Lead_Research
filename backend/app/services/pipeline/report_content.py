from __future__ import annotations

import re
from urllib.parse import urlsplit

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import enforce_legal_safe_language, wrap_untrusted_content
from app.db.models import AgentRun, Claim, Company, Conflict, Evidence, Report, ResearchJob, RiskFlag, Scorecard, TriageDecision
from app.schemas.reports import (
    CompanyReport, PublicCompanySignalItem, PublicCompanySignals, ReportCompany, ReportDecision,
    ReportEditorialSelection, ReportFinding, ReportJob, ReportMetadata, ReportScores, ReportSection,
    ReportSource, SourceActivity, SourceSummary, Verification,
)
from app.schemas.research import (
    BusinessActivityReport,
    FinancialReport,
    LegalReport,
    OpportunityReport,
    RegulatoryNewsReport,
    ReputationReport,
    WebsiteReport,
    SocialCollectedItem,
)
from app.services.providers.source_roles import normalize_platform_url
from app.services.agents.a6_opportunity import VE_SERVICE_CATALOG
from app.services.llm import llm_manager
from app.services.pipeline.curator import is_third_party_homepage, normalize_source_url
from app.services.pipeline.normalization import extract_domain, normalize_company_name
from app.services.pipeline.report_sections import build_intelligence_sections
from app.services.pipeline.run_scope import current_run_cutoff
from app.services.pipeline.source_activity import collect_source_activity, link_sources


DISCLAIMER = "Public-source research for sales decisions. Confirm material gaps and conflicts before acting."

FINAL_REPORT_EDITOR_PROMPT = (
    "You are the final company intelligence report editor.\n"
    "Generate a concise, actionable and evidence-grounded report for the Virtual Employee sales team.\n"
    "Use only validated claims, approved evidence references and deterministic scorecard results.\n"
    "Include:\n"
    "- Executive summary, Company identity, Website verification, Legal information,\n"
    "- Online presence and reputation, Business activities, Financial and maturity information,\n"
    "- News and regulatory findings, Risk indicators, VE service opportunities,\n"
    "- Recommended sales approach, Missing information, Source references.\n"
    "Do not change deterministic scores or triage decisions.\n"
    "Do not introduce new factual claims.\n"
    "Do not invent references.\n"
    "Clearly label AI-generated recommendations as inferences.\n"
    "State the limitations of the investigation.\n"
    "If evidence is insufficient, explain that rather than producing a confident unsupported conclusion.\n"
    "Select and order up to three existing findings by index for the executive briefing."
)
FINALIZED = {"COMPLETED", "PARTIAL"}
CATEGORIES = (
    ("website", "Website and domain"),
    ("registry", "Company registry"),
    ("reputation", "Online presence and reputation"),
    ("business", "Business activity"),
    ("risk", "Risk indicators"),
    ("opportunity", "Business opportunities"),
)
SCORE_LABELS = {
    "risk": "Risk",
    "identity_confidence": "Identity confidence",
    "credibility": "Credibility",
    "opportunity": "Opportunity",
    "research_coverage": "Research coverage",
}


# source_type prefix -> (category, how it was collected). First match wins.
_SOURCE_KINDS = (
    ("official_website", "Website", "Page fetched directly"),
    ("website_search_", "Website", "Indexed search excerpt"),
    ("website_code", "Website", "Read from the page code"),
    ("official_social_link", "Social profile", "Link found on the company website"),
    ("social_search_", "Social profile", "Search result excerpt"),
    ("social_profile_", "Social profile", "Public page extraction"),
    ("registry_", "Company registry", "Public registry API"),
    ("rdap_dns_tls", "Domain records", "Domain, DNS and TLS lookup"),
    ("archive_", "Website history", "Public web archive lookup"),
    ("archived_homepage", "Website history", "Archived page read"),
    ("financial_search_", "Financial filings", "Search result excerpt"),
    ("financial_", "Financial filings", "Public filing API"),
    ("job_board_", "Job board", "Public job-board API"),
    ("news_gdelt", "News", "Public news index"),
    ("news_", "News", "Search result excerpt"),
    ("regulatory_official", "Regulatory notice", "Found by search on an official site"),
    ("reputation_", "Reputation", "Search result excerpt"),
    ("wiki", "Public knowledge base", "Public API"),
    ("search_", "Web search", "Search result excerpt"),
    ("business_search_", "Web search", "Search result excerpt"),
    ("github_repository", "Public technical signal", "GitHub public API"),
)


def _source_kind(source_type: str) -> tuple[str, str]:
    return next(((category, method) for prefix, category, method in _SOURCE_KINDS if source_type.startswith(prefix)),
                ("Other", "Not recorded"))


def _summarise_sources(activity: list[SourceActivity], sources: list[ReportSource]) -> SourceSummary | None:
    if not activity:
        return None
    tried = [row.status for row in activity if row.attempts]
    return SourceSummary(
        attempted=len(tried), successful=tried.count("SUCCESS"), partial=tried.count("PARTIAL"),
        restricted=tried.count("RESTRICTED"), failed=tried.count("FAILED") + tried.count("QUOTA_EXCEEDED"),
        not_found=tried.count("NOT_FOUND"), verified_evidence=sum(source.status == "VERIFIED" for source in sources),
    )


def _record_id(excerpt: str) -> str | None:
    match = re.search(r"Record ID: ([^|]+?)\s*(?:\||$)", excerpt)
    return match[1] if match and match[1] != "N/A" else None


def _update_stored_sources(report: CompanyReport) -> None:
    """Apply today's link rules to a report saved before they existed. Its findings are left as they were."""
    for source in report.sources:
        if source.direct_link and source.source_type != "official_website" and is_third_party_homepage(source.url, report.company.domain):
            source.direct_link, source.record_id = False, _record_id(source.excerpt)
    for row in report.source_activity:
        for profile in row.profiles:
            if any(item.section == "about" for item in profile.collected):
                continue
            target = normalize_platform_url(profile.url)
            for source in report.sources:
                match = normalize_platform_url(source.url)
                if (not target or not match or match.canonical_url != target.canonical_url
                    or not source.source_type.startswith("social_search_") or not source.excerpt
                    or source.status == "CONFLICTING" or source.reference not in row.references
                    or re.search(r"/(posts|status|reel)/", urlsplit(source.url).path)):
                    continue
                profile.collected.append(SocialCollectedItem(section="about", text=source.excerpt, url=source.url,
                    method="Indexed search excerpt", retrieved_at=source.retrieved_at.isoformat(), evidence_id=source.evidence_ids[0]))
                profile.about_summary = profile.about_summary or source.excerpt[:300]
                for section in profile.sections:
                    if section.section == "about":
                        section.status = "PARTIAL"
                        section.reason = "Indexed description reused from existing discovery evidence."
                row.status = "PARTIAL"
                break
        if row.references and not row.attempts and not any(profile.collected for profile in row.profiles):
            row.status = "LINK_ONLY"
    report.source_summary = _summarise_sources(report.source_activity, report.sources)


def clean(text: str) -> str:
    return enforce_legal_safe_language(" ".join(text.split()))


def _decision(triage: TriageDecision | None) -> ReportDecision | None:
    if triage is None:
        return None
    return ReportDecision(
        tier=triage.tier, action=triage.action, insufficient_data=triage.insufficient_data,
        rule_fired=triage.rule_fired, is_override=triage.is_override,
        override_reason=clean(triage.override_reason) if triage.override_reason else None,
    )


def _deduplicate(findings: list[ReportFinding]) -> list[ReportFinding]:
    unique: dict[tuple[str, str], ReportFinding] = {}
    for item in findings:
        key = (f"{item.label.casefold()}:{item.detail.casefold()}", item.status)
        if key in unique:
            existing = unique[key]
            existing.references = list(dict.fromkeys(existing.references + item.references))
        else:
            unique[key] = item
    return list(unique.values())


def _source_list(
    company: Company, evidence: list[Evidence], verified_profile_ids: set[str], registry_ids: set[str],
    github_signal_ids: set[str] | None = None,
    website_domain: str | None = None,
    website_evidence_ids: set[str] | None = None,
) -> tuple[list[ReportSource], dict[str, ReportSource], int]:
    company_name = normalize_company_name(company.name)
    domain = (company.domain or website_domain or "").removeprefix("www.").lower()
    groups: dict[str, ReportSource] = {}
    index: dict[str, ReportSource] = {}
    excluded = 0
    for item in sorted(evidence, key=lambda row: (-row.confidence, row.retrieved_at, str(row.id))):
        try:
            parsed = urlsplit(item.url)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None:
                excluded += 1
                continue
            host = extract_domain(item.url) or ""
            key = normalize_source_url(item.url) + (f"#{parsed.fragment}" if parsed.fragment else "")
            if host == "linkedin.com" or host.endswith(".linkedin.com"):
                key = f"linkedin.com{parsed.path.rstrip('/.').casefold()}"
        except ValueError:
            excluded += 1
            continue
        official_host = bool(domain and (host == domain or host.endswith(f".{domain}")))
        source_text = " ".join(re.findall(r"\w+", f"{item.title} {item.excerpt}".casefold()))
        names_company = bool(company_name and f" {company_name} " in f" {source_text} ")
        matches_domain = bool(domain and re.search(rf"(?<![\w.-]){re.escape(domain)}(?![\w.-])", item.excerpt.casefold()))
        named = names_company or matches_domain
        eid = str(item.id)
        registry_match = eid in registry_ids and item.source_type.startswith("registry_") and item.verification_status == "VERIFIED"
        github_match = eid in (github_signal_ids or set()) and item.source_type == "github_repository"
        official_link = eid in verified_profile_ids and (item.source_type == "official_social_link" or item.source_type.startswith("social_")) and item.verification_status != "CONFLICTING"
        domain_check = item.source_type == "rdap_dns_tls" and domain in (item.title.casefold() + item.url.casefold()) and bool(domain)
        archive_check = item.source_type in ("archive_wayback_commoncrawl", "archived_homepage") and bool(domain) and domain in (item.title.casefold() + item.url.casefold())
        job_board = item.source_type.startswith("job_board_") and bool(domain) and domain in item.title.casefold()
        published_page = item.source_type == "official_website" and (
            official_host or eid in (website_evidence_ids or set()) or (not domain and named)
        )
        generic = not published_page and is_third_party_homepage(item.url, domain)
        if generic and not registry_match:
            excluded += 1
            continue
        if re.search(r"\b(?:404|page not found|page unavailable|content isn'?t available|this page isn'?t available)\b", item.title.strip(), re.I) or not (
            official_host or domain_check or archive_check or job_board or official_link or registry_match or github_match or named
        ):
            excluded += 1
            continue
        primary_reg_ev = item.source_type in ("financial_sec_edgar", "financial_companies_house", "regulatory_official")
        status: Verification = "UNKNOWN"
        if item.verification_status != "UNVERIFIED":
            status = (
                "VERIFIED"
                if item.verification_status == "VERIFIED" and (published_page or domain_check or registry_match or primary_reg_ev)
                else "PARTIALLY_VERIFIED"
            )
        if key not in groups:
            category, method = _source_kind(item.source_type)
            groups[key] = ReportSource(
                reference=f"S{len(groups) + 1}", title=clean(item.title) or host, url=item.url,
                source_type=item.source_type, status=status, confidence=item.confidence,
                retrieved_at=item.retrieved_at, evidence_ids=[eid],
                excerpt=item.excerpt or "", source_role=getattr(item, "source_role", None) or "SUPPORTING_REFERENCE",
                provider=getattr(item, "provider", None) or "unknown",
                category=category, collection_method=method, published_at=item.published_at,
                direct_link=not generic, record_id=_record_id(item.excerpt or "") if generic else None,
            )
        else:
            groups[key].evidence_ids.append(eid)
        index[eid] = groups[key]
    return list(groups.values()), index, excluded


def _editorial_summary(
    candidates: list[ReportFinding],
    *,
    edit: bool,
    db: Session | None = None,
    job_id=None,
    validated_claims: list[dict[str, object]] | None = None,
    scorecard: Scorecard | None = None,
    triage: TriageDecision | None = None,
    opportunities: list[ReportFinding] | None = None,
    references: list[str] | None = None,
) -> list[ReportFinding]:
    if edit and len(candidates) > 1:
        try:
            result = llm_manager.generate_structured(
                system_prompt=FINAL_REPORT_EDITOR_PROMPT,
                context_payload={
                    "findings": [
                        {"index": idx, "status": item.status, "text": wrap_untrusted_content(item.label, item.detail, 450)}
                        for idx, item in enumerate(candidates)
                    ],
                    "validated_claims": validated_claims or [],
                    "scorecard": (
                        {
                            "identity_confidence": scorecard.identity_confidence,
                            "credibility": scorecard.credibility,
                            "risk": scorecard.risk,
                            "opportunity": scorecard.opportunity,
                            "research_coverage": scorecard.research_coverage,
                        }
                        if scorecard is not None
                        else None
                    ),
                    "triage_decision": (
                        {"tier": triage.tier, "action": triage.action, "insufficient_data": triage.insufficient_data}
                        if triage is not None
                        else None
                    ),
                    "opportunities": [o.label for o in (opportunities or [])],
                    "references": references or [],
                },
                response_model=ReportEditorialSelection,
                db=db, job_id=job_id,
            )
            if result.available and isinstance(result.parsed, ReportEditorialSelection):
                picks = result.parsed.highlights
                if len(set(picks)) == len(picks) and all(0 <= pick < len(candidates) for pick in picks):
                    return [candidates[pick] for pick in picks]
        except Exception:
            # Report finalization must survive editor or provider failures.
            pass
    return candidates[:3]


def build_company_report(
    *, company: Company, job: ResearchJob, scorecard: Scorecard | None, triage: TriageDecision | None,
    evidence_items: list[Evidence], conflicts: list[Conflict], risk_flags: list[RiskFlag], edit: bool = False,
    claims: list[Claim] | None = None, providers_used: list[str] | None = None,
    db: Session | None = None, source_activity: list[SourceActivity] | None = None,
) -> CompanyReport:
    partial = job.partial_results or {}
    website = WebsiteReport.model_validate(partial.get("a1_website") or {})
    registry = LegalReport.model_validate(partial.get("a2_legal") or {"country": company.country, "coverage_status": "NOT_COVERED"})
    reputation = ReputationReport.model_validate(partial.get("a3_reputation") or {})
    business = BusinessActivityReport.model_validate(partial.get("a4_business") or {})
    financial = FinancialReport.model_validate(partial.get("a7_financial") or {}) if "a7_financial" in partial else None
    reg_news = RegulatoryNewsReport.model_validate(partial.get("a8_regulatory") or {}) if "a8_regulatory" in partial else None
    opportunity = OpportunityReport.model_validate(partial.get("a6_opportunity") or {})
    registry_ids = set(registry.evidence_ids) if registry.match_found and (
        normalize_company_name(registry.legal_name or "") == normalize_company_name(company.name)
    ) else set()
    evidence_by_id = {str(item.id): item for item in evidence_items}
    linked_ids = {
        row.evidence_id for row in reputation.profiles
        if row.evidence_id and (
            row.links_to_official_domain
            or row.outbound_from_official_site
            or (row.evidence_id in evidence_by_id and evidence_by_id[row.evidence_id].source_type == "official_social_link")
        )
    }
    linked_ids.update(eid for profile in reputation.profiles if profile.ownership_status != "INCONSISTENT"
                      for eid in [profile.evidence_id, *(item.evidence_id for item in profile.collected)] if eid)
    github_raw = partial.get("github_signals") if isinstance(partial.get("github_signals"), dict) else None
    github_signal_ids = {
        str(eid) for eid in (github_raw.get("evidence_ids") or []) if eid
    } if github_raw else set()
    website_ev_set = {str(eid) for eid in (website.evidence_ids or []) if eid}
    sources, source_index, excluded = _source_list(
        company,
        evidence_items,
        linked_ids,
        registry_ids,
        github_signal_ids,
        website_domain=website.domain,
        website_evidence_ids=website_ev_set,
    )

    def finding(label: str, detail: str, status: Verification = "UNKNOWN", ids: list[str] | None = None,
                confidence: float | None = None, severity: str | None = None) -> ReportFinding:
        cited = [source_index[eid] for eid in ids or [] if eid in source_index]
        if status in {"VERIFIED", "PARTIALLY_VERIFIED", "INFERRED"} and not cited:
            status = "UNKNOWN"
        if status == "VERIFIED" and not any(source.status == "VERIFIED" for source in cited):
            status = "PARTIALLY_VERIFIED"
        if status == "UNKNOWN":
            confidence = None
        elif cited and confidence is None:
            confidence = min(source.confidence for source in cited)
        return ReportFinding(
            label=clean(label), detail=clean(detail), status=status, confidence=confidence, severity=severity,
            references=list(dict.fromkeys(source.reference for source in cited)),
        )

    grouped: dict[str, list[ReportFinding]] = {key: [] for key, _ in CATEGORIES}
    website_ids = [eid for eid in website.evidence_ids if eid in source_index and evidence_by_id[eid].source_type == "official_website"
                   and source_index[eid].status != "UNKNOWN"]
    domain_ids = [eid for eid in website.evidence_ids if eid in source_index and evidence_by_id[eid].source_type == "rdap_dns_tls"]
    if (website.reachable or website_ids) and website_ids:
        count = len({source_index[eid].reference for eid in website_ids})
        grouped["website"].append(finding("Public website", f"Retrieved readable public content from {count} distinct page(s).", "VERIFIED", website_ids[:3]))
    else:
        grouped["website"].append(finding("Public website", "Readable website content could not be verified."))
    if domain_ids:
        if website.rdap_created_at or website.domain_age_days is not None:
            age = f"Domain age at collection was {website.domain_age_days} days." if website.domain_age_days is not None else "Domain registration date was recorded."
            grouped["website"].append(finding("Domain registration", age, "VERIFIED", domain_ids))
        if website.dns_resolved:
            tls = " TLS certificate validation succeeded." if website.tls_valid is True else ""
            grouped["website"].append(finding("Domain connectivity", f"The domain resolved through public DNS.{tls}", "VERIFIED", domain_ids))
    registry_citations = [eid for eid in registry.evidence_ids if eid in registry_ids and eid in source_index]
    if registry_citations:
        attributes = [registry.legal_name, registry.legal_status, registry.incorporation_date]
        if registry.registration_number:
            attributes.append(f"Record {registry.registration_number}")
        grouped["registry"].append(finding("Registry match", " · ".join(value for value in attributes if value), "VERIFIED",
                                            registry_citations, registry.match_confidence))
    else:
        detail = ("No verified registry match. The local company registry is outside automated coverage."
                  if "a2_legal" in partial and registry.coverage_status == "NOT_COVERED"
                  else "No verified public registry record is available.")
        grouped["registry"].append(finding("Registration status", detail))

    profiles = [row for row in reputation.profiles if row.evidence_id in source_index]
    seen_profile_platforms = {row.platform for row in profiles}
    for row in profiles:
        is_outbound = row.outbound_from_official_site or (
            row.evidence_id in evidence_by_id and evidence_by_id[row.evidence_id].source_type == "official_social_link"
        )
        base_detail = (
            "Public profile corroborated by official domain reference."
            if row.links_to_official_domain and not is_outbound
            else "The public website links to this profile."
            if is_outbound
            else "Public search surfaced a candidate profile. Ownership remains unconfirmed."
        )
        extras = [x for x in (row.about_summary, row.follower_signal, row.employee_signal, row.latest_post) if x]
        detail = f"{base_detail} {' · '.join(extras)}" if extras else base_detail
        grouped["reputation"].append(finding(row.platform.replace("_", " ").title(), detail, "PARTIALLY_VERIFIED", [row.evidence_id]))
    _outcome_labels = {
        "FOUND": "Profile link found.",
        "NOT_FOUND": "No matching profile found.",
        "SEARCH_FAILED": "Search failed.",
        "BUDGET_SKIPPED": "Budget skipped.",
        "RESTRICTED": "Access restricted.",
    }
    for plat in ("linkedin", "facebook", "instagram", "x"):
        if plat in seen_profile_platforms:
            continue
        outcome = (reputation.platform_outcomes or {}).get(plat)
        if outcome:
            grouped["reputation"].append(finding(plat.replace("_", " ").title(), _outcome_labels.get(outcome, outcome)))
    for lead_note in getattr(reputation, "potential_leads", []) or []:
        grouped["reputation"].append(finding("Potential individual lead", lead_note))
    if not profiles and not (reputation.platform_outcomes or {}):
        grouped["reputation"].append(finding("Public profiles", "No attributable public profile was verified."))
    # Reviews and news have their own sections below.
    sectioned = {row.evidence_id for row in reputation.mentions if row.classification in ("CUSTOMER_OPINION", "NEWS_MENTION")}
    for eid in reputation.evidence_ids:
        if eid not in sectioned and eid in source_index and evidence_by_id[eid].source_type.startswith("reputation_"):
            grouped["reputation"].append(finding("Public mention", evidence_by_id[eid].title, "PARTIALLY_VERIFIED", [eid]))

    business_ids = [eid for eid in business.evidence_ids if eid in website_ids]
    texts = {eid: " ".join(re.findall(r"\w+", evidence_by_id[eid].excerpt.casefold())) for eid in website_ids}

    def supporting_pages(phrase: str) -> list[str]:
        words = " ".join(re.findall(r"\w+", phrase.casefold()))
        return [eid for eid, text in texts.items() if words and f" {words} " in f" {text} "]

    if business_ids:
        if business.industry and business.industry.lower() != "unknown":
            grouped["business"].append(finding("Industry", business.industry, "INFERRED", business_ids[:3]))
        services = {service: supporting_pages(service) for service in business.services_and_products}
        services = {service: ids for service, ids in services.items() if ids}
        if services:
            grouped["business"].append(finding("Services described by the company", ", ".join(services),
                                                "PARTIALLY_VERIFIED", [eid for ids in services.values() for eid in ids]))
        for claim in business.identifiable_clients_or_projects:
            matching = supporting_pages(claim)
            if matching:
                grouped["business"].append(finding("Publicly described project or client", claim, "PARTIALLY_VERIFIED", matching))
    if not grouped["business"]:
        grouped["business"].append(finding("Company activity", "Available evidence did not establish specific business activities."))
    if financial is not None:
        fin_ids = [eid for eid in financial.evidence_ids if eid in source_index]
        if financial.disclosure_status != "NOT_AVAILABLE" and financial.revenue_display and fin_ids:
            grouped["business"].append(
                finding(
                    "Reported financials",
                    f"{financial.revenue_display} ({financial.reporting_period or 'latest period'}); maturity: {financial.business_maturity}.",
                    "VERIFIED" if financial.verification_status == "VERIFIED" else "PARTIALLY_VERIFIED",
                    fin_ids[:3],
                )
            )
        else:
            size_note = f" {financial.estimated_company_size_range}." if financial.estimated_company_size_range else ""
            grouped["business"].append(
                finding(
                    "Financial disclosures",
                    f"Disclosure status: {financial.disclosure_status}; business maturity: {financial.business_maturity}.{size_note}",
                    "PARTIALLY_VERIFIED" if fin_ids else "UNKNOWN",
                    fin_ids[:2],
                )
            )

    if reg_news is not None:
        reg_ids = [eid for eid in reg_news.evidence_ids if eid in source_index]
        if reg_news.material_regulatory_actions:
            grouped["risk"].append(
                finding(
                    "Regulatory notices",
                    "; ".join(reg_news.material_regulatory_actions[:3]),
                    "PARTIALLY_VERIFIED" if reg_ids else "UNKNOWN",
                    reg_ids[:3],
                    severity="HIGH",
                )
            )
        elif reg_ids:
            grouped["reputation"].append(
                finding(
                    "News & regulatory screening",
                    f"Reviewed {len(reg_news.items)} public news/regulatory record(s); {reg_news.absence_caveat}",
                    "PARTIALLY_VERIFIED",
                    reg_ids[:3],
                )
            )

    checks = _deduplicate([
        finding(item.field.replace("_", " ").capitalize(), item.description, "CONFLICTING", item.evidence_ids, item.confidence, item.severity)
        for item in conflicts if item.description and not item.resolved
        and (item.field != "social_profiles" or any(
            eid in source_index and source_index[eid].status == "VERIFIED" for eid in item.evidence_ids
        ))
    ])
    if not checks:
        checks.append(finding("Cross-verification", "No unresolved conflict was recorded in the available evidence."))
    conflict_details = {item.detail.casefold() for item in checks}
    for item in risk_flags:
        if item.category in {"identity_conflict", "legal_registry"} or clean(item.description).casefold() in conflict_details or item.status == "CLEARED":
            continue
        if item.category == "email_domain" and any(check.label == "Business email" for check in checks):
            continue
        has_citation = any(eid in source_index and source_index[eid].status != "UNKNOWN" for eid in item.evidence_ids)
        if item.status == "PRESENT" and not has_citation:
            if item.category != "email_domain":
                continue
            grouped["risk"].append(finding(item.title, "Indicator recorded from the submitted contact domain.", severity=item.severity))
        else:
            status = "PARTIALLY_VERIFIED" if item.status == "PRESENT" else "UNKNOWN"
            grouped["risk"].append(finding(item.title, item.description or item.title, status, item.evidence_ids, item.confidence, item.severity))
    if not grouped["risk"]:
        grouped["risk"].append(finding("Risk signals", "No additional evidence-backed risk indicator was recorded."))

    catalogue = dict(VE_SERVICE_CATALOG)
    for item in opportunity.recommendations:
        keywords = catalogue.get(item.service_area, ())
        signals = {word: supporting_pages(word) for word in keywords if len(word) >= 4}
        signals = {word: ids for word, ids in signals.items() if ids}
        if len(signals) >= 2 or supporting_pages(item.service_area):
            basis = ", ".join(list(signals)[:3]) or item.service_area.lower()
            refs = list(dict.fromkeys(eid for ids in signals.values() for eid in ids))
            grouped["opportunity"].append(finding(
                item.service_area,
                f"{item.suitability.title()} opportunity (inferred): public website content mentions {basis}. Confirm any need for this service during discovery.",
                "INFERRED", refs or supporting_pages(item.service_area), min(item.confidence, 0.6),
            ))
    if not grouped["opportunity"]:
        grouped["opportunity"].append(finding("Potential engagement", "Available evidence does not support a specific opportunity."))

    factors = []
    for item in scorecard.factors if scorecard else []:
        attributable = [eid for eid in item.evidence_ids if eid in source_index]
        reason = item.reasoning
        if item.evidence_ids and not attributable:
            reason = "The original supporting source could not be attributed to this company."
        factors.append(finding(item.factor, f"{SCORE_LABELS.get(item.score_name, item.score_name)} "
                               f"{item.contribution:+g}. {reason}", "PARTIALLY_VERIFIED" if attributable else "UNKNOWN",
                               attributable, item.confidence))
    factors = _deduplicate(factors)
    limitations = [clean(item) for item in (scorecard.missing_information if scorecard else []) if item]
    if excluded:
        limitations.append(f"{excluded} source record(s) were unavailable, invalid, only a generic homepage, or could not be attributed to this company.")
    if not reputation.search_available:
        limitations.append("One or more public searches were unavailable.")
    if job.status == "PARTIAL":
        limitations.append("Some research stages could not be completed.")
    sections = [ReportSection(key=key, title=title, findings=_deduplicate(grouped[key])) for key, title in CATEGORIES]
    activity = link_sources(source_activity or [], sources)
    for profile in reputation.profiles:
        row = next((row for row in activity if row.key == profile.platform and row.category == "Social profile"), None)
        if row is None and profile.sections:
            row = SourceActivity(source=profile.platform.title(), category="Social profile", key=profile.platform,
                                 status="PARTIAL" if profile.collected else "LINK_ONLY", method="Public pages and indexed search")
            activity.append(row)
        if row is not None:
            row.profiles.append(profile)
            if profile.collected:
                row.method = "Public pages and indexed search"
                if any(section.status != "COLLECTED" for section in profile.sections):
                    row.status = "PARTIAL"
    discovery_reasons = {
        "NOT_FOUND": "No matching company profile found in the platform search.",
        "SEARCH_FAILED": "Platform discovery search failed. Profile availability is unknown.",
        "BUDGET_SKIPPED": "Platform discovery was skipped because the search budget was reached.",
        "FOUND": "Company profile found; see the collected evidence and access status.",
        "RESTRICTED": "The platform refused automated access to the profile page.",
    }
    discovery_status_map = {
        "NOT_FOUND": "NOT_FOUND",
        "SEARCH_FAILED": "FAILED",
        "BUDGET_SKIPPED": "DISABLED",
        "FOUND": "LINK_ONLY",
        "RESTRICTED": "RESTRICTED",
    }
    outcomes = reputation.platform_outcomes or reputation.discovery_outcomes
    for platform, outcome in outcomes.items():
        row = next((r for r in activity if r.key == platform), None)
        if row is None:
            cat = "Reputation" if platform in ("glassdoor", "trustpilot", "g2") else "Social profile"
            row = SourceActivity(source={"linkedin": "LinkedIn", "facebook": "Facebook", "instagram": "Instagram", "x": "X", "glassdoor": "Glassdoor", "trustpilot": "Trustpilot", "g2": "G2", "crunchbase": "Crunchbase"}.get(platform, platform.title()),
                key=platform, category=cat, method="Platform discovery",
                status=discovery_status_map.get(outcome, "NOT_FOUND"),
                reason=discovery_reasons.get(outcome, ""))
            activity.append(row)
        row.discovery_status = outcome
    intelligence, unavailable = build_intelligence_sections(
        company=company, website=website, registry=registry, reputation=reputation, business=business,
        financial=financial, reg_news=reg_news, finding=finding, source_index=source_index,
        evidence_by_id=evidence_by_id, website_ids=website_ids, registry_ids=registry_citations,
        supporting_pages=supporting_pages,
    )
    candidates = _deduplicate(grouped["registry"] + grouped["website"][:1] + checks[:2] + grouped["business"] + grouped["risk"])[:16]
    highlights = _editorial_summary(
        candidates,
        edit=edit,
        db=db, job_id=job.id,        validated_claims=[
            {"claim_type": c.claim_type, "claim_text": c.claim_text, "status": c.verification_status}
            for c in (claims or [])
        ],
        scorecard=scorecard,
        triage=triage,
        opportunities=grouped["opportunity"],
        references=[s.reference for s in sources],
    )
    important = list(dict.fromkeys(
        ref for item in highlights + checks + [item for section in sections for item in section.findings]
        for ref in item.references
    ))[:6]
    duration_sec: float | None = None
    if job.started_at and job.completed_at:
        duration_sec = round(max(0.0, (job.completed_at - job.started_at).total_seconds()), 2)
    validated_claims_out = [
        {
            "claim_type": c.claim_type,
            "subject": c.subject,
            "claim_text": c.claim_text,
            "normalized_value": c.normalized_value,
            "verification_status": c.verification_status,
            "confidence": c.confidence,
            "independent_source_count": c.independent_source_count,
        }
        for c in (claims or [])
    ]
    limitations.extend(website.limitations + registry.limitations + (financial.limitations if financial else []) + (reg_news.limitations if reg_news else []))
    metadata_out = ReportMetadata(
        research_date=job.completed_at or job.created_at,
        duration_seconds=duration_sec,
        completion_status=job.status,
        research_outcome="SUPPORTED" if sources and website.reachable and registry.match_found else "LIMITED",
        provider_failures=[text for text in limitations if any(word in text.lower() for word in ("unavailable", "failed", "provider failure"))],
        # Retired providers are still named on older stored runs; keep them out of regenerated reports.
        providers_used=list(dict.fromkeys(p for p in (providers_used or []) if p and p not in ("disabled", "ollama", "searxng"))),
    )
    report_scores = ReportScores.model_validate(scorecard, from_attributes=True) if scorecard else None
    if report_scores:
        if not sources or report_scores.research_coverage < 20 or (triage and triage.insufficient_data and report_scores.risk == 0):
            report_scores.risk = None
        if not opportunity.recommendations:
            report_scores.opportunity = None
    public_signals_out: PublicCompanySignals | None = None
    if github_raw is not None:
        raw_items = github_raw.get("items") or []
        valid_items: list[PublicCompanySignalItem] = []
        omitted_count = 0
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            eid = str(item.get("evidence_id") or "")
            src = source_index.get(eid)
            if src is None:
                omitted_count += 1
                continue
            valid_items.append(
                PublicCompanySignalItem(
                    source=str(item.get("source") or "github"),
                    organization=str(item.get("organization") or github_raw.get("organization") or ""),
                    repository=str(item.get("repository") or ""),
                    description=item.get("description"),
                    url=str(item.get("url") or src.url),
                    last_pushed_at=item.get("last_pushed_at"),
                    match_reason=str(item.get("match_reason") or github_raw.get("reason") or ""),
                    references=[src.reference],
                )
            )
        gh_reason = github_raw.get("reason")
        if omitted_count and not valid_items:
            gh_reason = "Collected GitHub repository evidence could not be attributed to this company."
        elif omitted_count:
            gh_reason = f"{gh_reason or ''} ({omitted_count} item(s) omitted because supporting evidence was excluded.)".strip()
        gh_status = str(github_raw.get("status") or "NOT_ATTEMPTED")
        if raw_items and not valid_items and gh_status == "COLLECTED":
            gh_status = "EMPTY"
        public_signals_out = PublicCompanySignals(
            status=gh_status,  # type: ignore[arg-type]
            organization=github_raw.get("organization"),
            organization_url=github_raw.get("organization_url"),
            reason=gh_reason,
            items=valid_items,
        )

    return CompanyReport(
        generated_at=job.completed_at or job.created_at,
        company=ReportCompany(id=str(company.id), name=company.name, domain=company.domain, country=company.country, industry=company.industry),
        job=ReportJob(id=str(job.id), status=job.status, completed_at=job.completed_at),
        executive_summary=highlights, sections=sections, verification=checks,
        scores=report_scores,
        score_factors=factors, triage=_decision(triage), important_sources=important, sources=sources,
        financial_intelligence=financial.model_dump(mode="json") if financial is not None else None,
        regulatory_news_intelligence=reg_news.model_dump(mode="json") if reg_news is not None else None,
        public_company_signals=public_signals_out,
        validated_claims=validated_claims_out,
        research_metadata=metadata_out,
        intelligence_sections=intelligence, unavailable_sections=unavailable,
        source_activity=activity, source_summary=_summarise_sources(activity, sources),
        limitations=list(dict.fromkeys(limitations)), disclaimer=DISCLAIMER,
    )


def load_company_report(db: Session, job: ResearchJob, company: Company) -> CompanyReport:
    """Render old executions from their preserved findings and serve validated snapshots for new runs."""
    finalized = job.status in FINALIZED
    decision = None
    if finalized:
        latest_report = (select(Report.id).where(Report.job_id == job.id, Report.format == "json")
                         .order_by(Report.created_at.desc()).limit(1).scalar_subquery())
        decision, snapshot = db.execute(
            select(TriageDecision, Report)
            .select_from(ResearchJob)
            .outerjoin(TriageDecision, TriageDecision.job_id == ResearchJob.id)
            .outerjoin(Report, Report.id == latest_report)
            .where(ResearchJob.id == job.id)
        ).one()
        stored = snapshot.summary_json if snapshot else {}
        if stored.get("execution_id") == job.execution_id:
            try:
                report = CompanyReport.model_validate({**stored["report"], "triage": _decision(decision)})
                if any(not row.key for row in report.source_activity):  # saved before rows carried links and methods
                    tried = collect_source_activity(
                        db, job_id=job.id, since=current_run_cutoff(job), country=company.country, include_inactive=False,
                        evidence=list(db.scalars(select(Evidence).where(Evidence.job_id == job.id))))
                    unused = [row for row in report.source_activity if not row.attempts]
                    report.source_activity = link_sources([*tried, *unused], report.sources)
                _update_stored_sources(report)
                return report
            except (KeyError, ValidationError):
                pass
    cutoff = current_run_cutoff(job)
    current = job.status not in {"QUEUED", "DISPATCHED"} or job.started_at is not None
    scorecard = db.scalar(select(Scorecard).where(Scorecard.job_id == job.id)) if finalized else None
    claims = list(db.scalars(select(Claim).where(Claim.job_id == job.id, Claim.created_at >= cutoff))) if current else []
    provs = list(db.scalars(select(AgentRun.provider).where(AgentRun.job_id == job.id, AgentRun.provider.is_not(None), AgentRun.created_at >= cutoff))) if current else []
    evidence = list(db.scalars(select(Evidence).where(Evidence.job_id == job.id, Evidence.retrieved_at >= cutoff))) if current else []
    return build_company_report(
        company=company, job=job, scorecard=scorecard, triage=decision,
        evidence_items=evidence,
        conflicts=list(db.scalars(select(Conflict).where(Conflict.job_id == job.id, Conflict.created_at >= cutoff))) if current else [],
        risk_flags=list(db.scalars(select(RiskFlag).where(RiskFlag.job_id == job.id, RiskFlag.created_at >= cutoff))) if current else [],
        claims=claims,
        providers_used=provs,
        source_activity=collect_source_activity(
            db, job_id=job.id, since=cutoff, evidence=evidence, country=company.country, include_inactive=False,
        ) if current else [],
    )
