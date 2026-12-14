from __future__ import annotations

"""
Standalone provider & Microsoft Corporation pipeline diagnostic script.

Probes Neon execution records for Microsoft Corporation and independently tests
every configured/expected provider without swallowing exceptions or printing secrets.

Usage:
    cd backend
    .\\.venv\\Scripts\\python.exe scripts\\diagnose_providers.py
"""

import importlib
import json
import sys
import time
import urllib.parse
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import httpx

# Ensure `app` package is importable regardless of working directory
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import func, select  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.logging import mask_secrets  # noqa: E402
from app.db.models import (  # noqa: E402
    AgentRun,
    Company,
    EntityCandidateRecord,
    Evidence,
    ProviderHealth,
    ProviderUsageLog,
    ResearchJob,
)
from app.db.session import SessionLocal  # noqa: E402
from app.services.providers.crawl import _is_allowed_by_robots, _safe_fetch_with_redirects, extract_page_signals  # noqa: E402
from app.services.providers.domain import inspect_domain_network  # noqa: E402
from app.services.providers.manager import PROVIDER_REGISTRY, provider_manager  # noqa: E402
from app.services.providers.search import _unwrap_ddg_url  # noqa: E402

DIAG_COMPANY = "Microsoft Corporation"
DIAG_DOMAIN = "microsoft.com"
DIAG_URL = "https://www.microsoft.com"
DIAG_CIK = "0000789019"

ALLOWED_STATUSES = {
    "DISABLED",
    "MISSING_CONFIGURATION",
    "QUOTA_EXHAUSTED",
    "NETWORK_ERROR",
    "ACCESS_DENIED",
    "RATE_LIMITED",
    "EMPTY_RESULT",
    "PARSE_ERROR",
    "SUCCESS",
}


@dataclass
class ProviderDiagResult:
    provider: str
    intended_category: str
    status: str
    enabled_in_policy: bool
    config_present: bool
    quota_status: str
    request_attempted: str
    sanitized_endpoint: str
    http_status: int | None = None
    response_time_ms: int | None = None
    result_count: int = 0
    extracted_fields: dict[str, Any] = field(default_factory=dict)
    parsing_success: bool | None = None
    error_type: str | None = None
    fallback_reason: str | None = None
    useful_for_category: bool = False
    notes: str = ""


def _sanitize_url(url: str) -> str:
    try:
        p = urllib.parse.urlparse(url.strip())
        return f"{p.scheme}://{p.netloc}{p.path}" if p.scheme and p.netloc else mask_secrets(url)
    except Exception:
        return "<invalid-url>"


def _classify_http_error(exc: Exception, http_status: int | None = None) -> tuple[str, str, str]:
    code = http_status
    if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None:
        code = exc.response.status_code
    err_name = type(exc).__name__
    msg = mask_secrets(str(exc))
    if code == 429:
        return "RATE_LIMITED", err_name, msg
    if code in (401, 403):
        return "ACCESS_DENIED", err_name, msg
    if isinstance(exc, (httpx.TimeoutException, httpx.TransportError, OSError)):
        return "NETWORK_ERROR", err_name, msg
    return "PARSE_ERROR" if isinstance(exc, (json.JSONDecodeError, ValueError)) else "NETWORK_ERROR", err_name, msg


def inspect_neon_state() -> dict[str, Any]:
    """Query Neon for provider quotas/health and Microsoft Corporation execution history without exposing secrets."""
    report: dict[str, Any] = {
        "neon_connected": False,
        "error": None,
        "provider_usage_month": {},
        "provider_health": [],
        "microsoft_runs": [],
    }
    try:
        with SessionLocal() as db:
            db.execute(select(1))
            report["neon_connected"] = True

            for prov in PROVIDER_REGISTRY:
                report["provider_usage_month"][prov] = {
                    "monthly_used": provider_manager.monthly_used(db, prov),
                    "daily_used": provider_manager.daily_used(db, prov),
                    "monthly_limit": provider_manager.get_monthly_limit(prov),
                    "daily_limit": provider_manager.get_daily_limit(prov),
                    "cache_hits_month": provider_manager.monthly_cache_hits(db, prov),
                }

            health_rows = list(db.scalars(select(ProviderHealth).order_by(ProviderHealth.provider)).all())
            report["provider_health"] = [
                {
                    "provider": h.provider,
                    "status": h.status,
                    "detail": mask_secrets(h.detail),
                    "latency_ms": h.latency_ms,
                    "checked_at": h.checked_at.isoformat() if h.checked_at else None,
                }
                for h in health_rows
            ]

            ms_companies = list(
                db.scalars(select(Company).where(Company.name.ilike("%microsoft%")).limit(5)).all()
            )
            for comp in ms_companies:
                jobs = list(
                    db.scalars(
                        select(ResearchJob)
                        .where(ResearchJob.company_id == comp.id)
                        .order_by(ResearchJob.created_at.desc())
                        .limit(5)
                    ).all()
                )
                comp_entry: dict[str, Any] = {
                    "company_id": str(comp.id),
                    "name": comp.name,
                    "domain": comp.domain,
                    "country": comp.country,
                    "jobs": [],
                }
                for job in jobs:
                    runs = list(
                        db.scalars(
                            select(AgentRun)
                            .where(AgentRun.job_id == job.id)
                            .order_by(AgentRun.created_at.asc())
                        ).all()
                    )
                    ev_counts = db.execute(
                        select(Evidence.source_type, Evidence.verification_status, func.count(Evidence.id))
                        .where(Evidence.job_id == job.id)
                        .group_by(Evidence.source_type, Evidence.verification_status)
                    ).all()
                    cands = list(
                        db.scalars(
                            select(EntityCandidateRecord).where(EntityCandidateRecord.job_id == job.id)
                        ).all()
                    )
                    usage_rows = list(
                        db.scalars(
                            select(ProviderUsageLog).where(ProviderUsageLog.job_id == job.id)
                        ).all()
                    )
                    comp_entry["jobs"].append(
                        {
                            "job_id": str(job.id),
                            "status": job.status,
                            "current_stage": job.current_stage,
                            "error_message": mask_secrets(job.error_message or ""),
                            "created_at": job.created_at.isoformat(),
                            "partial_keys": sorted((job.partial_results or {}).keys()),
                            "agent_runs": [
                                {
                                    "agent": r.agent,
                                    "status": r.status,
                                    "provider": r.provider,
                                    "model": r.model,
                                    "error": mask_secrets(r.error or ""),
                                    "latency_ms": r.latency_ms,
                                }
                                for r in runs
                            ],
                            "evidence_breakdown": [
                                {"source_type": st, "verification_status": vs, "count": int(cnt)}
                                for st, vs, cnt in ev_counts
                            ],
                            "entity_candidates": [
                                {
                                    "name": c.candidate_name,
                                    "domain": c.registered_domain or c.domain,
                                    "score": c.evidence_score,
                                    "selected": c.is_selected,
                                    "status": c.resolution_status,
                                    "source": c.source,
                                }
                                for c in cands
                            ],
                            "provider_calls": [
                                {
                                    "provider": u.provider,
                                    "operation": u.operation,
                                    "success": u.success,
                                    "cached": u.cached,
                                    "error": mask_secrets(u.error or ""),
                                }
                                for u in usage_rows
                            ],
                        }
                    )
                report["microsoft_runs"].append(comp_entry)
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {mask_secrets(str(exc))}"
    return report


