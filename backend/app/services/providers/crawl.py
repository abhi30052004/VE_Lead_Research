from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse
from urllib.robotparser import RobotFileParser

import httpx
import trafilatura
from bs4 import BeautifulSoup
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import (
    SSRFError,
    resolve_public_addresses,
    sanitize_untrusted_text,
    validate_browser_request_url,
    validate_url_ssrf,
)
from app.services.providers.job_boards import find_job_board_links
from app.services.providers.page_technology import find_page_technologies
from app.services.providers.manager import parse_retry_after, provider_manager
from app.services.providers.source_roles import extract_social_links
from app.services.providers.website_details import extract_website_details

logger = get_logger(__name__)

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(?:\+?\d[\d\-\s().]{7,18}\d)")

_IMPORTANT_PAGE_KEYWORDS = ("about", "service", "product", "solution", "contact", "team", "career", "portfolio", "client", "work", "leadership", "case-stud", "investor", "procurement", "supplier")
_CAREERS_PATH_RE = re.compile(r"/(?:careers?|jobs|vacancies)(?:/|$)", re.IGNORECASE)
_SECTION_TAGS = {
    "about": ("about", "company", "who-we-are", "story"),
    "services": ("service", "solution", "product", "capabilit", "offering"),
    "contact": ("contact", "reach-us", "get-in-touch", "office"),
    "team": ("team", "leadership", "people", "founders"),
    "careers": ("career", "careers", "job", "jobs", "hiring", "openings"),
    "portfolio": ("portfolio", "case-stud", "project", "client", "work"),
}
_TRACKING_PARAMS = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "gclid", "fbclid", "ref"}
_CAPTCHA_BLOCK_RE = re.compile(
    r"\b(?:cf-turnstile|g-recaptcha|h-captcha|hcaptcha|recaptcha|verify\s+you\s+are\s+human|"
    r"attention\s+required!\s*\|\s*cloudflare|checking\s+your\s+browser\s+before\s+accessing|"
    r"just\s+a\s+moment\.\.\.|please\s+enable\s+cookies|access\s+denied)\b",
    re.IGNORECASE,
)
_JS_REQUIRED_RE = re.compile(
    r"\b(?:enable\s+javascript|you\s+need\s+to\s+enable\s+javascript|javascript\s+is\s+(?:required|disabled)|"
    r"browser\s+does\s+not\s+support\s+javascript)\b",
    re.IGNORECASE,
)
_SOFT_404_TITLE_RE = re.compile(
    r"\b(?:404\b|page\s+not\s+found|not\s+found|page\s+unavailable|unavailable\s+page|"
    r"content\s+isn'?t\s+available|account\s+doesn'?t\s+exist|profile\s+not\s+found)\b",
    re.IGNORECASE,
)
_SOFT_404_BODY_RE = re.compile(
    r"\b(?:page\s+not\s+found|404\s+(?:error|not\s+found)|"
    r"this\s+page\s+(?:isn'?t|is\s+not)\s+available|page\s+is\s+unavailable|"
    r"this\s+content\s+(?:isn'?t|is\s+not)\s+available|"
    r"sorry,?\s+this\s+page\s+doesn'?t\s+exist|account\s+doesn'?t\s+exist|"
    r"profile\s+(?:is\s+)?unavailable)\b",
    re.IGNORECASE,
)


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
    job_boards: list[str] = field(default_factory=list)
    technologies: list[str] = field(default_factory=list)
    content_hash: str = ""
    provider: str = "http_crawler"
    relevant_links: list[str] = field(default_factory=list)
    addresses: list[str] = field(default_factory=list)
    sections_detected: list[str] = field(default_factory=list)
    retrieved_at: str = ""
    published_at: str | None = None
    meta_description: str = ""
    json_ld_org: dict[str, Any] = field(default_factory=dict)
    page_status: str = "ACCESSIBLE"
    is_js_only: bool = False
    error_detail: str = ""
    collected_details: list[dict[str, str]] = field(default_factory=list)


def _normalize_crawl_url(url: str) -> str:
    parsed = urlparse((url or "").strip())
    host = (parsed.hostname or "").lower().removeprefix("www.")
    filtered_qs = [(k, v) for k, v in parse_qsl(parsed.query) if k.lower() not in _TRACKING_PARAMS]
    path = parsed.path.rstrip("/") or "/"
    return urlunparse((parsed.scheme.lower() or "https", host, path, "", urlencode(filtered_qs), ""))


def _validate_browser_subresource_decision(req_url: str) -> tuple[bool, str | None]:
    """Return (allowed, error_reason) for Playwright/browser navigation and subresource interception."""
    try:
        validate_browser_request_url(req_url, allow_safe_data_media=False, resolve_dns=True)
        return True, None
    except SSRFError as exc:
        return False, str(exc)


