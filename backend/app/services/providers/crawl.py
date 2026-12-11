from __future__ import annotations

import hashlib
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx
import trafilatura
from bs4 import BeautifulSoup
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import SSRFError, sanitize_untrusted_text, validate_url_ssrf
from app.services.providers.manager import provider_manager

logger = get_logger(__name__)

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(?:\+?\d[\d\-\s().]{7,18}\d)")
_SOCIAL_PATTERNS = {
    "linkedin": re.compile(r"https?://(?:[a-z]+\.)?linkedin\.com/(?:company|in)/[A-Za-z0-9_\-]+", re.IGNORECASE),
    "facebook": re.compile(r"https?://(?:www\.)?facebook\.com/[A-Za-z0-9_.\-]+", re.IGNORECASE),
    "x": re.compile(r"https?://(?:www\.)?(?:twitter\.com|x\.com)/[A-Za-z0-9_]+", re.IGNORECASE),
}

_IMPORTANT_PAGE_KEYWORDS = ("about", "service", "product", "solution", "contact", "team", "career", "portfolio", "client", "work")


@dataclass
class CrawledPage:
    url: str
    final_url: str
    status_code: int
    title: str
    text: str
    emails: list[str] = field(default_factory=list)
    phones: list[str] = field(default_factory=list)
    social_links: dict[str, str] = field(default_factory=dict)
    content_hash: str = ""
    provider: str = "http_crawler"


def _safe_fetch_with_redirects(
    url: str,
    timeout: int,
    max_hops: int = 4,
    http_client: httpx.Client | None = None,
) -> tuple[str, int, str]:
    """Fetch a URL validating SSRF on the initial URL and every redirect target."""
    current = validate_url_ssrf(url)
    headers = {
        "User-Agent": "VELeadResearchBot/1.0 (+https://virtualemployee.com; public-info-check)",
        "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.8",
    }
    own_client = http_client is None
    client = http_client or httpx.Client(timeout=timeout, follow_redirects=False)
    try:
        for _ in range(max_hops + 1):
            resp = client.get(current, headers=headers)
            if resp.status_code in (301, 302, 303, 307, 308):
                loc = resp.headers.get("location")
                if not loc:
                    break
                next_url = urljoin(current, loc)
                current = validate_url_ssrf(next_url)
                continue
            return str(resp.url), resp.status_code, resp.text
        return current, 310, ""
    finally:
        if own_client:
            client.close()


def _is_allowed_by_robots(
    base_url: str,
    target_url: str,
    timeout: int,
    robots_cache: dict[str, RobotFileParser | None] | None = None,
) -> bool:
    """Check robots.txt politely (cached per host); fail open on unreachable robots.txt."""
    parsed = urlparse(base_url)
    host_key = f"{parsed.scheme}://{parsed.netloc}"
    if robots_cache is not None and host_key in robots_cache:
        rp = robots_cache[host_key]
        return rp.can_fetch("VELeadResearchBot", target_url) if rp is not None else True

    robots_url = f"{host_key}/robots.txt"
    try:
        validate_url_ssrf(robots_url)
        _, status, body = _safe_fetch_with_redirects(robots_url, timeout=min(5, timeout), max_hops=2)
        if status == 200 and body:
            rp = RobotFileParser()
            rp.parse(body.splitlines())
            if robots_cache is not None:
                robots_cache[host_key] = rp
            return rp.can_fetch("VELeadResearchBot", target_url)
    except Exception:
        if robots_cache is not None:
            robots_cache[host_key] = None
        return True
    if robots_cache is not None:
        robots_cache[host_key] = None
    return True


