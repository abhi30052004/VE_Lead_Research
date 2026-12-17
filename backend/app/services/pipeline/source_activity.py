"""Which sources a research run tried, and what happened. Built from the provider usage log, never inferred."""
from __future__ import annotations

import re
import uuid
from collections import defaultdict
from datetime import datetime
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Evidence, ProviderUsageLog
from app.schemas.reports import ReportSource, SourceActivity
from app.services.providers.manager import provider_manager
from app.services.providers.registry import get_country_coverage
from app.services.providers.source_roles import normalize_platform_url

PROVIDER_NAMES = {
    "website": "Official website",
    "tavily": "Tavily search", "serper": "Google search (Serper)", "duckduckgo": "DuckDuckGo search",
    "gdelt": "GDELT news index", "google_news": "Google News",
    "gleif": "GLEIF", "companies_house": "UK Companies House", "sec_edgar": "SEC EDGAR",
    "abr_au": "Australian Business Register", "ca_orgbook": "Canada OrgBook", "mca_india": "India MCA open data",
    "wikidata": "Wikidata", "wikipedia": "Wikipedia", "rdap_dns_tls": "Domain registration, DNS and TLS",
    "wayback": "Wayback Machine", "commoncrawl": "Common Crawl",
    "greenhouse": "Greenhouse", "lever": "Lever", "ashby": "Ashby",
    "github": "GitHub",
    "linkedin": "LinkedIn", "facebook": "Facebook", "instagram": "Instagram", "x": "X", "youtube": "YouTube",
}
OPERATION_CATEGORIES = {
    "search_gate": "Web search", "crawl": "Website", "domain_check": "Domain records", "search": "Web search", "news": "News",
    "registry_lookup": "Company registry", "financial_filing": "Financial filings", "archive": "Website history",
    "entity_discovery": "Public knowledge base", "job_board": "Job board", "public_signal": "Public technical signal",
    "social_profile": "Social profile",
}
CATEGORY_METHODS = {
    "Domain records": "RDAP, DNS and TLS lookup", "Web search": "Search discovery", "News": "Public news index",
    "Company registry": "Public registry API", "Financial filings": "Public filing API", "Website history": "Public archive API",
    "Public knowledge base": "Public API", "Job board": "Public job board API", "Public technical signal": "Public API",
    "Social profile": "Playwright browser",
}
_CRAWLERS = {"http_crawler": "HTML extraction", "crawl4ai": "Crawl4AI", "playwright": "Playwright", "firecrawl": "Firecrawl"}
# Pages on these sites are linked as evidence but never opened by the crawler.
_PLATFORMS = {
    "linkedin.com": ("linkedin", "LinkedIn", "Social profile"), "facebook.com": ("facebook", "Facebook", "Social profile"),
    "x.com": ("x", "X", "Social profile"), "twitter.com": ("x", "X", "Social profile"),
    "instagram.com": ("instagram", "Instagram", "Social profile"), "youtube.com": ("youtube", "YouTube", "Social profile"),
    "github.com": ("github", "GitHub", "Social profile"),
    "glassdoor.com": ("glassdoor", "Glassdoor", "Reputation"), "trustpilot.com": ("trustpilot", "Trustpilot", "Reputation"),
    "yelp.com": ("yelp", "Yelp", "Reputation"), "bbb.org": ("bbb", "Better Business Bureau", "Reputation"),
}
# A successful call to one of these can still find nothing about the company.
_LOOKUPS = {"Web search", "News", "Company registry", "Financial filings", "Public knowledge base", "Public technical signal"}
# Switched on and off by a setting rather than by a credential.
_TOGGLED = {"duckduckgo", "gdelt", "google_news", "wayback", "commoncrawl", "ca_orgbook", "greenhouse", "lever", "ashby"}


