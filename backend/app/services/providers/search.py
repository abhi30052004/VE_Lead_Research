from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import httpx
from bs4 import BeautifulSoup
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import sanitize_untrusted_text, validate_url_ssrf
from app.db.models import ProviderUsageLog
from app.services.providers.manager import provider_manager
from app.services.providers.source_roles import permitted_search_hit

logger = get_logger(__name__)


class SearchUnavailable(RuntimeError):
    """No search provider returned a usable response."""


class SearchBudgetExceeded(SearchUnavailable):
    """Per-job search budget was exhausted before issuing the query."""


@dataclass
class SearchHit:
    title: str
    url: str
    snippet: str
    provider: str
    published_at: str | None = None
    verified: bool = False
    is_search_snippet: bool = True


def _normalize_hit_url(url: str) -> str:
    parsed = urlparse((url or "").strip())
    host = (parsed.hostname or "").lower().removeprefix("www.")
    path = parsed.path.rstrip("/") or "/"
    return f"{parsed.scheme.lower()}://{host}{path}"


def _dedupe_hits(hits: list[SearchHit], max_results: int) -> list[SearchHit]:
    seen: set[str] = set()
    out: list[SearchHit] = []
    for hit in hits:
        if not permitted_search_hit(hit.url, hit.provider):
            continue
        key = _normalize_hit_url(hit.url)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(hit)
        if len(out) >= max_results:
            break
    return out