def _safe_fetch_with_redirects(
    url: str,
    timeout: int,
    max_hops: int = 4,
    http_client: httpx.Client | None = None,
    max_bytes: int = 2_000_000,
    retry_after_out: dict[str, float | None] | None = None,
) -> tuple[str, int, str]:
    """
    Fetch a URL validating SSRF and resolving/pinning public IPs on the initial URL
    and EVERY redirect hop to defeat DNS rebinding, private-IP, and metadata endpoints.
    """
    settings = get_settings()
    eff_hops = min(max_hops, settings.crawler_max_redirects)
    eff_bytes = min(max_bytes, settings.crawler_max_response_bytes)
    current = url
    headers = {
        "User-Agent": "VELeadResearchBot/1.0 (+https://virtualemployee.com; public-info-check)",
        "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.8",
    }
    for _ in range(eff_hops + 1):
        target = httpx.URL(validate_url_ssrf(current, resolve_dns=False))
        port = target.port or (443 if target.scheme == "https" else 80)
        addresses = resolve_public_addresses(target.host, port)
        ordered_addrs = sorted(addresses, key=lambda a: (":" in a, a))
        if not ordered_addrs:
            raise SSRFError("Destination resolved to no permitted public addresses")
        pinned = target.copy_with(host=ordered_addrs[0])
        connection = nullcontext(http_client) if http_client else httpx.Client(timeout=timeout, trust_env=False)
        with connection as client, client.stream(
            "GET",
            pinned,
            headers={**headers, "Host": target.netloc.decode("ascii")},
            extensions={"sni_hostname": target.host},
            follow_redirects=False,
        ) as resp:
            if resp.status_code in (301, 302, 303, 307, 308):
                loc = resp.headers.get("location")
                if not loc:
                    break
                current = urljoin(current, loc)
                continue

            if resp.status_code == 429 and retry_after_out is not None:
                retry_after_out["seconds"] = parse_retry_after(resp.headers.get("Retry-After"))

            content_len = resp.headers.get("Content-Length")
            if content_len and content_len.isdigit() and int(content_len) > eff_bytes * 2:
                return current, resp.status_code, ""

            read_cap = eff_bytes if resp.is_success else min(131_072, eff_bytes)
            content = bytearray()
            for chunk in resp.iter_bytes(chunk_size=65536):
                content.extend(chunk)
                if len(content) >= read_cap:
                    break
            decoded = content[:read_cap].decode(resp.encoding or "utf-8", errors="replace")
            if not resp.is_success and resp.status_code not in (401, 403, 429):
                return current, resp.status_code, ""
            return current, resp.status_code, decoded
    return current, 310, ""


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


def _fetch_http_network(safe_url: str, timeout: int, http_client: httpx.Client | None = None) -> tuple[CrawledPage | None, int, str | None]:
    """Pure network HTTP fetch + parse (thread-safe, no DB calls)."""
    t0 = time.perf_counter()
    retry_box: dict[str, float | None] = {"seconds": None}
    try:
        final_url, status_code, html = _safe_fetch_with_redirects(
            safe_url, timeout=min(10, timeout), http_client=http_client, retry_after_out=retry_box
        )
        lat = int((time.perf_counter() - t0) * 1000)
        page = extract_page_signals(safe_url, final_url, status_code, html, provider="http_crawler")
        if status_code == 429 and retry_box["seconds"] is not None:
            page.error_detail = f"HTTP 429 rate limited (Retry-After={retry_box['seconds']:.0f}s)"
        return page, lat, None
    except SSRFError as exc:
        lat = int((time.perf_counter() - t0) * 1000)
        return None, lat, f"SSRF_BLOCKED: {exc}"
    except Exception as exc:
        lat = int((time.perf_counter() - t0) * 1000)
        return None, lat, str(exc)


def _failure_text(page: CrawledPage) -> str:
    if page.error_detail:
        return page.error_detail
    if page.page_status == "BLOCKED":
        return f"HTTP {page.status_code} access blocked"
    if page.page_status != "ACCESSIBLE":
        return f"HTTP {page.status_code} ({page.page_status})"
    if not page.text.strip():
        return f"HTTP {page.status_code} empty content"
    return f"HTTP {page.status_code}"


def _is_usable_browser_page(page: CrawledPage) -> bool:
    return (
        200 <= page.status_code < 400
        and page.page_status not in ("BLOCKED", "NOT_FOUND", "INACCESSIBLE", "JS_REQUIRED")
        and bool(page.text.strip())
    )


