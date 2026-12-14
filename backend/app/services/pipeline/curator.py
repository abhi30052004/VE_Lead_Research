from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from app.core.config import get_settings
from app.services.providers.crawl import CrawledPage
from app.services.providers.domain import DomainIntel
from app.services.providers.search import SearchHit

_TRACKING_PARAMS = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "gclid", "fbclid", "ref"}

_PLACEHOLDER_PATTERNS = [
    re.compile(r"\blorem ipsum\b", re.IGNORECASE),
    re.compile(r"\bcoming soon\b", re.IGNORECASE),
    re.compile(r"\bunder construction\b", re.IGNORECASE),
    re.compile(r"\byour company name\b", re.IGNORECASE),
    re.compile(r"\bexample\.com\b", re.IGNORECASE),
    re.compile(r"\binsert text here\b", re.IGNORECASE),
]

_PARKED_PATTERNS = [
    re.compile(r"\bthis domain is for sale\b", re.IGNORECASE),
    re.compile(r"\bbuy this domain\b", re.IGNORECASE),
    re.compile(r"\bdomain is parked\b", re.IGNORECASE),
    re.compile(r"\bparked free\b", re.IGNORECASE),
    re.compile(r"\b(sedo|hugedomains|afternic|dan\.com)\b", re.IGNORECASE),
]

_TEMPLATE_PHRASES = [
    "we are a leading provider of innovative solutions",
    "passionate team of experts dedicated to excellence",
    "transforming ideas into reality",
    "all rights reserved. powered by wordpress theme",
]


@dataclass
class CuratedSource:
    category: str  # official_site | registry | social | reputation | search
    title: str
    url: str
    normalized_url: str
    snippet: str
    source_type: str
    is_primary_source: bool
    relevance_score: float
    content_hash: str
    published_at: str | None = None


def normalize_source_url(url: str) -> str:
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    filtered_qs = [(k, v) for k, v in parse_qsl(parsed.query) if k.lower() not in _TRACKING_PARAMS]
    path = parsed.path.rstrip("/") or "/"
    return urlunparse(("https", host, path, "", urlencode(filtered_qs), ""))


def curate_sources(
    *,
    official_domain: str | None,
    pages: list[CrawledPage],
    search_hits_by_category: dict[str, list[SearchHit]],
    max_per_category: int | None = None,
) -> list[CuratedSource]:
    """Normalize URLs, deduplicate sources/findings, rank by reliability & relevance, and cap per category."""
    settings = get_settings()
    cap = max_per_category or settings.max_curated_sources_per_category
    seen_urls: set[str] = set()
    seen_hashes: set[str] = set()
    by_category: dict[str, list[CuratedSource]] = {}

    # 1. Official crawled pages (highest reliability)
    for page in pages:
        nurl = normalize_source_url(page.final_url or page.url)
        chash = page.content_hash or hashlib.sha256(page.text.encode("utf-8")).hexdigest()
        if nurl in seen_urls or (chash in seen_hashes and len(page.text) > 100):
            continue
        seen_urls.add(nurl)
        seen_hashes.add(chash)
        is_primary = bool(official_domain and official_domain in nurl)
        by_category.setdefault("official_site", []).append(
            CuratedSource(
                category="official_site",
                title=page.title or nurl,
                url=page.final_url or page.url,
                normalized_url=nurl,
                snippet=page.text[:1500],
                source_type="official_website",
                is_primary_source=is_primary,
                relevance_score=0.98 if is_primary else 0.75,
                content_hash=chash,
                published_at=getattr(page, "published_at", None),
            )
        )

    # 2. Search hits grouped by category
    for cat, hits in search_hits_by_category.items():
        for idx, hit in enumerate(hits):
            nurl = normalize_source_url(hit.url)
            text_sig = hashlib.sha256(f"{hit.title}:{hit.snippet}".lower().encode("utf-8")).hexdigest()
            if nurl in seen_urls or text_sig in seen_hashes:
                continue
            seen_urls.add(nurl)
            seen_hashes.add(text_sig)
            is_primary = bool(official_domain and official_domain in nurl)
            reliability = 0.9 if is_primary else (0.8 if cat in ("registry", "social") else 0.65)
            relevance = max(0.2, reliability - idx * 0.05)
            by_category.setdefault(cat, []).append(
                CuratedSource(
                    category=cat,
                    title=hit.title or nurl,
                    url=hit.url,
                    normalized_url=nurl,
                    snippet=hit.snippet,
                    source_type=f"search_{hit.provider}",
                    is_primary_source=is_primary,
                    relevance_score=relevance,
                    content_hash=text_sig,
                    published_at=hit.published_at,
                )
            )

    curated: list[CuratedSource] = []
    for cat, items in by_category.items():
        items.sort(key=lambda x: (x.is_primary_source, x.relevance_score), reverse=True)
        curated.extend(items[:cap])
    return curated


def analyze_website_authenticity(
    pages: list[CrawledPage],
    domain_intel: DomainIntel | None,
) -> dict[str, Any]:
    """Detect placeholder content, parked domains, template duplication signals, and missing contacts."""
    flags: list[str] = []
    is_parked = False
    has_placeholder = False
    template_signals: list[str] = []

    if not pages:
        flags.append("website_unreachable_or_empty")
        return {
            "authenticity_flags": flags,
            "is_parked": False,
            "has_placeholder_text": False,
            "duplicate_template_signals": template_signals,
        }

    combined_text = "\n".join(f"{p.title}\n{p.text}" for p in pages)
    all_emails: set[str] = set()
    all_phones: set[str] = set()
    for p in pages:
        all_emails.update(p.emails)
        all_phones.update(p.phones)

    for pat in _PARKED_PATTERNS:
        if pat.search(combined_text):
            is_parked = True
            flags.append("parked_domain_indicators")
            break

    for pat in _PLACEHOLDER_PATTERNS:
        if pat.search(combined_text):
            has_placeholder = True
            flags.append("placeholder_text_detected")
            break

    lower_text = combined_text.lower()
    for phrase in _TEMPLATE_PHRASES:
        if phrase in lower_text:
            template_signals.append(phrase)
    if len(template_signals) >= 2:
        flags.append("generic_template_boilerplate")

    # Duplicate content across multiple distinct page URLs
    hashes = [p.content_hash for p in pages if p.content_hash and len(p.text) > 100]
    if len(hashes) >= 3 and len(set(hashes)) == 1:
        flags.append("identical_content_across_pages")
        template_signals.append("identical_page_hash_across_subpages")

    if not all_emails and not all_phones:
        flags.append("missing_public_contact_details")

    if len(combined_text.strip()) < 200:
        flags.append("minimal_website_content")

    if domain_intel and domain_intel.tls_valid is False:
        flags.append("invalid_or_missing_tls")

    if any(getattr(p, "is_js_only", False) for p in pages) and len(combined_text.strip()) < 200:
        flags.append("javascript_only_shell")

    if any(getattr(p, "page_status", "") == "BLOCKED" or p.status_code in (401, 403, 429) for p in pages):
        flags.append("access_blocked_by_site")

    return {
        "authenticity_flags": sorted(set(flags)),
        "is_parked": is_parked,
        "has_placeholder_text": has_placeholder,
        "duplicate_template_signals": template_signals,
    }
