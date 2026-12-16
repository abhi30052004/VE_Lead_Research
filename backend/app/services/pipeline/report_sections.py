"""Intelligence sections shown next to the six core report categories. Every finding cites collected evidence."""
from __future__ import annotations

from collections.abc import Callable
from urllib.parse import urlsplit

from app.db.models import Company, Evidence
from app.schemas.reports import IntelligenceSection, ReportFinding, ReportSource, UnavailableSection
from app.schemas.research import (
    BusinessActivityReport, FinancialReport, LegalReport, RegulatoryNewsReport, ReputationReport, WebsiteReport,
)
from app.services.providers.job_boards import describe_job_board, format_counts
from app.services.providers.page_technology import group_technologies

TITLES = {
    "overview": "Company overview",
    "business_model": "Business model and markets",
    "leadership": "Leadership",
    "contacts": "Official business contacts",
    "hiring": "Hiring intelligence",
    "technology": "Technology intelligence",
    "news": "News and business updates",
    "customer_reputation": "Customer reputation",
    "employee_reputation": "Employee reputation",
    "history": "Website history",
    "growth": "Growth signals",
}
_WEBSITE_SECTIONS = {"overview", "business_model", "contacts", "hiring", "technology"}
_SEARCH_SECTIONS = {"news", "customer_reputation", "employee_reputation", "growth"}
_EMPLOYER_HOSTS = ("glassdoor.com", "glassdoor.co.in", "glassdoor.co.uk", "ambitionbox.com", "indeed.com", "comparably.com")
# Shared mailboxes only: a named person's address is personal data even when it is published.
_SHARED_MAILBOXES = {
    "info", "contact", "contactus", "hello", "sales", "support", "enquiries", "enquiry", "inquiries", "office", "admin",
    "help", "business", "partnerships", "press", "media", "careers", "jobs", "hr", "marketing",
}
_VACANCY_PHRASES = ("we are hiring", "open positions", "current openings", "join our team", "job openings", "vacancies", "careers")
_GROWTH_PHRASES = ("new office", "expanding", "global delivery", "regional hub")


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").lower().removeprefix("www.")


def _is_employer_site(url: str) -> bool:
    return any(_host(url) == h or _host(url).endswith(f".{h}") for h in _EMPLOYER_HOSTS)