def fetch_page(
    db: Session,
    url: str,
    *,
    job_id: uuid.UUID | None = None,
    http_client: httpx.Client | None = None,
    robots_cache: dict[str, RobotFileParser | None] | None = None,
) -> CrawledPage | None:
    """Fetch and parse a single page using Firecrawl (when enabled) or free httpx+trafilatura fallback."""
    settings = get_settings()
    try:
        safe_url = validate_url_ssrf(url)
    except SSRFError as exc:
        logger.warning("Blocked SSRF URL %s: %s", url, exc)
        return None

    cached = provider_manager.get_cached(db, "crawl", safe_url)
    if cached is not None:
        provider_manager.finalize_reservation(
            db, None, provider=cached.get("provider", "http_crawler"), operation="crawl", job_id=job_id, success=True, cached=True
        )
        return CrawledPage(**cached["page"])

    # 1. Try Firecrawl only if explicitly enabled & quota available
    if provider_manager.is_provider_configured("firecrawl"):
        res = provider_manager.reserve_quota(db, "firecrawl", job_id=job_id, units=1)
        if res is not None:
            t0 = time.perf_counter()
            try:
                page = _crawl_firecrawl(safe_url, settings.firecrawl_api_key.strip(), settings.provider_timeout_seconds)
                lat = int((time.perf_counter() - t0) * 1000)
                provider_manager.finalize_reservation(
                    db, res, provider="firecrawl", operation="crawl", job_id=job_id, success=True, latency_ms=lat
                )
                provider_manager.put_cached(
                    db, "crawl", safe_url, safe_url, {"provider": "firecrawl", "page": page.__dict__}, settings.cache_ttl_crawl_seconds
                )
                return page
            except Exception as exc:
                lat = int((time.perf_counter() - t0) * 1000)
                provider_manager.finalize_reservation(
                    db, res, provider="firecrawl", operation="crawl", job_id=job_id, success=False, latency_ms=lat, error=str(exc)
                )

    # 2. Free fallback: SafeHttpCrawler (httpx + trafilatura + BeautifulSoup + robots.txt)
    if not _is_allowed_by_robots(safe_url, safe_url, settings.provider_timeout_seconds, robots_cache=robots_cache):
        logger.info("Skipping URL disallowed by robots.txt: %s", safe_url)
        return None

    t0 = time.perf_counter()
    try:
        final_url, status_code, html = _safe_fetch_with_redirects(
            safe_url, timeout=settings.provider_timeout_seconds, http_client=http_client
        )
        lat = int((time.perf_counter() - t0) * 1000)
        page = extract_page_signals(safe_url, final_url, status_code, html, provider="http_crawler")
        provider_manager.finalize_reservation(
            db,
            None,
            provider="http_crawler",
            operation="crawl",
            job_id=job_id,
            success=200 <= status_code < 400,
            latency_ms=lat,
        )
        if 200 <= status_code < 400:
            provider_manager.put_cached(
                db, "crawl", safe_url, safe_url, {"provider": "http_crawler", "page": page.__dict__}, settings.cache_ttl_crawl_seconds, status_code
            )
        return page
    except Exception as exc:
        lat = int((time.perf_counter() - t0) * 1000)
        provider_manager.finalize_reservation(
            db, None, provider="http_crawler", operation="crawl", job_id=job_id, success=False, latency_ms=lat, error=str(exc)
        )
        return None


def _crawl_firecrawl(url: str, api_key: str, timeout: int) -> CrawledPage:
    with httpx.Client(timeout=timeout) as client:
        resp = client.post(
            "https://api.firecrawl.dev/v2/scrape",
            headers={"Authorization": f"Bearer {api_key.strip()}"},
            json={"url": url, "formats": ["markdown", "html"]},
        )
        resp.raise_for_status()
        data = resp.json().get("data", {})
    html = data.get("html", "")
    md = data.get("markdown", "")
    page = extract_page_signals(url, data.get("metadata", {}).get("sourceURL", url), 200, html, provider="firecrawl")
    if md and len(md) > len(page.text):
        page.text = sanitize_untrusted_text(md, max_len=12000)
    return page


def extract_page_signals(url: str, final_url: str, status_code: int, html: str, provider: str = "http_crawler") -> CrawledPage:
    soup = BeautifulSoup(html or "", "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    extracted = trafilatura.extract(html or "", include_comments=False, include_tables=True) or ""
    if not extracted:
        extracted = soup.get_text(" ", strip=True)
    clean_text = sanitize_untrusted_text(extracted, max_len=12000)

    emails = sorted(set(_EMAIL_RE.findall(html or "")))[:10]
    phones = sorted({m.strip() for m in _PHONE_RE.findall(clean_text) if len(re.sub(r"\D", "", m)) >= 7})[:8]

    social_links: dict[str, str] = {}
    for platform, pat in _SOCIAL_PATTERNS.items():
        m = pat.search(html or "")
        if m:
            social_links[platform] = m.group(0)

    content_hash = hashlib.sha256((clean_text or html or "").encode("utf-8")).hexdigest()
    return CrawledPage(
        url=url,
        final_url=final_url,
        status_code=status_code,
        title=sanitize_untrusted_text(title, max_len=240),
        text=clean_text,
        emails=emails,
        phones=phones,
        social_links=social_links,
        content_hash=content_hash,
        provider=provider,
    )


def crawl_company_site(
    db: Session,
    root_url: str,
    *,
    job_id: uuid.UUID | None = None,
    max_pages: int | None = None,
    http_client: httpx.Client | None = None,
) -> list[CrawledPage]:
    """Crawl homepage and key corporate subpages (About, Services, Contact, Team, Careers, Portfolio)."""
    settings = get_settings()
    cap = min(max_pages or settings.max_pages_per_job, settings.max_pages_per_job)
    robots_cache: dict[str, RobotFileParser | None] = {}
    root_page = fetch_page(db, root_url, job_id=job_id, http_client=http_client, robots_cache=robots_cache)
    if root_page is None:
        return []

    pages: list[CrawledPage] = [root_page]
    seen = {root_page.final_url.rstrip("/"), root_url.rstrip("/")}

    parsed_root = urlparse(root_page.final_url or root_url)
    base = f"{parsed_root.scheme}://{parsed_root.netloc}"
    candidate_paths = ["/about", "/about-us", "/services", "/contact", "/contact-us", "/team", "/careers", "/portfolio"]

    # Also inspect raw HTML links from root if reachable
    for path in candidate_paths:
        if len(pages) >= cap:
            break
        target = urljoin(base, path)
        if target.rstrip("/") in seen:
            continue
        seen.add(target.rstrip("/"))
        sub = fetch_page(db, target, job_id=job_id, http_client=http_client, robots_cache=robots_cache)
        if sub is not None and 200 <= sub.status_code < 400 and len(sub.text) > 80:
            pages.append(sub)

    return pages