def classify_failure(error: str | None) -> tuple[str, str]:
    """Map a logged error to a status and a fixed public reason. Raw errors can hold URLs with keys in them."""
    text = re.sub(r"https?://\S+", "", error or "").lower()
    if "tavily free-only policy" in text:
        return "DISABLED", "Tavily account did not pass the free-only policy check. Check the account plan and paid-overage settings."
    if "login" in text or "authwall" in text or re.search(r"\b401\b", text):
        return "RESTRICTED", "Login is required to read this source."
    if "robots" in text:
        return "RESTRICTED", "The site's robots rules disallow automated collection."
    if re.search(r"\b(401|403|451)\b|captcha|robots|blocked|forbidden", text):
        return "RESTRICTED", "The source refused automated access."
    if re.search(r"\b(402|429)\b|quota|rate.?limit", text):
        return "QUOTA_EXCEEDED", "The source's usage limit was reached."
    if re.search(r"\b(404|410)\b|not found", text):
        return "NOT_FOUND", "The requested page or record does not exist."
    if "timeout" in text or "timed out" in text:
        return "FAILED", "The source did not respond in time."
    return "FAILED", "The request failed."


def _produced_evidence(provider: str, evidence: list[Evidence]) -> bool:
    return any(provider == item.provider or provider in (item.source_type or "") for item in evidence)


def summarise_attempts(logs: list[ProviderUsageLog], evidence: list[Evidence]) -> list[SourceActivity]:
    grouped: dict[tuple[str, str], list[ProviderUsageLog]] = defaultdict(list)
    for log in logs:
        category = OPERATION_CATEGORIES.get(log.operation)
        if category:
            # Every crawler reads the same source: the company's website.
            grouped[(category, "website" if category == "Website" else log.provider)].append(log)
    rows = []
    for (category, provider), calls in grouped.items():
        failures = [classify_failure(call.error) for call in calls if not call.success]
        succeeded = len(calls) - len(failures)
        if category == "Website" and succeeded:
            # The crawler also tries usual addresses such as /about-us. A site without one is not a partial result.
            failures = [item for item in failures if item[0] != "NOT_FOUND"]
        reason: str | None = None
        if failures:
            reason = " ".join(dict.fromkeys(text for _, text in failures))
            statuses = {name for name, _ in failures}
            status = "PARTIAL" if succeeded else (statuses.pop() if len(statuses) == 1 else "FAILED")
        elif category in _LOOKUPS and not _produced_evidence(provider, evidence):
            status = "NOT_FOUND"
            reason = (
                "API responded, but no verified company match was attributed to this report."
                if category in {"Company registry", "Financial filings", "Public knowledge base"}
                else "Search completed, but no verified company match was used in this report."
            )
        else:
            status = "SUCCESS"
        rows.append(SourceActivity(
            source=PROVIDER_NAMES.get(provider, provider), category=category, status=status, attempts=len(calls),
            succeeded=succeeded, from_cache=sum(bool(call.cached) for call in calls), reason=reason, key=provider,
            method=CATEGORY_METHODS.get(category) or " + ".join(
                label for name, label in _CRAWLERS.items() if any(call.provider == name for call in calls)),
        ))
    return rows


def _inactive_sources(db: Session, country: str, attempted: set[str]) -> list[SourceActivity]:
    _, registries = get_country_coverage(country)
    candidates = [("Web search", "tavily"), ("Web search", "duckduckgo"), ("News", "gdelt"),
                  ("Website history", "wayback"), ("Website history", "commoncrawl"),
                  ("Job board", "greenhouse"), ("Job board", "lever"), ("Job board", "ashby"),
                  *(("Company registry", name) for name in registries)]
    rows = []
    for category, provider in candidates:
        if provider in attempted:
            continue
        allowed, _ = provider_manager.is_provider_allowed(provider)
        if not allowed or (provider in _TOGGLED and not provider_manager.has_credentials(provider)):
            status, reason = "DISABLED", "Switched off in this system's settings."
        elif not provider_manager.has_credentials(provider):
            status, reason = "NOT_CONFIGURED", "No access key or contact details are configured."
        else:
            month, day = provider_manager.get_monthly_limit(provider), provider_manager.get_daily_limit(provider)
            if not (0 < month <= provider_manager.monthly_used(db, provider) or 0 < day <= provider_manager.daily_used(db, provider)):
                continue  # available, but this run did not call it
            status, reason = "QUOTA_EXCEEDED", "The source's usage limit was reached."
        rows.append(SourceActivity(source=PROVIDER_NAMES.get(provider, provider), category=category, status=status, reason=reason,
                                   key=provider, method=CATEGORY_METHODS.get(category, "")))
    return rows


