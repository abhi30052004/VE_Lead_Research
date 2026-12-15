"""Which sources a research run tried, and what happened. Built from the provider usage log, never inferred."""
from __future__ import annotations

import re
import uuid
from collections import defaultdict
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Evidence, ProviderUsageLog
from app.schemas.reports import SourceActivity
from app.services.providers.manager import provider_manager
from app.services.providers.registry import get_country_coverage

PROVIDER_NAMES = {
    "http_crawler": "Company website (direct fetch)", "crawl4ai": "Company website (Crawl4AI)",
    "playwright": "Company website (Playwright)", "firecrawl": "Company website (Firecrawl)",
    "tavily": "Tavily search", "duckduckgo": "DuckDuckGo search", "gdelt": "GDELT news index",
    "gleif": "GLEIF legal entity register", "companies_house": "UK Companies House", "sec_edgar": "SEC EDGAR",
    "abr_au": "Australian Business Register", "ca_orgbook": "Canada OrgBook", "mca_india": "India MCA open data",
    "wikidata": "Wikidata", "wikipedia": "Wikipedia", "rdap_dns_tls": "Domain registration, DNS and TLS",
    "wayback": "Wayback Machine", "commoncrawl": "Common Crawl",
}
OPERATION_CATEGORIES = {
    "crawl": "Website", "domain_check": "Domain records", "search": "Web search", "news": "News",
    "registry_lookup": "Company registry", "financial_filing": "Financial filings", "archive": "Website history",
    "entity_discovery": "Public knowledge base",
}
# A successful call to one of these can still find nothing about the company.
_LOOKUPS = {"Web search", "News", "Company registry", "Financial filings", "Public knowledge base"}
# Switched on and off by a setting rather than by a credential.
_TOGGLED = {"duckduckgo", "gdelt", "wayback", "commoncrawl", "ca_orgbook"}


def classify_failure(error: str | None) -> tuple[str, str]:
    """Map a logged error to a status and a fixed public reason. Raw errors can hold URLs with keys in them."""
    text = re.sub(r"https?://\S+", "", error or "").lower()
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
            grouped[(category, log.provider)].append(log)
    rows = []
    for (category, provider), calls in grouped.items():
        failures = [classify_failure(call.error) for call in calls if not call.success]
        succeeded = len(calls) - len(failures)
        reason: str | None = None
        if failures:
            reason = " ".join(dict.fromkeys(text for _, text in failures))
            statuses = {name for name, _ in failures}
            status = "PARTIAL" if succeeded else (statuses.pop() if len(statuses) == 1 else "FAILED")
        elif category in _LOOKUPS and not _produced_evidence(provider, evidence):
            status, reason = "NOT_FOUND", "Searched, but nothing could be attributed to this company."
        else:
            status = "SUCCESS"
        rows.append(SourceActivity(
            source=PROVIDER_NAMES.get(provider, provider), category=category, status=status, attempts=len(calls),
            succeeded=succeeded, from_cache=sum(bool(call.cached) for call in calls), reason=reason,
        ))
    return rows


def _inactive_sources(db: Session, country: str, attempted: set[str]) -> list[SourceActivity]:
    _, registries = get_country_coverage(country)
    candidates = [("Web search", "tavily"), ("Web search", "duckduckgo"), ("News", "gdelt"),
                  ("Website history", "wayback"), ("Website history", "commoncrawl"),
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
        rows.append(SourceActivity(source=PROVIDER_NAMES.get(provider, provider), category=category, status=status, reason=reason))
    return rows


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