def build_intelligence_sections(
    *, company: Company, website: WebsiteReport, registry: LegalReport, reputation: ReputationReport,
    business: BusinessActivityReport, financial: FinancialReport | None, reg_news: RegulatoryNewsReport | None,
    finding: Callable[..., ReportFinding], source_index: dict[str, ReportSource], evidence_by_id: dict[str, Evidence],
    website_ids: list[str], registry_ids: list[str], supporting_pages: Callable[[str], list[str]],
) -> tuple[list[IntelligenceSection], list[UnavailableSection]]:
    grouped: dict[str, list[ReportFinding]] = {key: [] for key in TITLES}

    def add(key: str, label: str, detail: str | None, status: str, ids: list[str]) -> None:
        cited = [eid for eid in dict.fromkeys(ids) if eid in source_index]
        if detail and cited:
            grouped[key].append(finding(label, str(detail), status, cited[:3]))

    def page_ids(url: str | None) -> list[str]:
        return [eid for eid in website_ids if url and evidence_by_id[eid].url.rstrip("/") == url.rstrip("/")]

    def dated(eid: str) -> str:
        item = evidence_by_id[eid]
        when = f", {item.published_at.date().isoformat()}" if item.published_at else ""
        return f"{item.title} ({_host(item.url)}{when})"

    for detail in website.collected_details:
        if detail.section in grouped:
            add(detail.section, detail.label, f"{detail.text} ({detail.method})", "PARTIALLY_VERIFIED", [detail.evidence_id])

    # Structured data the company publishes about itself
    org = website.json_ld_org or {}
    org_ids = page_ids(org.get("source_url"))
    if registry_ids:
        add("overview", "Registered name", registry.legal_name, "VERIFIED", registry_ids)
        add("overview", "Registered address", registry.registered_address, "VERIFIED", registry_ids)
        add("overview", "Incorporated", registry.incorporation_date, "VERIFIED", registry_ids)
        for officer in registry.officers:
            if not officer.resigned_on:
                role = (officer.role or "officer").replace("-", " ").replace("_", " ")
                add("leadership", officer.name, f"{role.capitalize()}, as listed in the company registry.", "VERIFIED", registry_ids)
    add("overview", "How the company describes itself", org.get("description"), "PARTIALLY_VERIFIED", org_ids)
    add("overview", "Founded (company statement)", org.get("foundingDate"), "PARTIALLY_VERIFIED", org_ids)
    add("overview", "Employees (company statement)", org.get("numberOfEmployees"), "PARTIALLY_VERIFIED", org_ids)
    for name in org.get("founders") or []:
        add("leadership", name, "Named as a founder in the company website's own data.", "PARTIALLY_VERIFIED", org_ids)
    if financial and financial.reported_employee_count:
        filing_ids = [
            eid for eid in financial.evidence_ids
            if eid in evidence_by_id and evidence_by_id[eid].source_type.startswith("financial_sec")
        ]
        add("overview", "Employees (filed)", f"{financial.reported_employee_count:,}", "VERIFIED", filing_ids)

    business_ids = [eid for eid in business.evidence_ids if eid in website_ids]
    if business.business_model not in ("Unknown", "General Commercial", ""):
        add("business_model", "Likely business model", business.business_model, "INFERRED", business_ids)
    # Two-letter names such as "IN" match ordinary words, so they prove nothing.
    regions = {name: supporting_pages(name) for name in business.operating_regions if len(name) > 2}
    regions = {name: ids for name, ids in regions.items() if ids}
    add("business_model", "Regions named on the website", ", ".join(regions), "PARTIALLY_VERIFIED",
        [eid for ids in regions.values() for eid in ids])

    domain = (company.domain or website.domain or "").removeprefix("www.").lower()
    contact_pages = website.contact_sources
    for email in website.extracted_emails:
        mailbox, _, host = email.lower().partition("@")
        if domain and (host == domain or host.endswith(f".{domain}")) and mailbox in _SHARED_MAILBOXES:
            add("contacts", "Email", email.lower(), "PARTIALLY_VERIFIED", page_ids(contact_pages.get(email)))
    for phone in website.extracted_phones:
        if phone.strip().startswith("+") or phone == org.get("telephone"):
            add("contacts", "Phone", phone, "PARTIALLY_VERIFIED", page_ids(contact_pages.get(phone)))
    for address in website.extracted_addresses[:3]:
        add("contacts", "Address", address, "PARTIALLY_VERIFIED", page_ids(contact_pages.get(address)))

    career_pages = [
        eid for eid in website_ids
        if any(word in urlsplit(evidence_by_id[eid].url).path.lower() for word in ("career", "/jobs", "vacanc"))
    ]
    board = website.job_board
    board_ids = [board.evidence_id] if board and board.evidence_id in source_index else []
    if board and board_ids:
        add("hiring", "Open vacancies", describe_job_board(board), "PARTIALLY_VERIFIED", board_ids)
        add("hiring", "Departments hiring", format_counts(board.departments), "PARTIALLY_VERIFIED", board_ids)
        add("hiring", "Hiring locations", format_counts(board.locations), "PARTIALLY_VERIFIED", board_ids)
        add("hiring", "Skills named in open vacancies", format_counts(board.skills), "PARTIALLY_VERIFIED", board_ids)
        dated_to = f" (newest posted {board.newest_date})" if board.newest_date else ""
        add("hiring", "Most recent vacancies", board.newest_titles and "; ".join(board.newest_titles) + dated_to, "PARTIALLY_VERIFIED", board_ids)
    elif career_pages:
        add("hiring", "Careers page", "The company publishes a careers page. Individual vacancies were not counted.",
            "PARTIALLY_VERIFIED", career_pages)
    else:
        mentions = {phrase: supporting_pages(phrase) for phrase in _VACANCY_PHRASES}
        phrase = next((name for name, ids in mentions.items() if ids), None)
        if phrase:
            add("hiring", "Hiring language", f"The website uses the phrase \"{phrase}\". Open vacancies were not confirmed.",
                "PARTIALLY_VERIFIED", mentions[phrase])

    tech = {name: supporting_pages(name) for name in business.technology_and_ops_capabilities}
    tech = {name: ids for name, ids in tech.items() if ids}
    add("technology", "Technologies named on the website", ", ".join(tech), "PARTIALLY_VERIFIED",
        [eid for ids in tech.values() for eid in ids])
    if website.page_technology_evidence_id:
        for group, names in group_technologies(website.page_technologies).items():
            add("technology", f"{group} (from page code)", ", ".join(names), "PARTIALLY_VERIFIED", [website.page_technology_evidence_id])

    for mention in reputation.mentions:
        if mention.evidence_id not in source_index:
            continue
        if mention.classification == "CUSTOMER_OPINION":
            key = "employee_reputation" if _is_employer_site(mention.source_url) else "customer_reputation"
            add(key, "Public review page", dated(mention.evidence_id), "PARTIALLY_VERIFIED", [mention.evidence_id])
        elif mention.classification == "NEWS_MENTION":
            add("news", "Public mention", dated(mention.evidence_id), "PARTIALLY_VERIFIED", [mention.evidence_id])
    for item in reg_news.items if reg_news else []:
        if item.evidence_id in source_index and item.category in ("NEWS", "ACQUISITION", "EXPANSION"):
            key = "news" if item.category == "NEWS" else "growth"
            add(key, item.category.capitalize(), dated(item.evidence_id), "PARTIALLY_VERIFIED", [item.evidence_id])
    for eid in financial.evidence_ids if financial else []:
        if eid in source_index and evidence_by_id[eid].source_type.startswith("financial_search_"):
            add("growth", "Funding or acquisition coverage", dated(eid), "PARTIALLY_VERIFIED", [eid])
    for phrase in _GROWTH_PHRASES:
        add("growth", "Expansion language", f"The website uses the phrase \"{phrase}\".", "PARTIALLY_VERIFIED", supporting_pages(phrase))

    for label, text, source_type in (
        ("Archived copies", website.historical_summary, "archive_wayback_commoncrawl"),
        ("Earlier homepage", website.earlier_homepage, "archived_homepage"),
    ):
        archive_ids = [
            eid for eid in website.evidence_ids if eid in evidence_by_id and evidence_by_id[eid].source_type == source_type
        ]
        add("history", label, text, "PARTIALLY_VERIFIED", archive_ids)

    def reason(key: str) -> str:
        if key in _WEBSITE_SECTIONS and not website_ids:
            return "The company website could not be read."
        if key in _SEARCH_SECTIONS and not reputation.search_available:
            return "Public search was unavailable for this run."
        if key == "leadership" and not registry_ids:
            return "Leadership was not established from the pages and registry records collected."
        if key == "history":
            return "No archived copy was found, or the archive check was off or unavailable."
        return "Nothing attributable to this company was found in the sources checked."

    sections, unavailable = [], []
    for key, title in TITLES.items():
        unique = list({(item.label, item.detail): item for item in grouped[key]}.values())
        if unique:
            sections.append(IntelligenceSection(key=key, title=title, findings=unique[:10]))
        else:
            unavailable.append(UnavailableSection(key=key, title=title, reason=reason(key)))
    return sections, unavailable