def fetch_page(
    db: Session,
    url: str,
    *,
    job_id: uuid.UUID | None = None,
    http_client: httpx.Client | None = None,
    robots_cache: dict[str, RobotFileParser | None] | None = None,
) -> CrawledPage | None:
    """
    Fetch and parse a single page using:
    1. Free HTTPX + Trafilatura + BeautifulSoup obeying robots.txt & SSRF pinning
    2. Optional Crawl4AI or Playwright dynamic rendering strictly for JS-only public pages
       (never used to bypass CAPTCHA, auth walls, 401/403/429 blocks, or robots.txt)
    3. Optional Firecrawl free-tier fallback only when explicitly configured
    """
    settings = get_settings()
    try:
        safe_url = validate_url_ssrf(url)
    except SSRFError:
        logger.warning("Rejected an unsafe crawler destination")
        return None

    if not _is_allowed_by_robots(safe_url, safe_url, settings.provider_timeout_seconds, robots_cache=robots_cache):
        logger.info("Skipping URL disallowed by robots.txt")
        provider_manager.finalize_reservation(
            db, None, provider="http_crawler", operation="crawl", job_id=job_id, success=False,
            error="Disallowed by target robots.txt", affect_health=False,
        )
        return CrawledPage(
            url=safe_url,
            final_url=safe_url,
            status_code=0,
            title="",
            text="",
            provider="robots_guard",
            page_status="ROBOTS_DISALLOWED",
            retrieved_at=datetime.now(timezone.utc).isoformat(),
            error_detail="Disallowed by target robots.txt",
        )

    cached = provider_manager.get_cached(db, "crawl", safe_url)
    if cached is not None:
        provider_manager.finalize_reservation(
            db, None, provider=cached.get("provider", "http_crawler"), operation="crawl", job_id=job_id, success=True, cached=True
        )
        return CrawledPage(**cached["page"])

    # 1. Playwright first-priority renderer when explicitly enabled (respects robots.txt & SSRF, never bypasses blocks)
    if provider_manager.is_provider_configured("playwright"):
        res_pw = provider_manager.reserve_quota(db, "playwright", job_id=job_id, units=1)
        if res_pw is not None:
            t0 = time.perf_counter()
            try:
                page = provider_manager.execute_with_policy(
                    "playwright",
                    lambda: _crawl_with_playwright(safe_url, settings.provider_timeout_seconds, settings.crawler_max_response_bytes),
                )
                lat = int((time.perf_counter() - t0) * 1000)
                usable = _is_usable_browser_page(page)
                provider_manager.finalize_reservation(
                    db,
                    res_pw,
                    provider="playwright",
                    operation="crawl",
                    job_id=job_id,
                    success=usable,
                    latency_ms=lat,
                    error=None if usable else _failure_text(page),
                    affect_health=False,
                )
                if usable:
                    provider_manager.put_cached(db, "crawl", safe_url, safe_url, {"provider": "playwright", "page": page.__dict__}, settings.cache_ttl_crawl_seconds, page.status_code)
                    return page
                if page.page_status in ("BLOCKED", "NOT_FOUND") or page.status_code in (401, 403, 404, 410, 429):
                    return page
            except Exception as exc:
                lat = int((time.perf_counter() - t0) * 1000)
                provider_manager.finalize_reservation(db, res_pw, provider="playwright", operation="crawl", job_id=job_id, success=False, latency_ms=lat, error=str(exc), affect_health=False)

    # 2. Free-first HTTP crawler: SafeHttpCrawler (httpx + trafilatura + BeautifulSoup + robots.txt)
    http_page, http_lat, http_err = _fetch_http_network(safe_url, settings.provider_timeout_seconds, http_client=http_client)
    if http_page is not None:
        http_ok = 200 <= http_page.status_code < 300 and http_page.page_status == "ACCESSIBLE"
        provider_manager.finalize_reservation(
            db,
            None,
            provider="http_crawler",
            operation="crawl",
            job_id=job_id,
            success=http_ok,
            latency_ms=http_lat,
            error=None if http_ok else _failure_text(http_page),
            affect_health=False,
        )
        # Never attempt bypass on CAPTCHA/auth/rate-limit blocks or 404/410
        if http_page.page_status in ("BLOCKED", "NOT_FOUND") or http_page.status_code in (401, 403, 404, 410, 429):
            return http_page
        # Return immediately when HTTP fetch succeeded with meaningful non-JS-shell text
        if 200 <= http_page.status_code < 300 and not http_page.is_js_only and len(http_page.text.strip()) >= 100:
            provider_manager.put_cached(
                db, "crawl", safe_url, safe_url, {"provider": "http_crawler", "page": http_page.__dict__}, settings.cache_ttl_crawl_seconds, http_page.status_code
            )
            return http_page
    else:
        provider_manager.finalize_reservation(
            db, None, provider="http_crawler", operation="crawl", job_id=job_id, success=False, latency_ms=http_lat, error=http_err, affect_health=False
        )
        if http_err and "SSRF_BLOCKED" in http_err:
            return None

    # 3. Optional Crawl4AI fallback strictly for JS-required shells (never bypasses blocks/CAPTCHA)
    can_render_js = http_page is not None and (http_page.is_js_only or len(http_page.text.strip()) < 100) and http_page.page_status != "BLOCKED"
    if can_render_js and provider_manager.is_provider_configured("crawl4ai"):
        res_c4 = provider_manager.reserve_quota(db, "crawl4ai", job_id=job_id, units=1)
        if res_c4 is not None:
            t0 = time.perf_counter()
            try:
                page = provider_manager.execute_with_policy(
                    "crawl4ai",
                    lambda: _crawl_with_crawl4ai(safe_url, settings.provider_timeout_seconds),
                )
                lat = int((time.perf_counter() - t0) * 1000)
                usable = _is_usable_browser_page(page)
                provider_manager.finalize_reservation(
                    db,
                    res_c4,
                    provider="crawl4ai",
                    operation="crawl",
                    job_id=job_id,
                    success=usable,
                    latency_ms=lat,
                    error=None if usable else _failure_text(page),
                )
                if usable:
                    provider_manager.put_cached(db, "crawl", safe_url, safe_url, {"provider": "crawl4ai", "page": page.__dict__}, settings.cache_ttl_crawl_seconds, page.status_code)
                    return page
                if page.page_status in ("BLOCKED", "NOT_FOUND") or page.status_code in (401, 403, 404, 410, 429):
                    return page
            except Exception as exc:
                lat = int((time.perf_counter() - t0) * 1000)
                provider_manager.finalize_reservation(db, res_c4, provider="crawl4ai", operation="crawl", job_id=job_id, success=False, latency_ms=lat, error=str(exc))

    # 3. Firecrawl fallback only when explicitly enabled, free-tier quota remains, and page was not explicitly blocked/404
    if provider_manager.is_provider_configured("firecrawl"):
        res = provider_manager.reserve_quota(db, "firecrawl", job_id=job_id, units=1)
        if res is not None:
            t0 = time.perf_counter()
            try:
                page = provider_manager.execute_with_policy(
                    "firecrawl",
                    lambda: _crawl_firecrawl(safe_url, settings.firecrawl_api_key.strip(), settings.provider_timeout_seconds),
                )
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

    return http_page