def _quota_label(provider: str, neon_usage: dict[str, Any]) -> str:
    u = neon_usage.get(provider)
    m_lim = provider_manager.get_monthly_limit(provider)
    d_lim = provider_manager.get_daily_limit(provider)
    if m_lim == 0 or d_lim == 0:
        return f"disabled_by_limit_0 (monthly={m_lim}, daily={d_lim})"
    if not u:
        return "unknown_neon_unavailable"
    m_used = u["monthly_used"]
    d_used = u["daily_used"]
    if (m_lim > 0 and m_used >= m_lim) or (d_lim > 0 and d_used >= d_lim):
        return f"exhausted (month={m_used}/{m_lim}, day={d_used}/{d_lim})"
    return f"available (month={m_used}/{m_lim}, day={d_used}/{d_lim})"


def diag_tavily(neon_usage: dict[str, Any]) -> ProviderDiagResult:
    s = get_settings()
    allowed, reason = provider_manager.is_provider_allowed("tavily")
    has_key = bool(s.tavily_api_key.strip())
    q_stat = _quota_label("tavily", neon_usage)
    if not has_key:
        return ProviderDiagResult(
            provider="tavily",
            intended_category="web_search",
            status="MISSING_CONFIGURATION",
            enabled_in_policy=allowed,
            config_present=False,
            quota_status=q_stat,
            request_attempted="skipped (TAVILY_API_KEY missing)",
            sanitized_endpoint="https://api.tavily.com/search",
            fallback_reason="No API key",
        )
    if not allowed or s.tavily_monthly_limit == 0 or s.tavily_daily_limit == 0:
        # Read-only /usage check does NOT spend search credits and verifies key status cleanly
        return ProviderDiagResult(
            provider="tavily",
            intended_category="web_search",
            status="DISABLED",
            enabled_in_policy=False,
            config_present=True,
            quota_status=q_stat,
            request_attempted="skipped (TAVILY_MONTHLY_LIMIT=0 disables Tavily per strict free-only policy)",
            sanitized_endpoint="https://api.tavily.com/search",
            fallback_reason=reason or "TAVILY_MONTHLY_LIMIT=0",
            notes="API key IS present in .env, but TAVILY_MONTHLY_LIMIT=0 disables Tavily completely.",
        )
    if "exhausted" in q_stat:
        return ProviderDiagResult(
            provider="tavily",
            intended_category="web_search",
            status="QUOTA_EXHAUSTED",
            enabled_in_policy=True,
            config_present=True,
            quota_status=q_stat,
            request_attempted="skipped (quota exhausted)",
            sanitized_endpoint="https://api.tavily.com/search",
            fallback_reason="Quota exhausted",
        )
    t0 = time.perf_counter()
    try:
        with httpx.Client(timeout=s.provider_timeout_seconds, trust_env=False) as client:
            r = client.post(
                "https://api.tavily.com/search",
                json={"api_key": s.tavily_api_key.strip(), "query": f'"{DIAG_COMPANY}" official website', "max_results": 5, "search_depth": "basic"},
            )
            lat = int((time.perf_counter() - t0) * 1000)
            r.raise_for_status()
            data = r.json()
        results = data.get("results") or []
        urls = [str(it.get("url") or "") for it in results[:5]]
        has_ms = any("microsoft.com" in u.lower() for u in urls)
        return ProviderDiagResult(
            provider="tavily",
            intended_category="web_search",
            status="SUCCESS" if results else "EMPTY_RESULT",
            enabled_in_policy=True,
            config_present=True,
            quota_status=q_stat,
            request_attempted=f'POST /search query="{DIAG_COMPANY}" official website',
            sanitized_endpoint="https://api.tavily.com/search",
            http_status=r.status_code,
            response_time_ms=lat,
            result_count=len(results),
            extracted_fields={"urls": urls, "discovered_microsoft_com": has_ms},
            parsing_success=True,
            useful_for_category=has_ms,
        )
    except Exception as exc:
        lat = int((time.perf_counter() - t0) * 1000)
        st, et, ed = _classify_http_error(exc)
        return ProviderDiagResult(
            provider="tavily",
            intended_category="web_search",
            status=st,
            enabled_in_policy=True,
            config_present=True,
            quota_status=q_stat,
            request_attempted="POST /search",
            sanitized_endpoint="https://api.tavily.com/search",
            http_status=exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None,
            response_time_ms=lat,
            parsing_success=False,
            error_type=et,
            fallback_reason=ed,
        )