def _platform(url: str) -> tuple[str, str, str] | None:
    match = normalize_platform_url(url)
    if match:
        if match.category == "social":
            return (match.platform, match.display_name, "Social profile")
        if match.category == "review":
            return (match.platform, match.display_name, "Reputation")
        if match.category == "directory":
            return (match.platform, match.display_name, "Company directory")
    host = (urlsplit(url).hostname or "").lower()
    return next((info for domain, info in _PLATFORMS.items() if host == domain or host.endswith(f".{domain}")), None)


def link_sources(activity: list[SourceActivity], sources: list[ReportSource]) -> list[SourceActivity]:
    """Attach each report source to the row that produced it, and add a row for every platform that was only linked to."""
    rows = [row.model_copy(update={"references": []}) for row in activity]
    if not rows:
        return rows  # nothing was recorded for this run
    attempted_keys = {row.key for row in rows if row.attempts > 0 and row.key}
    platforms: dict[str, SourceActivity] = {}
    for source in sources:
        info = _platform(source.url)
        if info and source.source_type != "official_website" and info[0] not in attempted_keys:
            key, name, category = info
            social = category == "Social profile"
            row = platforms.setdefault(key, SourceActivity(
                source=name, category=category, key=key, status="LINK_ONLY",
                method="Official website link discovery" if source.source_type == "official_social_link" else "Search discovery",
                reason="The profile link was found. The profile page itself was not opened." if social
                else "A page was found, but review sites are not read automatically. Only the search excerpt is used.",
            ))
            row.references.append(source.reference)
        for row in rows:
            if not row.attempts:
                continue
            matches = (
                source.source_type in ("official_website", "website_code", "website_search_indexed") if row.key == "website"
                else source.source_type.startswith(("archive_", "archived_")) if row.category == "Website history"
                else row.key == source.provider or row.key in source.source_type
                or (bool(info) and row.key == info[0] and (source.source_type.startswith("social_search_") or source.source_type == "official_social_link"))
            )
            if matches:
                row.references.append(source.reference)
                if source.source_type.startswith("social_search_") and row.category == "Social profile" and row.status in ("RESTRICTED", "FAILED", "QUOTA_EXCEEDED"):
                    row.status = "PARTIAL"
                    row.method = "Direct access attempted; indexed search excerpts collected"
        if row.attempts and row.status == "SUCCESS" and not row.references and not row.reason:
            row.reason = "API responded; no records were cited in the final report."
    used = [row for row in rows if row.attempts]
    return [*used, *platforms.values(), *(row for row in rows if not row.attempts)]


def collect_source_activity(
    db: Session, *, job_id: uuid.UUID, since: datetime, evidence: list[Evidence], country: str,
    include_inactive: bool,
) -> list[SourceActivity]:
    """`include_inactive` reads today's settings, so use it only while the run is being finalised."""
    logs = list(db.scalars(select(ProviderUsageLog).where(
        ProviderUsageLog.job_id == job_id, ProviderUsageLog.created_at >= since)))
    rows = summarise_attempts(logs, evidence)
    if include_inactive:
        rows += _inactive_sources(db, country, {log.provider for log in logs})
    order = list(dict.fromkeys(OPERATION_CATEGORIES.values()))
    return sorted(rows, key=lambda row: (order.index(row.category), row.attempts == 0, row.source))