def _crawl_with_crawl4ai(url: str, timeout: int) -> CrawledPage:
    """Optional Crawl4AI adapter (https://docs.crawl4ai.com/) with SSRF/redirect guards."""
    safe_url = validate_browser_request_url(url, resolve_dns=True)
    import asyncio
    from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig  # type: ignore

    async def _run() -> CrawledPage:
        browser_cfg = BrowserConfig(headless=True, verbose=False)
        run_cfg = CrawlerRunConfig(page_timeout=min(20, max(5, timeout)) * 1000)
        async with AsyncWebCrawler(config=browser_cfg) as crawler:
            result = await crawler.arun(url=safe_url, config=run_cfg)
        final_url = validate_browser_request_url(getattr(result, "url", None) or safe_url, resolve_dns=True)
        html = getattr(result, "html", "") or ""
        status_code = int(getattr(result, "status_code", None) or 200)
        return extract_page_signals(safe_url, final_url, status_code, html, provider="crawl4ai")

    return asyncio.run(_run())


def _crawl_with_playwright(url: str, timeout: int, max_bytes: int = 2_000_000) -> CrawledPage:
    """
    Optional Playwright adapter (https://playwright.dev/python/) enforcing SSRF/private-network/
    cloud-metadata checks on every browser navigation and subresource request.
    """
    safe_url = validate_browser_request_url(url, resolve_dns=True)
    from playwright.sync_api import sync_playwright  # type: ignore

    t0 = time.perf_counter()
    nav_timeout_ms = min(20, max(5, timeout)) * 1000
    hydrate_wait_ms = min(3000, max(1000, timeout * 250))

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="VELeadResearchBot/1.0 (+https://virtualemployee.com; public-info-check)",
            ignore_https_errors=False,
        )
        try:
            page = context.new_page()

            def _handle_route(route) -> None:
                allowed, _reason = _validate_browser_subresource_decision(route.request.url)
                if not allowed:
                    route.abort("blockedbyclient")
                else:
                    route.continue_()

            page.route("**/*", _handle_route)
            resp = page.goto(safe_url, wait_until="domcontentloaded", timeout=nav_timeout_ms)
            status_code = int(resp.status if resp else 200)
            if 200 <= status_code < 300:
                try:
                    page.wait_for_function(
                        "() => (document.body && document.body.innerText ? document.body.innerText.trim().length : 0) >= 150",
                        timeout=hydrate_wait_ms,
                    )
                except Exception:
                    # Shell did not finish hydrating within the bounded window; extract whatever rendered.
                    pass
            final_url = validate_browser_request_url(page.url or safe_url, resolve_dns=True)
            html = (page.content() or "")[:max_bytes]
        finally:
            context.close()
            browser.close()
    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    parsed = extract_page_signals(safe_url, final_url, status_code, html, provider="playwright")
    logger.info(
        "Playwright render finished for %s in %dms (status=%d, page_status=%s, chars=%d)",
        final_url,
        elapsed_ms,
        status_code,
        parsed.page_status,
        len(parsed.text),
    )
    return parsed