def search_web_public(
    db: Session,
    query: str,
    *,
    job_id: uuid.UUID | None = None,
    max_results: int = 5,
) -> list[SearchHit]:
    """Quota-controlled public search. Registry records are never web search results."""
    settings = get_settings()
    norm_q = " ".join(query.strip().split())
    if not norm_q:
        return []

    # Check cache first
    cached = provider_manager.get_cached(db, "search", f"v2:{norm_q}:{max_results}")
    if cached is not None and cached.get("provider") in ("tavily", "serper", "duckduckgo"):
        provider_manager.finalize_reservation(
            db, None, provider=cached.get("provider", "cache"), operation="search", job_id=job_id, success=True, cached=True
        )
        return _dedupe_hits([SearchHit(**item) for item in cached.get("hits", [])], max_results)

    if job_id is not None and settings.max_search_calls_per_job > 0:
        used_calls = int(
            db.scalar(
                select(func.count(ProviderUsageLog.id)).where(
                    ProviderUsageLog.job_id == job_id,
                    ProviderUsageLog.operation == "search",
                    ProviderUsageLog.cached.is_(False),
                )
            )
            or 0
        )
        if used_calls >= settings.max_search_calls_per_job:
            logger.info("Search budget (%d) reached for job %s", settings.max_search_calls_per_job, job_id)
            raise SearchBudgetExceeded(f"Per-job search budget ({settings.max_search_calls_per_job}) reached")

    # 2. Tavily free tier if explicitly enabled and quota remains
    tavily_ready = provider_manager.is_provider_configured("tavily")
    tavily_verified = tavily_ready and _verify_tavily_cached(settings.tavily_api_key, settings.provider_timeout_seconds)
    if tavily_ready and not tavily_verified:
        reason = provider_manager.get_fallback_reason("tavily") or "Tavily free-only account verification failed"
        provider_manager.finalize_reservation(db, None, provider="tavily", operation="search_gate", job_id=job_id,
                                             success=False, error=reason, affect_health=False)
    if tavily_verified:
        res = provider_manager.reserve_quota(db, "tavily", job_id=job_id, units=1)
        if res is not None:
            t0 = time.perf_counter()
            try:
                hits = provider_manager.execute_with_policy(
                    "tavily",
                    lambda: _search_tavily(norm_q, settings.tavily_api_key.strip(), max_results, settings.provider_timeout_seconds),
                    max_retries=0,  # Never repeat a potentially billed POST after an ambiguous failure.
                )
                hits = _dedupe_hits(hits, max_results)
                lat = int((time.perf_counter() - t0) * 1000)
                provider_manager.finalize_reservation(
                    db, res, provider="tavily", operation="search", job_id=job_id, success=True, latency_ms=lat
                )
                provider_manager.put_cached(
                    db,
                    "search",
                    f"v2:{norm_q}:{max_results}",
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

        else:
            reason = provider_manager.get_fallback_reason("tavily") or "Tavily local quota reservation unavailable"
            logger.warning("Tavily search skipped: %s", reason)
            provider_manager.finalize_reservation(db, None, provider="tavily", operation="search_gate", job_id=job_id,
                                                 success=False, error=reason, affect_health=False)

    # 2b. Optional Google Search via Serper API when configured
    if provider_manager.is_provider_configured("serper"):
        res = provider_manager.reserve_quota(db, "serper", job_id=job_id, units=1)
        if res is not None:
            t0 = time.perf_counter()
            try:
                hits = provider_manager.execute_with_policy(
                    "serper",
                    lambda: _search_serper(norm_q, settings.serper_api_key.strip(), max_results, settings.provider_timeout_seconds),
                    max_retries=0,
                )
                hits = _dedupe_hits(hits, max_results)
                lat = int((time.perf_counter() - t0) * 1000)
                provider_manager.finalize_reservation(
                    db, res, provider="serper", operation="search", job_id=job_id, success=True, latency_ms=lat
                )
                provider_manager.put_cached(
                    db,
                    "search",
                    f"v2:{norm_q}:{max_results}",
                    norm_q,
                    {"provider": "serper", "hits": [h.__dict__ for h in hits]},
                    settings.cache_ttl_search_seconds,
                )
                return hits
            except Exception as exc:
                lat = int((time.perf_counter() - t0) * 1000)
                provider_manager.finalize_reservation(
                    db, res, provider="serper", operation="search", job_id=job_id, success=False, latency_ms=lat, error=str(exc)
                )
                logger.warning("Serper search failed, falling back: %s", exc)

    # 3. Free no-key fallback: DuckDuckGo HTML (when automated commercial fallback is enabled)
    if provider_manager.is_provider_configured("duckduckgo"):
        res_ddg = provider_manager.reserve_quota(db, "duckduckgo", job_id=job_id, units=1)
        if res_ddg is not None:
            t0 = time.perf_counter()
            try:
                hits = provider_manager.execute_with_policy(
                    "duckduckgo",
                    lambda: _search_duckduckgo_html(norm_q, max_results, settings.provider_timeout_seconds),
                )
                hits = _dedupe_hits(hits, max_results)
                lat = int((time.perf_counter() - t0) * 1000)
                provider_manager.finalize_reservation(
                    db, res_ddg, provider="duckduckgo", operation="search", job_id=job_id, success=True, latency_ms=lat
                )
                if hits:  # a genuine zero-result answer is returned below but never cached
                    provider_manager.put_cached(
                        db,
                        "search",
                        f"v2:{norm_q}:{max_results}",
                        norm_q,
                        {"provider": "duckduckgo", "hits": [h.__dict__ for h in hits]},
                        settings.cache_ttl_search_seconds,
                    )
                return hits
            except Exception as exc:
                lat = int((time.perf_counter() - t0) * 1000)
                provider_manager.finalize_reservation(
                    db, res_ddg, provider="duckduckgo", operation="search", job_id=job_id, success=False, latency_ms=lat, error=str(exc)
                )
                logger.warning("DuckDuckGo fallback search failed: %s", exc)

    # Registry and knowledge-base records are never returned as web search hits; Wikidata/GLEIF are
    # used by entity resolution and A2, where identity and ownership are checked.
    raise SearchUnavailable("Public search was unavailable through the configured providers")


_SITE_OP_RE = re.compile(r"\bsite:([^\s()]+)", re.I)


def _prepare_tavily_query(query: str) -> tuple[str, list[str]]:
    """Extract `site:` filters into Tavily `include_domains` and return a clean query string."""
    include_domains: list[str] = []
    for match in _SITE_OP_RE.finditer(query):
        dom = match.group(1).strip().lower().removeprefix("www.").split("/", 1)[0]
        if dom and dom not in include_domains:
            include_domains.append(dom)
    cleaned = _SITE_OP_RE.sub(" ", query)
    cleaned = re.sub(r"[()]", " ", cleaned)
    cleaned = re.sub(r"\bOR\b", " ", cleaned)
    cleaned = " ".join(cleaned.split())
    return (cleaned or query, include_domains)


def _search_tavily(query: str, api_key: str, max_results: int, timeout: int) -> list[SearchHit]:
    clean_query, include_domains = _prepare_tavily_query(query)
    payload: dict[str, Any] = {
        "api_key": api_key.strip(),
        "query": clean_query,
        "max_results": max_results,
        "search_depth": "basic",
        "auto_parameters": False,
        "include_answer": False,
        "include_usage": True,
    }
    if include_domains:
        payload["include_domains"] = include_domains
    with httpx.Client(timeout=timeout, trust_env=False) as client:
        resp = client.post("https://api.tavily.com/search", json=payload)
        if resp.status_code == 429:
            time.sleep(1.0)
            resp = client.post("https://api.tavily.com/search", json=payload)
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


def _search_serper(query: str, api_key: str, max_results: int, timeout: int) -> list[SearchHit]:
    with httpx.Client(timeout=timeout, trust_env=False) as client:
        resp = client.post(
            "https://google.serper.dev/search",
            headers={"X-API-KEY": api_key.strip(), "Content-Type": "application/json"},
            json={"q": query, "num": max_results},
        )
        resp.raise_for_status()
        data = resp.json()
    hits: list[SearchHit] = []
    for item in data.get("organic", [])[:max_results]:
        url = item.get("link", "")
        try:
            validate_url_ssrf(url, resolve_dns=False)
        except Exception:
            continue
        hits.append(
            SearchHit(
                title=sanitize_untrusted_text(item.get("title", ""), max_len=240),
                url=url,
                snippet=sanitize_untrusted_text(item.get("snippet", ""), max_len=800),
                provider="serper",
                published_at=item.get("date"),
            )
        )
    return hits


def _search_duckduckgo_html(query: str, max_results: int, timeout: int) -> list[SearchHit]:
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    }

    def _validate_redirect(resp: httpx.Response) -> None:
        if resp.is_redirect and "location" in resp.headers:
            validate_url_ssrf(str(resp.url.join(resp.headers["location"])), resolve_dns=True)

    with httpx.Client(
        timeout=timeout,
        follow_redirects=True,
        max_redirects=4,
        trust_env=False,
        event_hooks={"response": [_validate_redirect]},
    ) as client:
        resp = client.get("https://html.duckduckgo.com/html/", params={"q": query}, headers=headers)
        resp.raise_for_status()
        if len(resp.content) > 2_000_000:
            raise SearchUnavailable("DuckDuckGo response exceeded size limit")
        soup = BeautifulSoup(resp.text, "html.parser")
        if not soup.select_one(".result, .no-results") or soup.select_one("#challenge-form, #anomaly-modal"):
            raise SearchUnavailable("DuckDuckGo did not return a public results page")
        if not soup.select_one(".no-results, .result a.result__a"):
            # Result blocks we cannot parse mean a layout change, not "no results".
            raise SearchUnavailable("DuckDuckGo results page could not be parsed")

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