def diag_searxng(neon_usage: dict[str, Any]) -> ProviderDiagResult:
    s = get_settings()
    base = s.searxng_base_url.strip()
    if not base:
        return ProviderDiagResult(
            provider="searxng",
            intended_category="web_search",
            status="MISSING_CONFIGURATION",
            enabled_in_policy=True,
            config_present=False,
            quota_status=_quota_label("searxng", neon_usage),
            request_attempted="skipped (SEARXNG_BASE_URL not configured)",
            sanitized_endpoint="<unset: SEARXNG_BASE_URL>",
            fallback_reason="SEARXNG_BASE_URL empty",
        )
    endpoint = f"{base.rstrip('/')}/search"
    t0 = time.perf_counter()
    try:
        with httpx.Client(timeout=s.provider_timeout_seconds, trust_env=False) as client:
            r = client.get(endpoint, params={"q": f'"{DIAG_COMPANY}" official website', "format": "json"})
            lat = int((time.perf_counter() - t0) * 1000)
            r.raise_for_status()
            data = r.json()
        results = data.get("results") or []
        urls = [str(it.get("url") or "") for it in results[:5]]
        has_ms = any("microsoft.com" in u.lower() for u in urls)
        return ProviderDiagResult(
            provider="searxng",
            intended_category="web_search",
            status="SUCCESS" if results else "EMPTY_RESULT",
            enabled_in_policy=True,
            config_present=True,
            quota_status=_quota_label("searxng", neon_usage),
            request_attempted=f'GET /search?q="{DIAG_COMPANY}"&format=json',
            sanitized_endpoint=_sanitize_url(endpoint),
            http_status=r.status_code,
            response_time_ms=lat,
            result_count=len(results),
            extracted_fields={"urls": urls, "discovered_microsoft_com": has_ms},
            parsing_success=True,
            useful_for_category=has_ms,
        )
    except Exception as exc:
        lat = int((time.perf_counter() - t0) * 1000)
        st, et, ed = _classify_http_error(exc)
        return ProviderDiagResult(
            provider="searxng",
            intended_category="web_search",
            status=st,
            enabled_in_policy=True,
            config_present=True,
            quota_status=_quota_label("searxng", neon_usage),
            request_attempted="GET /search",
            sanitized_endpoint=_sanitize_url(endpoint),
            http_status=exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None,
            response_time_ms=lat,
            parsing_success=False,
            error_type=et,
            fallback_reason=ed,
        )


def diag_duckduckgo(neon_usage: dict[str, Any]) -> ProviderDiagResult:
    from bs4 import BeautifulSoup

    s = get_settings()
    if not s.enable_duckduckgo_fallback:
        return ProviderDiagResult(
            provider="duckduckgo",
            intended_category="web_search",
            status="DISABLED",
            enabled_in_policy=False,
            config_present=False,
            quota_status=_quota_label("duckduckgo", neon_usage),
            request_attempted="skipped (ENABLE_DUCKDUCKGO_FALLBACK=false)",
            sanitized_endpoint="https://html.duckduckgo.com/html/",
            fallback_reason="ENABLE_DUCKDUCKGO_FALLBACK=false",
        )
    endpoint = "https://html.duckduckgo.com/html/"
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"}
    t0 = time.perf_counter()
    try:
        with httpx.Client(timeout=s.provider_timeout_seconds, follow_redirects=True, trust_env=False) as client:
            r = client.get(endpoint, params={"q": f'"{DIAG_COMPANY}" official website'}, headers=headers)
            lat = int((time.perf_counter() - t0) * 1000)
        if r.status_code == 429:
            return ProviderDiagResult(
                provider="duckduckgo",
                intended_category="web_search",
                status="RATE_LIMITED",
                enabled_in_policy=True,
                config_present=True,
                quota_status=_quota_label("duckduckgo", neon_usage),
                request_attempted="GET /html/",
                sanitized_endpoint=endpoint,
                http_status=r.status_code,
                response_time_ms=lat,
                parsing_success=False,
                error_type="HTTPStatusError",
                fallback_reason="HTTP 429 rate limited by DuckDuckGo",
            )
        if r.status_code in (401, 403):
            return ProviderDiagResult(
                provider="duckduckgo",
                intended_category="web_search",
                status="ACCESS_DENIED",
                enabled_in_policy=True,
                config_present=True,
                quota_status=_quota_label("duckduckgo", neon_usage),
                request_attempted="GET /html/",
                sanitized_endpoint=endpoint,
                http_status=r.status_code,
                response_time_ms=lat,
                parsing_success=False,
                error_type="HTTPStatusError",
                fallback_reason=f"HTTP {r.status_code} access denied",
            )
        soup = BeautifulSoup(r.text, "html.parser")
        has_challenge = bool(soup.select_one("#challenge-form, #anomaly-modal"))
        if r.status_code == 202 or has_challenge:
            return ProviderDiagResult(
                provider="duckduckgo",
                intended_category="web_search",
                status="ACCESS_DENIED",
                enabled_in_policy=True,
                config_present=True,
                quota_status=_quota_label("duckduckgo", neon_usage),
                request_attempted='GET /html/?q="Microsoft Corporation" official website',
                sanitized_endpoint=endpoint,
                http_status=r.status_code,
                response_time_ms=lat,
                extracted_fields={"bot_challenge_detected": has_challenge, "html_title": soup.title.get_text(strip=True) if soup.title else ""},
                parsing_success=False,
                error_type="AntiBotChallenge",
                fallback_reason=f"DuckDuckGo returned HTTP {r.status_code} challenge/anomaly wall instead of search results",
            )
        blocks = soup.select(".result")
        urls = [_unwrap_ddg_url(str(b.select_one("a.result__a").get("href") or "")) for b in blocks[:5] if b.select_one("a.result__a")]
        has_ms = any("microsoft.com" in u.lower() for u in urls)
        return ProviderDiagResult(
            provider="duckduckgo",
            intended_category="web_search",
            status="SUCCESS" if urls else "EMPTY_RESULT",
            enabled_in_policy=True,
            config_present=True,
            quota_status=_quota_label("duckduckgo", neon_usage),
            request_attempted='GET /html/?q="Microsoft Corporation" official website',
            sanitized_endpoint=endpoint,
            http_status=r.status_code,
            response_time_ms=lat,
            result_count=len(urls),
            extracted_fields={"urls": urls, "discovered_microsoft_com": has_ms},
            parsing_success=bool(urls or soup.select_one(".no-results")),
            useful_for_category=has_ms,
        )
    except Exception as exc:
        lat = int((time.perf_counter() - t0) * 1000)
        st, et, ed = _classify_http_error(exc)
        return ProviderDiagResult(
            provider="duckduckgo",
            intended_category="web_search",
            status=st,
            enabled_in_policy=True,
            config_present=True,
            quota_status=_quota_label("duckduckgo", neon_usage),
            request_attempted="GET /html/",
            sanitized_endpoint=endpoint,
            response_time_ms=lat,
            parsing_success=False,
            error_type=et,
            fallback_reason=ed,
        )