def _crawl_firecrawl(url: str, api_key: str, timeout: int) -> CrawledPage:
    with httpx.Client(timeout=timeout, trust_env=False) as client:
        resp = client.post(
            "https://api.firecrawl.dev/v2/scrape",
            headers={"Authorization": f"Bearer {api_key.strip()}"},
            json={"url": url, "formats": ["markdown", "html", "links"]},
        )
        resp.raise_for_status()
        data = resp.json().get("data", {})
    html = data.get("html", "")
    md = data.get("markdown", "")
    metadata = data.get("metadata") or {}
    final_url = validate_url_ssrf(metadata.get("sourceURL") or url)
    status_code = int(metadata.get("statusCode") or 200)
    if not (200 <= status_code < 300) or not (html or md):
        raise ValueError("Firecrawl did not return accessible page content")
    page = extract_page_signals(url, final_url, status_code, html, provider="firecrawl")
    page.social_links.update(extract_social_links(md, [link for link in data.get("links", []) if isinstance(link, str)]))
    if md and len(md) > len(page.text):
        page.text = sanitize_untrusted_text(md, max_len=12000)
    return page


def _extract_json_ld_org(soup: BeautifulSoup) -> dict[str, Any]:
    """Safely extract sanitized Organization / LocalBusiness / Corporation JSON-LD metadata."""
    org_types = {"organization", "corporation", "localbusiness", "professionalservice", "ngo"}

    def _visit(node: Any) -> dict[str, Any] | None:
        if isinstance(node, list):
            for item in node:
                found = _visit(item)
                if found:
                    return found
            return None
        if not isinstance(node, dict):
            return None
        raw_type = node.get("@type")
        types = [raw_type] if isinstance(raw_type, str) else (raw_type if isinstance(raw_type, list) else [])
        if any(str(t).strip().lower().split("/")[-1] in org_types for t in types):
            return node
        if "@graph" in node:
            return _visit(node["@graph"])
        return None

    for script in soup.select('script[type="application/ld+json"]'):
        raw_json = (script.string or script.get_text() or "").strip()
        if not raw_json:
            continue
        try:
            parsed = json.loads(raw_json)
        except Exception:
            continue
        org = _visit(parsed)
        if not org:
            continue
        addr = org.get("address")
        addr_str = ""
        if isinstance(addr, dict):
            parts = [addr.get("streetAddress"), addr.get("addressLocality"), addr.get("addressRegion"), addr.get("postalCode"), addr.get("addressCountry")]
            addr_str = ", ".join(str(p).strip() for p in parts if p)
        elif isinstance(addr, str):
            addr_str = addr.strip()

        same_as_raw = org.get("sameAs") or []
        if isinstance(same_as_raw, str):
            same_as_raw = [same_as_raw]
        same_as = [str(u).strip()[:300] for u in same_as_raw[:8] if isinstance(u, str) and u.strip().startswith(("http://", "https://"))]

        founders_raw = org.get("founder") or org.get("founders") or []
        founders = [
            sanitize_untrusted_text(str(f.get("name") if isinstance(f, dict) else f), max_len=120)
            for f in (founders_raw if isinstance(founders_raw, list) else [founders_raw])[:5]
            if (f.get("name") if isinstance(f, dict) else isinstance(f, str) and f)
        ]
        staff = org.get("numberOfEmployees")
        if isinstance(staff, dict):
            low, high = staff.get("minValue"), staff.get("maxValue")
            staff = staff.get("value") or (f"{low}-{high}" if low and high else low)

        return {
            "founders": founders,
            "numberOfEmployees": sanitize_untrusted_text(str(staff or ""), max_len=40),
            "name": sanitize_untrusted_text(str(org.get("name") or ""), max_len=200),
            "legalName": sanitize_untrusted_text(str(org.get("legalName") or ""), max_len=200),
            "url": sanitize_untrusted_text(str(org.get("url") or ""), max_len=300),
            "email": sanitize_untrusted_text(str(org.get("email") or ""), max_len=150),
            "telephone": sanitize_untrusted_text(str(org.get("telephone") or ""), max_len=64),
            "foundingDate": sanitize_untrusted_text(str(org.get("foundingDate") or ""), max_len=40),
            "description": sanitize_untrusted_text(str(org.get("description") or ""), max_len=400),
            "address": sanitize_untrusted_text(addr_str, max_len=240),
            "sameAs": same_as,
            "datePublished": sanitize_untrusted_text(str(org.get("datePublished") or ""), max_len=40),
        }
    return {}