_TAVILY_ACCOUNT_CACHE: dict[tuple[str, bool], tuple[float, bool]] = {}


def _verify_tavily_cached(api_key: str, timeout: int = 10) -> bool:
    """Cache successful Tavily free-account checks for 5 minutes to avoid /usage 429 rate limits."""
    cache_key = (api_key.strip(), bool(get_settings().tavily_paygo_disabled_confirmed))
    now = time.monotonic()
    cached = _TAVILY_ACCOUNT_CACHE.get(cache_key)
    if cached is not None:
        expires_at, ok = cached
        if now < expires_at:
            return ok
    ok = verify_tavily_free_account(api_key, timeout)
    _TAVILY_ACCOUNT_CACHE[cache_key] = (now + (300.0 if ok else 30.0), ok)
    return ok


def verify_tavily_free_account(api_key: str, timeout: int = 10) -> bool:
    """Fail closed unless the actual account has free credits and no paid overage."""
    try:
        with httpx.Client(timeout=min(timeout, 10), trust_env=False) as client:
            response = client.get("https://api.tavily.com/usage", headers={"Authorization": f"Bearer {api_key.strip()}"})
            response.raise_for_status()
            data = response.json()
        account, key = data.get("account", {}), data.get("key", {})
        free = str(account.get("current_plan", "")).lower() in ("researcher", "free")
        remaining = int(account["plan_limit"]) - int(account["plan_usage"])
        key_limit = key.get("limit")
        key_available = key_limit is None or int(key_limit) > int(key.get("usage", 0))
        overage_disabled = account.get("paygo_limit") == 0 or (
            "paygo_limit" in account and account["paygo_limit"] is None
            and get_settings().tavily_paygo_disabled_confirmed
        )
        reason = (
            "Tavily free-only policy: account plan is not a verified free plan" if not free else
            "Tavily free-only policy: disabled paid overage could not be verified" if not overage_disabled or account.get("paygo_usage") != 0 else
            "Tavily account quota exhausted" if remaining <= 0 else
            "Tavily API key quota exhausted" if not key_available else None
        )
        if reason:
            provider_manager.record_fallback_reason("tavily", reason)
            logger.warning("Tavily search skipped: %s", reason)
        return reason is None
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        provider_manager.record_fallback_reason("tavily", "Free account allowance or disabled paid overage could not be verified")
        return False
