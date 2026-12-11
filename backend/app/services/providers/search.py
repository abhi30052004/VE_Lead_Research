from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import httpx
from bs4 import BeautifulSoup
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import sanitize_untrusted_text, validate_url_ssrf
from app.services.providers.manager import provider_manager

logger = get_logger(__name__)


class SearchUnavailable(RuntimeError):
    """No search provider returned a usable response."""


@dataclass
class SearchHit:
    title: str
    url: str
    snippet: str
    provider: str
    published_at: str | None = None


def search_web_public(
    db: Session,
    query: str,
    *,
    job_id: uuid.UUID | None = None,
    max_results: int = 5,
) -> list[SearchHit]:
    """
    Free-first web search with fallback:
    1. Tavily (only if API key set AND TAVILY_MONTHLY_LIMIT != 0 and quota available)
    2. SearXNG (if SEARXNG_BASE_URL set)
    3. DuckDuckGo HTML public search (no-key free fallback)
    """
    settings = get_settings()
    norm_q = " ".join(query.strip().split())
    if not norm_q:
        return []

    # Check cache first
    cached = provider_manager.get_cached(db, "search", f"{norm_q}:{max_results}")
    if cached is not None:
        provider_manager.finalize_reservation(
            db, None, provider=cached.get("provider", "cache"), operation="search", job_id=job_id, success=True, cached=True
        )
        return [SearchHit(**item) for item in cached.get("hits", [])]

    # 1. Try Tavily if enabled and quota available
    if provider_manager.is_provider_configured("tavily"):
        res = provider_manager.reserve_quota(db, "tavily", job_id=job_id, units=1)
        if res is not None:
            t0 = time.perf_counter()
            try:
                hits = _search_tavily(norm_q, settings.tavily_api_key.strip(), max_results, settings.provider_timeout_seconds)
                lat = int((time.perf_counter() - t0) * 1000)
                provider_manager.finalize_reservation(
                    db, res, provider="tavily", operation="search", job_id=job_id, success=True, latency_ms=lat
                )
                provider_manager.put_cached(
                    db,
                    "search",
                    f"{norm_q}:{max_results}",
                    norm_q,
                    {"provider": "tavily", "hits": [h.__dict__ for h in hits]},
                    settings.cache_ttl_search_seconds,
                )
                return hits
            except Exception as exc:
                lat = int((time.perf_counter() - t0) * 1000)
                provider_manager.finalize_reservation(
                    db, res, provider="tavily", operation="search", job_id=job_id, success=False, latency_ms=lat, error=str(exc)
                )
                logger.warning("Tavily search failed, falling back: %s", exc)

    # 2. Try SearXNG if configured
    if provider_manager.is_provider_configured("searxng"):
        t0 = time.perf_counter()
        try:
            hits = _search_searxng(norm_q, settings.searxng_base_url, max_results, settings.provider_timeout_seconds)
            lat = int((time.perf_counter() - t0) * 1000)
            provider_manager.finalize_reservation(
                db, None, provider="searxng", operation="search", job_id=job_id, success=True, latency_ms=lat
            )
            provider_manager.put_cached(
                db,
                "search",
                f"{norm_q}:{max_results}",
                norm_q,
                {"provider": "searxng", "hits": [h.__dict__ for h in hits]},
                settings.cache_ttl_search_seconds,
            )
            return hits
        except Exception as exc:
            lat = int((time.perf_counter() - t0) * 1000)
            provider_manager.finalize_reservation(
                db, None, provider="searxng", operation="search", job_id=job_id, success=False, latency_ms=lat, error=str(exc)
            )
            logger.warning("SearXNG search failed, falling back to DuckDuckGo: %s", exc)

    # 3. Free no-key fallback: DuckDuckGo HTML
    t0 = time.perf_counter()
    try:
        hits = _search_duckduckgo_html(norm_q, max_results, settings.provider_timeout_seconds)
        lat = int((time.perf_counter() - t0) * 1000)
        provider_manager.finalize_reservation(
            db, None, provider="duckduckgo", operation="search", job_id=job_id, success=True, latency_ms=lat
        )
        provider_manager.put_cached(
            db,
            "search",
            f"{norm_q}:{max_results}",
            norm_q,
            {"provider": "duckduckgo", "hits": [h.__dict__ for h in hits]},
            settings.cache_ttl_search_seconds,
        )
        return hits
    except Exception as exc:
        lat = int((time.perf_counter() - t0) * 1000)
        provider_manager.finalize_reservation(
            db, None, provider="duckduckgo", operation="search", job_id=job_id, success=False, latency_ms=lat, error=str(exc)
        )
        logger.warning("DuckDuckGo fallback search failed: %s", exc)
        raise SearchUnavailable("Public search was unavailable through the configured providers") from exc