def diag_wikidata() -> ProviderDiagResult:
    # Check if Wikidata adapter exists in codebase first
    wikidata_in_code = "wikidata" in PROVIDER_REGISTRY
    endpoint = "https://www.wikidata.org/w/api.php"
    t0 = time.perf_counter()
    try:
        with httpx.Client(timeout=10, trust_env=False, headers={"User-Agent": "VELeadResearchDiag/1.0 (+https://virtualemployee.com)"}) as client:
            r = client.get(
                endpoint,
                params={"action": "wbsearchentities", "search": DIAG_COMPANY, "language": "en", "format": "json", "limit": 3},
            )
            lat = int((time.perf_counter() - t0) * 1000)
            r.raise_for_status()
            search_items = r.json().get("search") or []
            qid = search_items[0].get("id") if search_items else None
            official_website = None
            if qid:
                r2 = client.get(
                    endpoint,
                    params={"action": "wbgetentities", "ids": qid, "props": "claims", "format": "json"},
                )
                if r2.status_code == 200:
                    claims = (((r2.json().get("entities") or {}).get(qid) or {}).get("claims") or {})
                    p856 = claims.get("P856") or []
                    if p856:
                        official_website = (((p856[0].get("mainsnak") or {}).get("datavalue") or {}).get("value"))
        return ProviderDiagResult(
            provider="wikidata",
            intended_category="entity_and_website_discovery (NOTE: NOT currently wired in backend/app/)",
            status="MISSING_CONFIGURATION" if not wikidata_in_code and not official_website else ("SUCCESS" if official_website or search_items else "EMPTY_RESULT"),
            enabled_in_policy=wikidata_in_code,
            config_present=wikidata_in_code,
            quota_status="free_public_unregistered_in_app" if not wikidata_in_code else "available",
            request_attempted=f"GET /w/api.php?action=wbsearchentities&search={DIAG_COMPANY} (external probe; not yet integrated in app/providers)",
            sanitized_endpoint=endpoint,
            http_status=r.status_code,
            response_time_ms=lat,
            result_count=len(search_items),
            extracted_fields={
                "wired_in_backend_app": wikidata_in_code,
                "qid": qid,
                "label": search_items[0].get("label") if search_items else None,
                "p856_official_website": official_website,
            },
            parsing_success=True,
            fallback_reason="Wikidata provider is NOT currently implemented in backend/app/services/providers/",
            useful_for_category=bool(official_website and "microsoft.com" in str(official_website).lower()),
        )
    except Exception as exc:
        lat = int((time.perf_counter() - t0) * 1000)
        st, et, ed = _classify_http_error(exc)
        return ProviderDiagResult(
            provider="wikidata",
            intended_category="entity_and_website_discovery (NOT wired in backend/app/)",
            status=st if wikidata_in_code else "NETWORK_ERROR",
            enabled_in_policy=wikidata_in_code,
            config_present=wikidata_in_code,
            quota_status="free_public_unregistered_in_app",
            request_attempted="GET /w/api.php?action=wbsearchentities",
            sanitized_endpoint=endpoint,
            http_status=exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None,
            response_time_ms=lat,
            parsing_success=False,
            error_type=et,
            fallback_reason=f"Not wired in backend/app; live probe error: {ed}",
        )


def diag_gleif(neon_usage: dict[str, Any]) -> ProviderDiagResult:
    s = get_settings()
    endpoint = "https://api.gleif.org/api/v1/lei-records"
    t0 = time.perf_counter()
    try:
        with httpx.Client(timeout=s.provider_timeout_seconds, trust_env=False) as client:
            r = client.get(endpoint, params={"filter[entity.legalName]": DIAG_COMPANY, "page[size]": 5})
            lat = int((time.perf_counter() - t0) * 1000)
            r.raise_for_status()
            data = r.json().get("data") or []
        records = [
            {
                "lei": row.get("id"),
                "legal_name": (((row.get("attributes") or {}).get("entity") or {}).get("legalName") or {}).get("name"),
                "country": (((row.get("attributes") or {}).get("entity") or {}).get("legalAddress") or {}).get("country"),
                "status": (((row.get("attributes") or {}).get("entity") or {}).get("status")),
            }
            for row in data[:5]
        ]
        return ProviderDiagResult(
            provider="gleif",
            intended_category="legal_registry (NOT website discovery)",
            status="SUCCESS" if records else "EMPTY_RESULT",
            enabled_in_policy=True,
            config_present=True,
            quota_status=_quota_label("gleif", neon_usage),
            request_attempted=f"GET /api/v1/lei-records?filter[entity.legalName]={DIAG_COMPANY}",
            sanitized_endpoint=endpoint,
            http_status=r.status_code,
            response_time_ms=lat,
            result_count=len(records),
            extracted_fields={
                "records": records,
                "note_search_fallback": "search.py fallback returns https://search.gleif.org/#/record/<LEI>, which is NOT an official corporate website!",
            },
            parsing_success=True,
            useful_for_category=bool(records),
        )
    except Exception as exc:
        lat = int((time.perf_counter() - t0) * 1000)
        st, et, ed = _classify_http_error(exc)
        return ProviderDiagResult(
            provider="gleif",
            intended_category="legal_registry",
            status=st,
            enabled_in_policy=True,
            config_present=True,
            quota_status=_quota_label("gleif", neon_usage),
            request_attempted="GET /api/v1/lei-records",
            sanitized_endpoint=endpoint,
            http_status=exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None,
            response_time_ms=lat,
            parsing_success=False,
            error_type=et,
            fallback_reason=ed,
        )


