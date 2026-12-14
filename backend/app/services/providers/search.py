from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

import httpx
from bs4 import BeautifulSoup
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import sanitize_untrusted_text, validate_url_ssrf
from app.db.models import ProviderUsageLog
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
    """
    Free-first web search with strict policy & credit conservation:
    1. Self-hosted SearXNG (if SEARXNG_BASE_URL set — zero external API credits)
    2. Tavily free tier (only if API key set AND TAVILY_MONTHLY_LIMIT != 0 and quota available)
    3. Direct authoritative public data fallback (GLEIF) + DuckDuckGo HTML fallback (when enabled)
    Search snippets are explicitly flagged verified=False and never treated as verified facts.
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
            return []

    # 1. Self-hosted SearXNG first when configured (zero API credit cost)
    if provider_manager.is_provider_configured("searxng"):
        res_sx = provider_manager.reserve_quota(db, "searxng", job_id=job_id, units=1)
        if res_sx is not None:
            t0 = time.perf_counter()
            try:
                hits = provider_manager.execute_with_policy(
                    "searxng",
                    lambda: _search_searxng(norm_q, settings.searxng_base_url, max_results, settings.provider_timeout_seconds),
                )
                hits = _dedupe_hits(hits, max_results)
                lat = int((time.perf_counter() - t0) * 1000)
                provider_manager.finalize_reservation(
                    db, res_sx, provider="searxng", operation="search", job_id=job_id, success=True, latency_ms=lat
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
                    db, res_sx, provider="searxng", operation="search", job_id=job_id, success=False, latency_ms=lat, error=str(exc)
                )
                logger.warning("SearXNG search failed, falling back: %s", exc)

    # 2. Tavily free tier if explicitly enabled and quota remains
    if provider_manager.is_provider_configured("tavily"):
        res = provider_manager.reserve_quota(db, "tavily", job_id=job_id, units=1)
        if res is not None:
            t0 = time.perf_counter()
            try:
                hits = provider_manager.execute_with_policy(
                    "tavily",
                    lambda: _search_tavily(norm_q, settings.tavily_api_key.strip(), max_results, settings.provider_timeout_seconds),
                )
                hits = _dedupe_hits(hits, max_results)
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
                if hits:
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
                    db, res_ddg, provider="duckduckgo", operation="search", job_id=job_id, success=False, latency_ms=lat, error=str(exc)
                )
                logger.warning("DuckDuckGo fallback search failed: %s", exc)

    # 4. Authoritative open public entity fallback (Wikidata/Wikipedia + GLEIF) when web search yields no hits
    fallback_hits: list[SearchHit] = []
    try:
        wiki_hits = _search_wikidata_and_wikipedia(norm_q, max_results, settings.provider_timeout_seconds)
        fallback_hits.extend(wiki_hits)
    except Exception as exc:
        logger.debug("Wikidata/Wikipedia public search fallback skipped/failed: %s", exc)

    if provider_manager.is_provider_configured("gleif"):
        try:
            auth_hits = provider_manager.execute_with_policy(
                "gleif",
                lambda: _search_gleif_public(norm_q, max_results, settings.provider_timeout_seconds),
            )
            fallback_hits.extend(auth_hits)
        except Exception as exc:
            logger.debug("GLEIF public search fallback skipped/failed: %s", exc)

    fallback_hits = _dedupe_hits(fallback_hits, max_results)
    if fallback_hits:
        provider_manager.put_cached(
            db,
            "search",
            f"{norm_q}:{max_results}",
            norm_q,
            {"provider": "public_fallback", "hits": [h.__dict__ for h in fallback_hits]},
            settings.cache_ttl_search_seconds,
        )
        return fallback_hits

    raise SearchUnavailable("Public search was unavailable through the configured providers")


def _search_tavily(query: str, api_key: str, max_results: int, timeout: int) -> list[SearchHit]:
    with httpx.Client(timeout=timeout, trust_env=False) as client:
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
    with httpx.Client(timeout=timeout, trust_env=False) as client:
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


def _search_gleif_public(query: str, max_results: int, timeout: int) -> list[SearchHit]:
    """Direct authoritative public GLEIF entity search fallback (no API key)."""
    # Extract clean entity name from quoted/qualified query
    clean_name = query.split('"')[1] if '"' in query else query
    clean_name = " ".join(clean_name.replace("official website", "").split())[:100].strip()
    if len(clean_name) < 2:
        return []
    with httpx.Client(timeout=min(8, timeout), trust_env=False) as client:
        resp = client.get(
            "https://api.gleif.org/api/v1/lei-records",
            params={"filter[entity.legalName]": clean_name, "page[size]": min(max_results, 5)},
        )
        if resp.status_code != 200 or len(resp.content) > 1_000_000:
            return []
        items = resp.json().get("data", [])
    hits: list[SearchHit] = []
    for rec in items[:max_results]:
        lei = rec.get("id", "")
        attrs = rec.get("attributes") or {}
        ent = attrs.get("entity") or {}
        legal_name = ((ent.get("legalName") or {}).get("name") or "").strip()
        country = ((ent.get("legalAddress") or {}).get("country") or "").strip()
        if not lei or not legal_name:
            continue
        url = f"https://search.gleif.org/#/record/{quote_plus(lei)}"
        hits.append(
            SearchHit(
                title=sanitize_untrusted_text(f"{legal_name} (LEI {lei})", max_len=240),
                url=url,
                snippet=sanitize_untrusted_text(
                    f"Authoritative GLEIF public record for {legal_name} ({country or 'unknown jurisdiction'}).",
                    max_len=800,
                ),
                provider="gleif",
                verified=False,
                is_search_snippet=False,
            )
        )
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


def _clean_entity_search_term(query: str) -> str:
    import re

    cleaned = re.sub(r"\bsite:\S+", " ", query, flags=re.IGNORECASE)
    cleaned = cleaned.replace('"', " ")
    cleaned = re.sub(
        r"\b(official website|official site|company|news|regulatory|legal|linkedin|headquarters)\b",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    return re.sub(r"\s+", " ", cleaned).strip()


def _search_wikidata_and_wikipedia(query: str, max_results: int, timeout: int) -> list[SearchHit]:
    """Query Wikidata & Wikipedia public APIs for official website (P856) and entity summary without API keys."""
    term = _clean_entity_search_term(query)
    if len(term) < 2:
        return []

    headers = {
        "User-Agent": "VE-Lead-Research/1.0 (https://virtualemployee.com)",
        "Accept": "application/json",
    }
    hits: list[SearchHit] = []
    with httpx.Client(timeout=min(max(timeout, 3), 10), follow_redirects=False, headers=headers) as client:
        sr = client.get(
            "https://www.wikidata.org/w/api.php",
            params={
                "action": "wbsearchentities",
                "search": term,
                "language": "en",
                "format": "json",
                "limit": 3,
            },
        )
        if sr.status_code != 200:
            return []
        search_items = sr.json().get("search") or []
        qids = [item.get("id") for item in search_items if item.get("id")]
        if not qids:
            return []

        er = client.get(
            "https://www.wikidata.org/w/api.php",
            params={
                "action": "wbgetentities",
                "ids": "|".join(qids[:3]),
                "props": "claims|descriptions|sitelinks|labels",
                "languages": "en",
                "format": "json",
            },
        )
        if er.status_code != 200:
            return []
        entities = er.json().get("entities") or {}

        for qid in qids[:3]:
            ent = entities.get(qid) or {}
            label = ((ent.get("labels") or {}).get("en") or {}).get("value") or term
            desc = ((ent.get("descriptions") or {}).get("en") or {}).get("value") or ""
            claims = ent.get("claims") or {}

            # P856 = official website
            for claim in claims.get("P856") or []:
                val = ((claim.get("mainsnak") or {}).get("datavalue") or {}).get("value")
                if isinstance(val, str) and val.startswith(("http://", "https://")):
                    hits.append(
                        SearchHit(
                            title=sanitize_untrusted_text(f"{label} — Official Website", max_len=240),
                            url=_normalize_hit_url(val),
                            snippet=sanitize_untrusted_text(
                                desc or f"Official website recorded in Wikidata for {label}.",
                                max_len=800,
                            ),
                            provider="wikidata",
                            verified=False,
                            is_search_snippet=True,
                        )
                    )
                    break

            enwiki = ((ent.get("sitelinks") or {}).get("enwiki") or {}).get("title")
            if enwiki:
                wiki_url = f"https://en.wikipedia.org/wiki/{quote_plus(enwiki.replace(' ', '_'))}"
                hits.append(
                    SearchHit(
                        title=sanitize_untrusted_text(f"{label} — Wikipedia", max_len=240),
                        url=wiki_url,
                        snippet=sanitize_untrusted_text(
                            desc or f"Wikipedia article for {label}.",
                            max_len=800,
                        ),
                        provider="wikipedia",
                        verified=False,
                        is_search_snippet=True,
                    )
                )

            if len(hits) >= max_results:
                break

    return hits[:max_results]