def _search_tavily(query: str, api_key: str, max_results: int, timeout: int) -> list[SearchHit]:
    with httpx.Client(timeout=timeout) as client:
        resp = client.post(
            "https://api.tavily.com/search",
            json={
                "api_key": api_key.strip(),
                "query": query,
                "max_results": max_results,
                "search_depth": "basic",
            },
        )
        resp.raise_for_status()
        data = resp.json()
    hits: list[SearchHit] = []
    for item in data.get("results", [])[:max_results]:
        url = item.get("url", "")
        try:
            validate_url_ssrf(url, resolve_dns=False)
        except Exception:
            continue
        hits.append(
            SearchHit(
                title=sanitize_untrusted_text(item.get("title", ""), max_len=240),
                url=url,
                snippet=sanitize_untrusted_text(item.get("content", ""), max_len=800),
                provider="tavily",
                published_at=item.get("published_date"),
            )
        )
    return hits


def _search_searxng(query: str, base_url: str, max_results: int, timeout: int) -> list[SearchHit]:
    target = f"{base_url.rstrip('/')}/search"
    with httpx.Client(timeout=timeout) as client:
        resp = client.get(target, params={"q": query, "format": "json"})
        resp.raise_for_status()
        data = resp.json()
    hits: list[SearchHit] = []
    for item in data.get("results", [])[:max_results]:
        url = item.get("url", "")
        try:
            validate_url_ssrf(url, resolve_dns=False)
        except Exception:
            continue
        hits.append(
            SearchHit(
                title=sanitize_untrusted_text(item.get("title", ""), max_len=240),
                url=url,
                snippet=sanitize_untrusted_text(item.get("content", ""), max_len=800),
                provider="searxng",
                published_at=item.get("publishedDate"),
            )
        )
    return hits


def _search_duckduckgo_html(query: str, max_results: int, timeout: int) -> list[SearchHit]:
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    }
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        resp = client.get("https://html.duckduckgo.com/html/", params={"q": query}, headers=headers)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        if not soup.select_one(".result, .no-results") or soup.select_one("#challenge-form, #anomaly-modal"):
            raise SearchUnavailable("DuckDuckGo did not return a public results page")

    hits: list[SearchHit] = []
    for block in soup.select(".result"):
        link = block.select_one("a.result__a")
        if not link:
            continue
        raw_href = link.get("href", "")
        url = _unwrap_ddg_url(str(raw_href))
        try:
            validate_url_ssrf(url, resolve_dns=False)
        except Exception:
            continue
        snippet_el = block.select_one(".result__snippet")
        hits.append(
            SearchHit(
                title=sanitize_untrusted_text(link.get_text(" ", strip=True), max_len=240),
                url=url,
                snippet=sanitize_untrusted_text(snippet_el.get_text(" ", strip=True) if snippet_el else "", max_len=800),
                provider="duckduckgo",
            )
        )
        if len(hits) >= max_results:
            break
    return hits


def _unwrap_ddg_url(href: str) -> str:
    if href.startswith("//"):
        href = "https:" + href
    parsed = urlparse(href)
    if "duckduckgo.com" in parsed.netloc and parsed.path.startswith("/l/"):
        qs = parse_qs(parsed.query)
        uddg = qs.get("uddg", [])
        if uddg:
            return unquote(uddg[0])
    return href