def _extract_published_at(soup: BeautifulSoup, json_ld: dict[str, Any]) -> str | None:
    meta_selectors = (
        'meta[property="article:published_time"]',
        'meta[property="og:updated_time"]',
        'meta[name="pubdate"]',
        'meta[name="publishdate"]',
        'meta[name="date"]',
        'meta[itemprop="datePublished"]',
    )
    for sel in meta_selectors:
        el = soup.select_one(sel)
        if el and el.get("content"):
            return str(el.get("content")).strip()[:64]
    time_el = soup.select_one("time[datetime]")
    if time_el and time_el.get("datetime"):
        return str(time_el.get("datetime")).strip()[:64]
    if json_ld.get("datePublished"):
        return str(json_ld["datePublished"]).strip()[:64]
    if json_ld.get("foundingDate"):
        return str(json_ld["foundingDate"]).strip()[:64]
    return None


def extract_page_signals(url: str, final_url: str, status_code: int, html: str, provider: str = "http_crawler") -> CrawledPage:
    now_iso = datetime.now(timezone.utc).isoformat()
    if status_code in (401, 403, 429) and not html:
        return CrawledPage(
            url=url,
            final_url=final_url,
            status_code=status_code,
            title="",
            text="",
            provider=provider,
            retrieved_at=now_iso,
            page_status="BLOCKED",
            error_detail=f"HTTP {status_code} access blocked",
        )
    if status_code in (404, 410) and not html:
        return CrawledPage(
            url=url,
            final_url=final_url,
            status_code=status_code,
            title="",
            text="",
            provider=provider,
            retrieved_at=now_iso,
            page_status="NOT_FOUND",
            error_detail=f"HTTP {status_code} page not found",
        )
    if not html:
        return CrawledPage(
            url=url,
            final_url=final_url,
            status_code=status_code,
            title="",
            text="",
            provider=provider,
            retrieved_at=now_iso,
            page_status="INACCESSIBLE",
            error_detail=f"Empty or failed HTTP {status_code} response",
        )

    soup = BeautifulSoup(html or "", "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    meta_desc_el = soup.select_one('meta[name="description"], meta[property="og:description"]')
    meta_desc = sanitize_untrusted_text(str(meta_desc_el.get("content") or "") if meta_desc_el else "", max_len=400)

    json_ld_org = _extract_json_ld_org(soup)
    published_at = _extract_published_at(soup, json_ld_org)

    text_soup = BeautifulSoup(html or "", "html.parser")
    for tag in text_soup.select("script, style, noscript, nav, header, footer"):
        tag.decompose()
    extracted = text_soup.get_text(" ", strip=True)
    if len(extracted.strip()) < 150:
        try:
            extracted = trafilatura.extract(html or "", include_comments=False, include_tables=True) or extracted
        except Exception:
            pass
    clean_text = sanitize_untrusted_text(extracted, max_len=12000)

    noscript_text = " ".join(el.get_text(" ", strip=True) for el in soup.select("noscript"))
    has_spa_mount = bool(soup.select_one("#root, #app, #__next, #__nuxt, app-root"))
    script_count = len(soup.select("script"))
    is_js_only = (
        200 <= status_code < 300
        and len(clean_text.strip()) < 150
        and (
            bool(_JS_REQUIRED_RE.search(f"{noscript_text} {html[:4000]}"))
            or (has_spa_mount and script_count >= 1)
        )
    )

    is_captcha_or_blocked = status_code in (401, 403, 429) or bool(
        _CAPTCHA_BLOCK_RE.search(f"{title} {clean_text[:2000]} {html[:4000]}")
    )
    is_soft_404 = (
        not is_captcha_or_blocked
        and 200 <= status_code < 400
        and (
            bool(_SOFT_404_TITLE_RE.search(title))
            or (len(clean_text.strip()) < 1500 and bool(_SOFT_404_BODY_RE.search(clean_text)))
        )
    )

    emails = sorted(set(_EMAIL_RE.findall(html or "")))[:10]
    if json_ld_org.get("email") and "@" in json_ld_org["email"] and json_ld_org["email"] not in emails:
        emails = sorted(set([*emails, json_ld_org["email"]]))[:10]
    phone_links = [re.sub(r"^tel:", "", str(a.get("href")), flags=re.I).strip() for a in soup.select('a[href^="tel:"]')]
    phones = list(dict.fromkeys([*phone_links, *(m.strip() for m in _PHONE_RE.findall(clean_text)
        if 9 <= len(re.sub(r"\D", "", m)) <= 15 and not re.fullmatch(r"\d{4}\s*[-–]\s*\d{4}", m.strip()))]))[:8]
    if json_ld_org.get("telephone") and json_ld_org["telephone"] not in phones:
        phones = sorted(set([*phones, json_ld_org["telephone"]]))[:8]

    social_links = extract_social_links(html or "", json_ld_org.get("sameAs") or [])

    content_hash = hashlib.sha256((clean_text or html or "").encode("utf-8")).hexdigest()
    origin = urlparse(final_url)
    origin_host = origin.netloc.lower().removeprefix("www.")
    relevant_links: list[str] = []
    careers_link: str | None = None
    for link in soup.select("a[href]"):
        href = str(link.get("href") or "").strip()
        if not href or href.lower().startswith(("javascript:", "mailto:", "tel:", "#")):
            continue
        target = urlparse(urljoin(final_url, href))
        target_host = target.netloc.lower().removeprefix("www.")
        if target_host != origin_host or target.scheme != origin.scheme:
            continue
        clean_link = target._replace(fragment="", query="").geturl()
        if any(keyword in target.path.lower() for keyword in _IMPORTANT_PAGE_KEYWORDS) or (
            origin_host in ("linkedin.com", "facebook.com", "instagram.com", "x.com", "twitter.com", "youtube.com")
            and re.search(r"/(posts|status|p|reel|shorts)/", target.path)
        ):
            relevant_links.append(clean_link)
        if _CAREERS_PATH_RE.search(target.path) and (careers_link is None or len(clean_link) < len(careers_link)):
            careers_link = clean_link
    priorities = ("about", "contact", "team", "leadership", "service", "career")
    relevant_links.sort(key=lambda link: next((i for i, word in enumerate(priorities) if word in urlparse(link).path.lower()), len(priorities)))

    addresses = []
    for addr_el in soup.select("address"):
        txt = sanitize_untrusted_text(" ".join(addr_el.get_text(" ", strip=True).split()), max_len=240)
        if len(txt) >= 10:
            addresses.append(txt)
    if json_ld_org.get("address") and len(json_ld_org["address"]) >= 10:
        addresses.append(json_ld_org["address"])

    path_and_title = f"{urlparse(final_url).path} {title}".lower()
    sections_detected = [
        sec for sec, markers in _SECTION_TAGS.items()
        if any(m in path_and_title for m in markers)
    ]

    error_detail = ""
    if is_captcha_or_blocked:
        page_status = "BLOCKED"
    elif status_code in (404, 410) or is_soft_404:
        page_status = "NOT_FOUND"
        error_detail = f"HTTP {status_code} page not found or unavailable"
    elif is_js_only:
        page_status = "JS_REQUIRED"
    elif 200 <= status_code < 300:
        page_status = "ACCESSIBLE"
    else:
        page_status = "INACCESSIBLE"

    return CrawledPage(
        url=url,
        final_url=final_url,
        status_code=status_code,
        title=sanitize_untrusted_text(title, max_len=240),
        text=clean_text,
        emails=emails,
        phones=phones,
        social_links=social_links,
        job_boards=find_job_board_links(f"{final_url}\n{html}"),
        technologies=[] if is_captcha_or_blocked else find_page_technologies(soup, final_url),
        content_hash=content_hash,
        provider=provider,
        relevant_links=list(dict.fromkeys(relevant_links))[:20],
        addresses=list(dict.fromkeys(addresses))[:5],
        sections_detected=sections_detected,
        retrieved_at=now_iso,
        published_at=published_at,
        meta_description=meta_desc,
        json_ld_org=json_ld_org,
        page_status=page_status,
        is_js_only=is_js_only,
        error_detail=error_detail,
        collected_details=[] if (is_captcha_or_blocked or page_status == "NOT_FOUND") else extract_website_details(soup, final_url),
    )


def crawl_company_site(
    db: Session,
    root_url: str,
    *,
    job_id: uuid.UUID | None = None,
    max_pages: int | None = None,
    http_client: httpx.Client | None = None,
) -> list[CrawledPage]:
    """Crawl homepage and key corporate subpages with URL/content-hash deduplication and bounded concurrency."""
    settings = get_settings()
    cap = min(max_pages or settings.max_pages_per_job, settings.max_pages_per_job)
    robots_cache: dict[str, RobotFileParser | None] = {}
    root_page = fetch_page(db, root_url, job_id=job_id, http_client=http_client, robots_cache=robots_cache)
    if root_page is None:
        return []
    if not 200 <= root_page.status_code < 300 or root_page.page_status != "ACCESSIBLE":
        return [root_page]

    pages: list[CrawledPage] = [root_page]
    seen_urls = {_normalize_crawl_url(root_page.final_url or root_url), _normalize_crawl_url(root_url)}
    seen_hashes: set[str] = {root_page.content_hash} if (root_page.content_hash and len(root_page.text) > 100) else set()

    parsed_root = urlparse(root_page.final_url or root_url)
    base = f"{parsed_root.scheme}://{parsed_root.netloc}"
    candidate_paths = ["/about-us/", "/contact-us/", "/our-team/", "/services/", "/careers/", "/about", "/contact", "/team", "/portfolio", "/products", "/leadership"]

    targets: list[str] = []
    for path in (*root_page.relevant_links, *candidate_paths):
        if len(targets) >= max(0, cap - 1) + 4:
            break
        target = urljoin(base, path)
        norm_t = _normalize_crawl_url(target)
        if norm_t in seen_urls:
            continue
        seen_urls.add(norm_t)
        try:
            safe_target = validate_url_ssrf(target, resolve_dns=False)
        except SSRFError:
            continue
        if _is_allowed_by_robots(safe_target, safe_target, settings.provider_timeout_seconds, robots_cache=robots_cache):
            targets.append(safe_target)
        elif len(pages) < cap:
            pages.append(CrawledPage(url=safe_target, final_url=safe_target, status_code=0, title="", text="",
                                     page_status="ROBOTS_DISALLOWED", error_detail="The site's robots rules disallow automated collection."))

    uncached_targets: list[str] = []
    for target in targets:
        if len(pages) >= cap:
            break
        cached = provider_manager.get_cached(db, "crawl", target)
        if cached is not None:
            provider_manager.finalize_reservation(
                db, None, provider=cached.get("provider", "http_crawler"), operation="crawl", job_id=job_id, success=True, cached=True
            )
            sub = CrawledPage(**cached["page"])
            chash = sub.content_hash
            if 200 <= sub.status_code < 400 and len(sub.text) > 80 and chash not in seen_hashes:
                if chash:
                    seen_hashes.add(chash)
                pages.append(sub)
        else:
            uncached_targets.append(target)

    # Fetch uncached subpages concurrently using pure HTTP (no shared SQLAlchemy Session across threads)
    remaining_slots = max(0, cap - len(pages))
    fetch_batch = uncached_targets[:remaining_slots]
    if fetch_batch:
        fetched_results: dict[str, tuple[CrawledPage | None, int, str | None]] = {}
        max_workers = min(settings.crawler_max_concurrency, len(fetch_batch))
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = {
                pool.submit(_fetch_http_network, t, settings.provider_timeout_seconds, http_client): t
                for t in fetch_batch
            }
            for fut in as_completed(futures):
                t_url = futures[fut]
                try:
                    fetched_results[t_url] = fut.result()
                except Exception as exc:
                    fetched_results[t_url] = (None, 0, str(exc))

        for t_url in fetch_batch:
            sub, lat, err = fetched_results.get(t_url, (None, 0, "Fetch skipped"))
            if sub is not None:
                if sub.is_js_only or sub.page_status == "JS_REQUIRED":
                    # Dynamic subpages get the same renderer path as the homepage, never on access blocks.
                    rendered = fetch_page(db, t_url, job_id=job_id, http_client=http_client, robots_cache=robots_cache)
                    if rendered is not None:
                        sub = rendered
                ok = 200 <= sub.status_code < 300 and sub.page_status == "ACCESSIBLE" and bool(sub.text.strip())
                provider_manager.finalize_reservation(
                    db, None, provider="http_crawler", operation="crawl", job_id=job_id, success=ok, latency_ms=lat,
                    error=None if ok else _failure_text(sub), affect_health=False,
                )
                if ok:
                    provider_manager.put_cached(
                        db, "crawl", t_url, t_url, {"provider": "http_crawler", "page": sub.__dict__}, settings.cache_ttl_crawl_seconds, sub.status_code
                    )
                    chash = sub.content_hash
                    if len(sub.text) > 80 and len(pages) < cap and chash not in seen_hashes:
                        if chash:
                            seen_hashes.add(chash)
                        pages.append(sub)
                elif len(pages) < cap:
                    pages.append(sub)
            else:
                provider_manager.finalize_reservation(
                    db, None, provider="http_crawler", operation="crawl", job_id=job_id, success=False, latency_ms=lat, error=err, affect_health=False
                )
                if len(pages) < cap:
                    pages.append(CrawledPage(url=t_url, final_url=t_url, status_code=0, title="", text="",
                                             page_status="INACCESSIBLE", error_detail="The page request failed."))

    return pages