def diag_sec_edgar(neon_usage: dict[str, Any]) -> ProviderDiagResult:
    s = get_settings()
    ua = s.sec_edgar_user_agent.strip()
    if not ua:
        # Still probe WITH actual configured empty User-Agent to verify exact SEC behavior (do NOT swallow!)
        eff_headers: dict[str, str] = {}
        config_present = False
    else:
        eff_headers = {"User-Agent": ua}
        config_present = True

    search_url = "https://efts.sec.gov/LATEST/search-index"
    facts_url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{DIAG_CIK}.json"
    t0 = time.perf_counter()
    try:
        with httpx.Client(timeout=s.provider_timeout_seconds, trust_env=False) as client:
            r_search = client.get(
                search_url,
                params={"q": f'"{DIAG_COMPANY}"', "forms": "10-K"},
                headers=eff_headers,
            )
            lat = int((time.perf_counter() - t0) * 1000)
            if r_search.status_code in (401, 403):
                return ProviderDiagResult(
                    provider="sec_edgar",
                    intended_category="legal_and_financial_filings",
                    status="ACCESS_DENIED" if config_present else "MISSING_CONFIGURATION",
                    enabled_in_policy=True,
                    config_present=config_present,
                    quota_status=_quota_label("sec_edgar", neon_usage),
                    request_attempted=f"GET {search_url} with configured SEC_EDGAR_USER_AGENT={'<empty>' if not ua else '<set>'}",
                    sanitized_endpoint=search_url,
                    http_status=r_search.status_code,
                    response_time_ms=lat,
                    extracted_fields={"sec_ua_configured": config_present},
                    parsing_success=False,
                    error_type="HTTPStatusError",
                    fallback_reason="SEC EDGAR rejected request HTTP 403 because SEC_EDGAR_USER_AGENT is empty/non-compliant" if not config_present else "SEC EDGAR returned HTTP 403",
                )
            r_search.raise_for_status()
            hits = (r_search.json().get("hits") or {}).get("hits") or []
            r_facts = client.get(facts_url, headers=eff_headers)
            facts_status = r_facts.status_code
            has_revs = False
            if facts_status == 200:
                us_gaap = ((r_facts.json().get("facts") or {}).get("us-gaap") or {})
                has_revs = any(k in us_gaap for k in ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax"))
        return ProviderDiagResult(
            provider="sec_edgar",
            intended_category="legal_and_financial_filings",
            status="SUCCESS" if hits else "EMPTY_RESULT",
            enabled_in_policy=True,
            config_present=config_present,
            quota_status=_quota_label("sec_edgar", neon_usage),
            request_attempted=f"GET {search_url} + GET {facts_url}",
            sanitized_endpoint=search_url,
            http_status=r_search.status_code,
            response_time_ms=lat,
            result_count=len(hits),
            extracted_fields={"efts_hits": len(hits), "companyfacts_http_status": facts_status, "has_xbrl_revenues": has_revs},
            parsing_success=True,
            useful_for_category=bool(hits and has_revs),
        )
    except Exception as exc:
        lat = int((time.perf_counter() - t0) * 1000)
        st, et, ed = _classify_http_error(exc)
        return ProviderDiagResult(
            provider="sec_edgar",
            intended_category="legal_and_financial_filings",
            status=st if config_present else "MISSING_CONFIGURATION",
            enabled_in_policy=True,
            config_present=config_present,
            quota_status=_quota_label("sec_edgar", neon_usage),
            request_attempted=f"GET {search_url}",
            sanitized_endpoint=search_url,
            http_status=exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None,
            response_time_ms=lat,
            parsing_success=False,
            error_type=et,
            fallback_reason=ed,
        )


def diag_rdap(neon_usage: dict[str, Any]) -> ProviderDiagResult:
    s = get_settings()
    t0 = time.perf_counter()
    try:
        intel, lat = inspect_domain_network(DIAG_DOMAIN, timeout_seconds=s.provider_timeout_seconds)
        ok = intel.dns_resolved or bool(intel.rdap_raw)
        return ProviderDiagResult(
            provider="rdap",
            intended_category="domain_intelligence",
            status="SUCCESS" if ok else "EMPTY_RESULT",
            enabled_in_policy=True,
            config_present=True,
            quota_status=_quota_label("rdap_dns_tls", neon_usage),
            request_attempted=f"DNS/MX/TLS + RDAP lookup for {DIAG_DOMAIN}",
            sanitized_endpoint=f"{intel.rdap_server or 'https://rdap.org/'}domain/{DIAG_DOMAIN}",
            http_status=200 if intel.rdap_raw else None,
            response_time_ms=lat or int((time.perf_counter() - t0) * 1000),
            result_count=1 if ok else 0,
            extracted_fields={
                "dns_resolved": intel.dns_resolved,
                "tls_valid": intel.tls_valid,
                "mx_records_count": len(intel.mx_records),
                "rdap_created_at": intel.rdap_created_at,
                "domain_age_days": intel.domain_age_days,
                "registrar": intel.registrar,
            },
            parsing_success=ok,
            useful_for_category=ok,
        )
    except Exception as exc:
        lat = int((time.perf_counter() - t0) * 1000)
        st, et, ed = _classify_http_error(exc)
        return ProviderDiagResult(
            provider="rdap",
            intended_category="domain_intelligence",
            status=st,
            enabled_in_policy=True,
            config_present=True,
            quota_status=_quota_label("rdap_dns_tls", neon_usage),
            request_attempted=f"DNS/TLS/RDAP for {DIAG_DOMAIN}",
            sanitized_endpoint=f"https://rdap.org/domain/{DIAG_DOMAIN}",
            response_time_ms=lat,
            parsing_success=False,
            error_type=et,
            fallback_reason=ed,
        )


def diag_httpx_crawler(neon_usage: dict[str, Any]) -> ProviderDiagResult:
    s = get_settings()
    t0 = time.perf_counter()
    try:
        robots_ok = _is_allowed_by_robots(DIAG_URL, DIAG_URL, s.provider_timeout_seconds)
        if not robots_ok:
            return ProviderDiagResult(
                provider="httpx_crawler",
                intended_category="website_crawl",
                status="ACCESS_DENIED",
                enabled_in_policy=True,
                config_present=True,
                quota_status=_quota_label("http_crawler", neon_usage),
                request_attempted=f"GET {DIAG_URL}/robots.txt",
                sanitized_endpoint=DIAG_URL,
                response_time_ms=int((time.perf_counter() - t0) * 1000),
                error_type="RobotsDisallowed",
                fallback_reason="Target robots.txt disallows crawler",
            )
        final_url, code, html = _safe_fetch_with_redirects(DIAG_URL, timeout=s.provider_timeout_seconds)
        lat = int((time.perf_counter() - t0) * 1000)
        page = extract_page_signals(DIAG_URL, final_url, code, html, provider="http_crawler")
        st = "SUCCESS"
        if code in (401, 403) or page.page_status == "BLOCKED":
            st = "ACCESS_DENIED"
        elif code == 429:
            st = "RATE_LIMITED"
        elif code >= 400 or not html:
            st = "EMPTY_RESULT"
        return ProviderDiagResult(
            provider="httpx_crawler",
            intended_category="website_crawl",
            status=st,
            enabled_in_policy=True,
            config_present=True,
            quota_status=_quota_label("http_crawler", neon_usage),
            request_attempted=f"GET {DIAG_URL}",
            sanitized_endpoint=_sanitize_url(final_url),
            http_status=code,
            response_time_ms=lat,
            result_count=1 if page.text else 0,
            extracted_fields={
                "page_status": page.page_status,
                "is_js_only": page.is_js_only,
                "title": page.title[:120],
                "text_length": len(page.text),
                "social_links_keys": sorted(page.social_links.keys()),
                "relevant_links_count": len(page.relevant_links),
                "json_ld_org_name": page.json_ld_org.get("name"),
            },
            parsing_success=bool(page.text),
            useful_for_category=(st == "SUCCESS" and len(page.text) >= 100),
        )
    except Exception as exc:
        lat = int((time.perf_counter() - t0) * 1000)
        st, et, ed = _classify_http_error(exc)
        return ProviderDiagResult(
            provider="httpx_crawler",
            intended_category="website_crawl",
            status=st,
            enabled_in_policy=True,
            config_present=True,
            quota_status=_quota_label("http_crawler", neon_usage),
            request_attempted=f"GET {DIAG_URL}",
            sanitized_endpoint=DIAG_URL,
            response_time_ms=lat,
            parsing_success=False,
            error_type=et,
            fallback_reason=ed,
        )


def diag_crawl4ai(neon_usage: dict[str, Any]) -> ProviderDiagResult:
    s = get_settings()
    if not s.enable_crawl4ai:
        return ProviderDiagResult(
            provider="crawl4ai",
            intended_category="dynamic_website_crawl",
            status="DISABLED",
            enabled_in_policy=False,
            config_present=False,
            quota_status=_quota_label("crawl4ai", neon_usage),
            request_attempted="skipped (ENABLE_CRAWL4AI=false)",
            sanitized_endpoint=DIAG_URL,
            fallback_reason="ENABLE_CRAWL4AI=false",
        )
    try:
        importlib.import_module("crawl4ai")
    except Exception as exc:
        st = "ACCESS_DENIED" if isinstance(exc, PermissionError) else "MISSING_CONFIGURATION"
        return ProviderDiagResult(
            provider="crawl4ai",
            intended_category="dynamic_website_crawl",
            status=st,
            enabled_in_policy=True,
            config_present=not isinstance(exc, ImportError),
            quota_status=_quota_label("crawl4ai", neon_usage),
            request_attempted="import crawl4ai",
            sanitized_endpoint=DIAG_URL,
            parsing_success=False,
            error_type=type(exc).__name__,
            fallback_reason=f"crawl4ai import failed: {mask_secrets(str(exc))}",
        )
    t0 = time.perf_counter()
    try:
        from app.services.providers.crawl import _crawl_with_crawl4ai

        page = _crawl_with_crawl4ai(DIAG_URL, s.provider_timeout_seconds)
        lat = int((time.perf_counter() - t0) * 1000)
        return ProviderDiagResult(
            provider="crawl4ai",
            intended_category="dynamic_website_crawl",
            status="SUCCESS" if page.text else "EMPTY_RESULT",
            enabled_in_policy=True,
            config_present=True,
            quota_status=_quota_label("crawl4ai", neon_usage),
            request_attempted=f"Crawl4AI arun({DIAG_URL})",
            sanitized_endpoint=_sanitize_url(page.final_url),
            http_status=page.status_code,
            response_time_ms=lat,
            result_count=1 if page.text else 0,
            extracted_fields={"text_length": len(page.text), "title": page.title[:100]},
            parsing_success=bool(page.text),
            useful_for_category=len(page.text) >= 100,
        )
    except Exception as exc:
        lat = int((time.perf_counter() - t0) * 1000)
        st, et, ed = _classify_http_error(exc)
        return ProviderDiagResult(
            provider="crawl4ai",
            intended_category="dynamic_website_crawl",
            status=st,
            enabled_in_policy=True,
            config_present=True,
            quota_status=_quota_label("crawl4ai", neon_usage),
            request_attempted=f"Crawl4AI arun({DIAG_URL})",
            sanitized_endpoint=DIAG_URL,
            response_time_ms=lat,
            parsing_success=False,
            error_type=et,
            fallback_reason=ed,
        )


def diag_playwright(neon_usage: dict[str, Any]) -> ProviderDiagResult:
    s = get_settings()
    if not s.enable_playwright:
        return ProviderDiagResult(
            provider="playwright",
            intended_category="dynamic_website_crawl",
            status="DISABLED",
            enabled_in_policy=False,
            config_present=False,
            quota_status=_quota_label("playwright", neon_usage),
            request_attempted="skipped (ENABLE_PLAYWRIGHT=false)",
            sanitized_endpoint=DIAG_URL,
            fallback_reason="ENABLE_PLAYWRIGHT=false",
        )
    try:
        importlib.import_module("playwright.sync_api")
    except Exception as exc:
        st = "ACCESS_DENIED" if isinstance(exc, PermissionError) else "MISSING_CONFIGURATION"
        return ProviderDiagResult(
            provider="playwright",
            intended_category="dynamic_website_crawl",
            status=st,
            enabled_in_policy=True,
            config_present=not isinstance(exc, ImportError),
            quota_status=_quota_label("playwright", neon_usage),
            request_attempted="import playwright.sync_api",
            sanitized_endpoint=DIAG_URL,
            parsing_success=False,
            error_type=type(exc).__name__,
            fallback_reason=f"playwright import failed: {mask_secrets(str(exc))}",
        )
    t0 = time.perf_counter()
    try:
        from app.services.providers.crawl import _crawl_with_playwright

        page = _crawl_with_playwright(DIAG_URL, s.provider_timeout_seconds, s.crawler_max_response_bytes)
        lat = int((time.perf_counter() - t0) * 1000)
        return ProviderDiagResult(
            provider="playwright",
            intended_category="dynamic_website_crawl",
            status="SUCCESS" if page.text else "EMPTY_RESULT",
            enabled_in_policy=True,
            config_present=True,
            quota_status=_quota_label("playwright", neon_usage),
            request_attempted=f"Playwright goto({DIAG_URL})",
            sanitized_endpoint=_sanitize_url(page.final_url),
            http_status=page.status_code,
            response_time_ms=lat,
            result_count=1 if page.text else 0,
            extracted_fields={"text_length": len(page.text), "title": page.title[:100]},
            parsing_success=bool(page.text),
            useful_for_category=len(page.text) >= 100,
        )
    except Exception as exc:
        lat = int((time.perf_counter() - t0) * 1000)
        st, et, ed = _classify_http_error(exc)
        return ProviderDiagResult(
            provider="playwright",
            intended_category="dynamic_website_crawl",
            status=st,
            enabled_in_policy=True,
            config_present=True,
            quota_status=_quota_label("playwright", neon_usage),
            request_attempted=f"Playwright goto({DIAG_URL})",
            sanitized_endpoint=DIAG_URL,
            response_time_ms=lat,
            parsing_success=False,
            error_type=et,
            fallback_reason=ed,
        )


def diag_ollama(neon_usage: dict[str, Any]) -> ProviderDiagResult:
    s = get_settings()
    if s.llm_provider == "disabled":
        return ProviderDiagResult(
            provider="ollama",
            intended_category="llm_synthesis",
            status="DISABLED",
            enabled_in_policy=False,
            config_present=False,
            quota_status=_quota_label("ollama", neon_usage),
            request_attempted="skipped (LLM_PROVIDER=disabled)",
            sanitized_endpoint=_sanitize_url(s.ollama_base_url),
            fallback_reason="LLM_PROVIDER=disabled",
        )
    base = s.ollama_base_url.strip().rstrip("/")
    if not base or not s.ollama_model.strip():
        return ProviderDiagResult(
            provider="ollama",
            intended_category="llm_synthesis",
            status="MISSING_CONFIGURATION",
            enabled_in_policy=True,
            config_present=False,
            quota_status=_quota_label("ollama", neon_usage),
            request_attempted="skipped (OLLAMA_BASE_URL or OLLAMA_MODEL missing)",
            sanitized_endpoint=base or "<unset>",
        )
    tags_url = f"{base}/api/tags"
    chat_url = f"{base}/api/chat"
    t0 = time.perf_counter()
    try:
        with httpx.Client(timeout=min(15, s.llm_timeout_seconds), trust_env=False) as client:
            r = client.get(tags_url)
            lat = int((time.perf_counter() - t0) * 1000)
            r.raise_for_status()
            models = [m.get("name") for m in (r.json().get("models") or []) if isinstance(m, dict)]
            model_pulled = s.ollama_model in models or any(m and m.split(":")[0] == s.ollama_model.split(":")[0] for m in models)
            if not model_pulled:
                return ProviderDiagResult(
                    provider="ollama",
                    intended_category="llm_synthesis",
                    status="MISSING_CONFIGURATION",
                    enabled_in_policy=True,
                    config_present=True,
                    quota_status=_quota_label("ollama", neon_usage),
                    request_attempted=f"GET {tags_url}",
                    sanitized_endpoint=_sanitize_url(tags_url),
                    http_status=r.status_code,
                    response_time_ms=lat,
                    result_count=len(models),
                    extracted_fields={"configured_model": s.ollama_model, "available_models": models},
                    parsing_success=True,
                    fallback_reason=f"Model '{s.ollama_model}' is not pulled in local Ollama",
                )
            r_chat = client.post(
                chat_url,
                json={
                    "model": s.ollama_model,
                    "stream": False,
                    "format": "json",
                    "messages": [{"role": "user", "content": 'Return JSON {"ok": true}'}],
                },
            )
            lat_chat = int((time.perf_counter() - t0) * 1000)
            r_chat.raise_for_status()
            content = (r_chat.json().get("message") or {}).get("content", "")
            parsed_json = json.loads(content)
        return ProviderDiagResult(
            provider="ollama",
            intended_category="llm_synthesis",
            status="SUCCESS",
            enabled_in_policy=True,
            config_present=True,
            quota_status=_quota_label("ollama", neon_usage),
            request_attempted=f"GET {tags_url} + POST {chat_url} (model={s.ollama_model})",
            sanitized_endpoint=_sanitize_url(chat_url),
            http_status=r_chat.status_code,
            response_time_ms=lat_chat,
            result_count=1,
            extracted_fields={"configured_model": s.ollama_model, "available_models": models, "sample_json_ok": parsed_json},
            parsing_success=True,
            useful_for_category=True,
        )
    except Exception as exc:
        lat = int((time.perf_counter() - t0) * 1000)
        st, et, ed = _classify_http_error(exc)
        return ProviderDiagResult(
            provider="ollama",
            intended_category="llm_synthesis",
            status=st,
            enabled_in_policy=True,
            config_present=True,
            quota_status=_quota_label("ollama", neon_usage),
            request_attempted=f"GET {tags_url}",
            sanitized_endpoint=_sanitize_url(tags_url),
            http_status=exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None,
            response_time_ms=lat,
            parsing_success=False,
            error_type=et,
            fallback_reason=ed,
        )


def diag_groq(neon_usage: dict[str, Any]) -> ProviderDiagResult:
    s = get_settings()
    q_stat = _quota_label("groq", neon_usage)
    if s.llm_provider == "disabled" or not s.groq_free_tier_enabled:
        return ProviderDiagResult(
            provider="groq",
            intended_category="llm_synthesis",
            status="DISABLED",
            enabled_in_policy=False,
            config_present=bool(s.groq_api_key.strip()),
            quota_status=q_stat,
            request_attempted="skipped (GROQ_FREE_TIER_ENABLED=false or LLM_PROVIDER=disabled)",
            sanitized_endpoint="https://api.groq.com/openai/v1/models",
            fallback_reason="Groq free tier disabled",
        )
    if not s.groq_api_key.strip():
        return ProviderDiagResult(
            provider="groq",
            intended_category="llm_synthesis",
            status="MISSING_CONFIGURATION",
            enabled_in_policy=True,
            config_present=False,
            quota_status=q_stat,
            request_attempted="skipped (GROQ_API_KEY missing)",
            sanitized_endpoint="https://api.groq.com/openai/v1/models",
        )
    models_url = "https://api.groq.com/openai/v1/models"
    t0 = time.perf_counter()
    try:
        with httpx.Client(timeout=min(15, s.llm_timeout_seconds), trust_env=False) as client:
            r = client.get(models_url, headers={"Authorization": f"Bearer {s.groq_api_key.strip()}"})
            lat = int((time.perf_counter() - t0) * 1000)
            r.raise_for_status()
            ids = [m.get("id") for m in (r.json().get("data") or []) if m.get("id")]
        prim_ok = s.groq_primary_model in ids
        return ProviderDiagResult(
            provider="groq",
            intended_category="llm_synthesis",
            status="SUCCESS" if prim_ok else "MISSING_CONFIGURATION",
            enabled_in_policy=True,
            config_present=True,
            quota_status=q_stat,
            request_attempted="GET /openai/v1/models",
            sanitized_endpoint=models_url,
            http_status=r.status_code,
            response_time_ms=lat,
            result_count=len(ids),
            extracted_fields={
                "primary_model": s.groq_primary_model,
                "primary_model_available": prim_ok,
                "secondary_model": s.groq_secondary_model,
                "secondary_model_available": s.groq_secondary_model in ids,
            },
            parsing_success=True,
            fallback_reason=None if prim_ok else f"Configured Groq model '{s.groq_primary_model}' not found in /openai/v1/models",
            useful_for_category=prim_ok,
        )
    except Exception as exc:
        lat = int((time.perf_counter() - t0) * 1000)
        st, et, ed = _classify_http_error(exc)
        return ProviderDiagResult(
            provider="groq",
            intended_category="llm_synthesis",
            status=st,
            enabled_in_policy=True,
            config_present=True,
            quota_status=q_stat,
            request_attempted="GET /openai/v1/models",
            sanitized_endpoint=models_url,
            http_status=exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None,
            response_time_ms=lat,
            parsing_success=False,
            error_type=et,
            fallback_reason=ed,
        )


def diag_gdelt(neon_usage: dict[str, Any]) -> ProviderDiagResult:
    s = get_settings()
    if not s.enable_gdelt_news:
        return ProviderDiagResult(
            provider="gdelt",
            intended_category="news_and_regulatory",
            status="DISABLED",
            enabled_in_policy=False,
            config_present=False,
            quota_status=_quota_label("gdelt", neon_usage),
            request_attempted="skipped (ENABLE_GDELT_NEWS=false)",
            sanitized_endpoint="https://api.gdeltproject.org/api/v2/doc/doc",
        )
    endpoint = "https://api.gdeltproject.org/api/v2/doc/doc"
    t0 = time.perf_counter()
    try:
        with httpx.Client(timeout=10, trust_env=False) as client:
            r = client.get(endpoint, params={"query": f'"{DIAG_COMPANY}"', "mode": "ArtList", "maxrecords": 5, "format": "json"})
            lat = int((time.perf_counter() - t0) * 1000)
            r.raise_for_status()
            articles = (r.json().get("articles") or [])[:5]
        return ProviderDiagResult(
            provider="gdelt",
            intended_category="news_and_regulatory",
            status="SUCCESS" if articles else "EMPTY_RESULT",
            enabled_in_policy=True,
            config_present=True,
            quota_status=_quota_label("gdelt", neon_usage),
            request_attempted=f'GET /api/v2/doc/doc?query="{DIAG_COMPANY}"',
            sanitized_endpoint=endpoint,
            http_status=r.status_code,
            response_time_ms=lat,
            result_count=len(articles),
            extracted_fields={"titles": [str(a.get("title") or "")[:90] for a in articles[:3]]},
            parsing_success=True,
            useful_for_category=bool(articles),
        )
    except Exception as exc:
        lat = int((time.perf_counter() - t0) * 1000)
        st, et, ed = _classify_http_error(exc)
        return ProviderDiagResult(
            provider="gdelt",
            intended_category="news_and_regulatory",
            status=st,
            enabled_in_policy=True,
            config_present=True,
            quota_status=_quota_label("gdelt", neon_usage),
            request_attempted="GET /api/v2/doc/doc",
            sanitized_endpoint=endpoint,
            http_status=exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None,
            response_time_ms=lat,
            parsing_success=False,
            error_type=et,
            fallback_reason=ed,
        )


def run_diagnostics() -> dict[str, Any]:
    s = get_settings()
    neon = inspect_neon_state()
    usage = neon.get("provider_usage_month", {})

    providers = [
        diag_tavily(usage),
        diag_searxng(usage),
        diag_duckduckgo(usage),
        diag_wikidata(),
        diag_gleif(usage),
        diag_sec_edgar(usage),
        diag_rdap(usage),
        diag_httpx_crawler(usage),
        diag_crawl4ai(usage),
        diag_playwright(usage),
        diag_ollama(usage),
        diag_groq(usage),
        diag_gdelt(usage),
    ]

    output = {
        "diagnostic_target": {"company": DIAG_COMPANY, "domain": DIAG_DOMAIN, "url": DIAG_URL},
        "sanitized_config_summary": {
            "app_env": s.app_env,
            "free_only_mode": s.free_only_mode,
            "llm_provider": s.llm_provider,
            "ollama_model": s.ollama_model,
            "groq_free_tier_enabled": s.groq_free_tier_enabled,
            "groq_primary_model": s.groq_primary_model,
            "tavily_key_configured": bool(s.tavily_api_key.strip()),
            "tavily_monthly_limit": s.tavily_monthly_limit,
            "searxng_configured": bool(s.searxng_base_url.strip()),
            "enable_duckduckgo_fallback": s.enable_duckduckgo_fallback,
            "firecrawl_monthly_limit": s.firecrawl_monthly_limit,
            "enable_crawl4ai": s.enable_crawl4ai,
            "enable_playwright": s.enable_playwright,
            "sec_edgar_user_agent_configured": bool(s.sec_edgar_user_agent.strip()),
            "companies_house_configured": bool(s.companies_house_api_key.strip()),
        },
        "neon_diagnostics": neon,
        "provider_results": [asdict(p) for p in providers],
    }
    return output


def main() -> int:
    report = run_diagnostics()
    print(json.dumps(report, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
