from __future__ import annotations

import hashlib
import random
import threading
import time
import uuid
from collections import defaultdict, deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, TypeVar

import httpx
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.models import ProviderHealth, ProviderUsageLog, QuotaReservation, SourceFetch

logger = get_logger(__name__)
T = TypeVar("T")


def current_month_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def current_day_start() -> datetime:
    now = datetime.now(timezone.utc)
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def make_cache_key(provider: str, key_material: str) -> str:
    digest = hashlib.sha256(f"{provider}:{key_material}".encode("utf-8")).hexdigest()
    return f"{provider}:{digest}"


def parse_retry_after(value: str | None) -> float | None:
    """Parse HTTP Retry-After header (delta-seconds or HTTP-date) into seconds >= 0."""
    if not value:
        return None
    raw = value.strip()
    if not raw:
        return None
    try:
        secs = float(raw)
        return max(0.0, secs)
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0.0, (dt - datetime.now(timezone.utc)).total_seconds())
    except Exception:
        return None


@dataclass(frozen=True)
class ProviderSpec:
    provider: str
    capability: str  # llm | search | crawl | domain | registry
    cost_policy: str  # free_local | free_public | free_tier_keyed | unverified | paid
    free_verified: bool
    docs_url: str
    default_per_job_limit: int = -1
    description: str = ""


PROVIDER_REGISTRY: dict[str, ProviderSpec] = {
    "wikidata": ProviderSpec("wikidata", "registry", "free_public", True, "https://www.wikidata.org/w/api.php", 8, "Supporting company discovery; not legal verification"),
    "wikipedia": ProviderSpec("wikipedia", "registry", "free_public", True, "https://en.wikipedia.org/w/api.php", 4, "Supporting business descriptions and references"),
    "groq": ProviderSpec(
        provider="groq",
        capability="llm",
        cost_policy="free_tier_keyed",
        free_verified=True,
        docs_url="https://console.groq.com/docs/rate-limits",
        default_per_job_limit=12,
        description="Groq single configured model; no LLM fallback.",
    ),
    "tavily": ProviderSpec(
        provider="tavily",
        capability="search",
        cost_policy="free_tier_keyed",
        free_verified=True,
        docs_url="https://docs.tavily.com/",
        default_per_job_limit=15,
        description="Tavily Search API (strictly disabled when TAVILY_MONTHLY_LIMIT=0).",
    ),
    "duckduckgo": ProviderSpec(
        provider="duckduckgo",
        capability="search",
        cost_policy="free_public",
        free_verified=True,
        docs_url="https://html.duckduckgo.com/html/",
        default_per_job_limit=8,
        description="Public DuckDuckGo HTML search fallback (no API key).",
    ),
    "firecrawl": ProviderSpec(
        provider="firecrawl",
        capability="crawl",
        cost_policy="free_tier_keyed",
        free_verified=True,
        docs_url="https://docs.firecrawl.dev/",
        default_per_job_limit=12,
        description="Firecrawl scrape fallback (strictly disabled when FIRECRAWL_MONTHLY_LIMIT=0).",
    ),
    "http_crawler": ProviderSpec(
        provider="http_crawler",
        capability="crawl",
        cost_policy="free_public",
        free_verified=True,
        docs_url="https://www.rfc-editor.org/rfc/rfc9309",
        default_per_job_limit=12,
        description="Direct SSRF-safe httpx + trafilatura crawler obeying robots.txt.",
    ),
    "crawl4ai": ProviderSpec(
        provider="crawl4ai",
        capability="crawl",
        cost_policy="free_local",
        free_verified=True,
        docs_url="https://docs.crawl4ai.com/",
        default_per_job_limit=4,
        description="Optional local Crawl4AI dynamic-rendering adapter for JS-only public sites.",
    ),
    "playwright": ProviderSpec(
        provider="playwright",
        capability="crawl",
        cost_policy="free_local",
        free_verified=True,
        docs_url="https://playwright.dev/python/",
        default_per_job_limit=4,
        description="Optional local Playwright Chromium dynamic-rendering adapter with subresource SSRF guard.",
    ),
    "rdap_dns_tls": ProviderSpec(
        provider="rdap_dns_tls",
        capability="domain",
        cost_policy="free_public",
        free_verified=True,
        docs_url="https://data.iana.org/rdap/dns.json",
        default_per_job_limit=4,
        description="Public DNS, MX, TLS certificate, and authoritative IANA-bootstrapped RDAP lookup.",
    ),
    "wayback": ProviderSpec(
        provider="wayback",
        capability="archive",
        cost_policy="free_public",
        free_verified=True,
        docs_url="https://archive.org/help/wayback_api.php",
        default_per_job_limit=2,
        description="Optional Internet Archive Wayback public availability check.",
    ),
    "commoncrawl": ProviderSpec(
        provider="commoncrawl",
        capability="archive",
        cost_policy="free_public",
        free_verified=True,
        docs_url="https://index.commoncrawl.org/",
        default_per_job_limit=2,
        description="Optional Common Crawl public web index lookup.",
    ),
    "gdelt": ProviderSpec(
        provider="gdelt",
        capability="news",
        cost_policy="free_public",
        free_verified=True,
        docs_url="https://www.gdeltproject.org/",
        default_per_job_limit=4,
        description="GDELT Project Doc 2.0 free public global news index API.",
    ),
    "google_news": ProviderSpec(
        provider="google_news",
        capability="news",
        cost_policy="free_public",
        free_verified=True,
        docs_url="https://news.google.com/",
        default_per_job_limit=4,
        description="Google News public RSS search feed.",
    ),
    "serper": ProviderSpec(
        provider="serper",
        capability="search",
        cost_policy="free_quota_verified",
        free_verified=False,
        docs_url="https://serper.dev/",
        default_per_job_limit=15,
        description="Google Search results via Serper API (optional key).",
    ),
    "github": ProviderSpec(
        provider="github",
        capability="signal",
        cost_policy="free_public",
        free_verified=True,
        docs_url="https://docs.github.com/en/rest",
        default_per_job_limit=2,
        description="GitHub public organization and repository REST API (anonymous public access).",
    ),
    "greenhouse": ProviderSpec(
        provider="greenhouse",
        capability="hiring",
        cost_policy="free_public",
        free_verified=True,
        docs_url="https://developers.greenhouse.io/job-board.html",
        default_per_job_limit=2,
        description="Greenhouse public job-board API, read only when the company's website links to the board.",
    ),
    "lever": ProviderSpec(
        provider="lever",
        capability="hiring",
        cost_policy="free_public",
        free_verified=True,
        docs_url="https://github.com/lever/postings-api",
        default_per_job_limit=2,
        description="Lever public job-board API, read only when the company's website links to the board.",
    ),
    "ashby": ProviderSpec(
        provider="ashby",
        capability="hiring",
        cost_policy="free_public",
        free_verified=True,
        docs_url="https://developers.ashbyhq.com/docs/public-job-posting-api",
        default_per_job_limit=2,
        description="Ashby public job-board API, read only when the company's website links to the board.",
    ),
    "companies_house": ProviderSpec(
        provider="companies_house",
        capability="registry",
        cost_policy="free_tier_keyed",
        free_verified=True,
        docs_url="https://developer.company-information.service.gov.uk/",
        default_per_job_limit=4,
        description="UK Companies House free public REST API.",
    ),
    "sec_edgar": ProviderSpec(
        provider="sec_edgar",
        capability="registry",
        cost_policy="free_public",
        free_verified=True,
        docs_url="https://www.sec.gov/edgar/sec-api-documentation",
        default_per_job_limit=4,
        description="US SEC EDGAR public filings search.",
    ),
    "gleif": ProviderSpec(
        provider="gleif",
        capability="registry",
        cost_policy="free_public",
        free_verified=True,
        docs_url="https://api.gleif.org/api/v1/lei-records",
        default_per_job_limit=4,
        description="Global LEI Foundation (GLEIF) open public API.",
    ),
    "abr_au": ProviderSpec(
        provider="abr_au",
        capability="registry",
        cost_policy="free_tier_keyed",
        free_verified=True,
        docs_url="https://abr.business.gov.au/Tools/WebServices",
        default_per_job_limit=4,
        description="Australian Business Register (ABR) free ABN Lookup Web Services (requires ABR_GUID).",
    ),
    "ca_orgbook": ProviderSpec(
        provider="ca_orgbook",
        capability="registry",
        cost_policy="free_public",
        free_verified=True,
        docs_url="https://orgbook.gov.bc.ca/api/v4/",
        default_per_job_limit=4,
        description="Canadian OrgBook (VON/BC public verifiable entity API, no key required).",
    ),
    "mca_india": ProviderSpec(
        provider="mca_india",
        capability="registry",
        cost_policy="free_public",
        free_verified=True,
        docs_url="https://www.mca.gov.in/",
        default_per_job_limit=2,
        description="India MCA / OGD authorized non-CAPTCHA public dataset interface (requires DATA_GOV_IN_API_KEY when queried).",
    ),
    "fca": ProviderSpec(
        provider="fca",
        capability="registry",
        cost_policy="unverified",
        free_verified=False,
        docs_url="https://register.fca.org.uk/",
        default_per_job_limit=0,
        description="UK FCA register (unimplemented / free-usage unverified; disabled by policy).",
    ),
}


@dataclass
class _CircuitState:
    consecutive_failures: int = 0
    open_until: float = 0.0
    retry_after_until: float = 0.0
    last_reason: str = ""


class ProviderManager:
    """
    Centralized strict free-only provider gateway:
    - Provider registry metadata & unknown-cost disabling
    - Per-job, daily, and monthly budgets with atomic Neon reservations
    - Sliding-window rate limiting, Retry-After respect, exponential backoff, and circuit breakers
    - Neon response caching & parallel-agent singleflight request deduplication
    """

    REGISTERED_PROVIDERS = tuple(PROVIDER_REGISTRY.keys())

    def __init__(self) -> None:
        self._state_lock = threading.Lock()
        self._rpm_windows: dict[str, deque[float]] = defaultdict(deque)
        self._circuits: dict[str, _CircuitState] = defaultdict(_CircuitState)
        self._inflight_lock = threading.Lock()
        self._inflight: dict[str, tuple[threading.Event, dict[str, Any]]] = {}
        self._fallback_reasons: dict[str, str] = {}

    def reset_runtime_guards(self) -> None:
        """Reset in-memory rate-limit windows, circuit breakers, and fallback notes (for tests)."""
        with self._state_lock:
            self._rpm_windows.clear()
            self._circuits.clear()
            self._fallback_reasons.clear()
        with self._inflight_lock:
            self._inflight.clear()

    def get_spec(self, provider: str) -> ProviderSpec:
        return PROVIDER_REGISTRY.get(
            provider,
            ProviderSpec(
                provider=provider,
                capability="unknown",
                cost_policy="unverified",
                free_verified=False,
                docs_url="",
                default_per_job_limit=0,
                description="Unregistered provider (disabled until free usage is verified).",
            ),
        )

    def get_monthly_limit(self, provider: str) -> int:
        settings = get_settings()
        mapping = {
            "tavily": settings.tavily_monthly_limit,
            "firecrawl": settings.firecrawl_monthly_limit,
            "groq": settings.groq_monthly_limit,
        }
        return mapping.get(provider, -1)

    def get_daily_limit(self, provider: str) -> int:
        settings = get_settings()
        mapping = {
            "tavily": settings.tavily_daily_limit,
            "firecrawl": settings.firecrawl_daily_limit,
            "groq": settings.groq_daily_limit,
        }
        return mapping.get(provider, -1)

    def get_per_job_limit(self, provider: str) -> int:
        settings = get_settings()
        spec = self.get_spec(provider)
        if spec.capability == "search":
            return settings.max_search_calls_per_job
        if spec.capability == "crawl":
            return settings.max_pages_per_job
        if spec.capability == "llm":
            return settings.max_llm_calls_per_job
        return spec.default_per_job_limit

    def get_rpm_limit(self, provider: str) -> int:
        settings = get_settings()
        if provider == "groq":
            return settings.groq_rpm_limit
        return settings.provider_default_rpm_limit

    def is_provider_allowed(self, provider: str) -> tuple[bool, str | None]:
        """Enforce FREE_ONLY_MODE, ALLOW_PAID_PROVIDERS=false, MAX_PAID_API_COST_USD=0, and verified free policy."""
        settings = get_settings()
        spec = self.get_spec(provider)
        if not spec.free_verified or spec.cost_policy in ("unverified", "unknown"):
            return False, f"Provider '{provider}' has unverified cost/free-tier status and is disabled by policy."
        if spec.cost_policy == "paid" and (
            settings.free_only_mode or not settings.allow_paid_providers or settings.max_paid_api_cost_usd <= 0
        ):
            return False, f"Paid provider '{provider}' blocked (FREE_ONLY_MODE=true, MAX_PAID_API_COST_USD=0)."
        if self.get_monthly_limit(provider) == 0 or self.get_daily_limit(provider) == 0:
            return False, "Monthly or daily limit is set to 0 (disabled)"
        return True, None

    def has_credentials(self, provider: str) -> bool:
        """Return whether required credentials or endpoint configuration are present."""
        settings = get_settings()
        if provider == "groq":
            return bool(settings.groq_free_tier_enabled and settings.groq_free_allowance_confirmed and settings.groq_api_key.strip())
        if provider == "sec_edgar":
            from app.services.providers.sec import authorized_user_agent
            return authorized_user_agent(settings.sec_edgar_user_agent)
        if provider == "tavily":
            return bool(settings.tavily_api_key.strip())
        if provider == "firecrawl":
            return bool(settings.firecrawl_api_key.strip())
        if provider == "duckduckgo":
            return bool(settings.enable_duckduckgo_fallback)
        if provider == "crawl4ai":
            return bool(settings.enable_crawl4ai)
        if provider == "playwright":
            return bool(settings.enable_playwright)
        if provider in ("wayback", "commoncrawl"):
            return bool(settings.enable_historical_checks)
        if provider == "companies_house":
            return bool(settings.companies_house_api_key.strip())
        if provider == "abr_au":
            return bool(settings.abr_guid.strip())
        if provider == "ca_orgbook":
            return bool(settings.enable_ca_orgbook)
        if provider == "gdelt":
            return bool(settings.enable_gdelt_news)
        if provider == "google_news":
            return bool(settings.enable_google_news)
        if provider == "serper":
            return bool(settings.serper_api_key.strip())
        if provider in ("greenhouse", "lever", "ashby"):
            return bool(settings.enable_public_job_boards)
        if provider == "mca_india":
            return bool(settings.data_gov_in_api_key.strip())
        if provider == "fca":
            return False
        return self.get_spec(provider).free_verified

    def is_provider_configured(self, provider: str) -> bool:
        allowed, _ = self.is_provider_allowed(provider)
        return allowed and self.has_credentials(provider)

    def record_fallback_reason(self, provider: str, reason: str) -> None:
        with self._state_lock:
            self._fallback_reasons[provider] = reason[:300]

    def get_fallback_reason(self, provider: str) -> str | None:
        with self._state_lock:
            return self._fallback_reasons.get(provider)

    def check_rate_limit(self, provider: str) -> tuple[bool, float]:
        """Enforce in-process sliding-window RPM limit for a provider."""
        rpm = self.get_rpm_limit(provider)
        if rpm <= 0:
            return True, 0.0
        now = time.monotonic()
        cutoff = now - 60.0
        with self._state_lock:
            dq = self._rpm_windows[provider]
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= rpm:
                retry_in = max(0.1, 60.0 - (now - dq[0]))
                return False, retry_in
            dq.append(now)
            return True, 0.0

    def is_circuit_open(self, provider: str) -> tuple[bool, str | None]:
        now = time.monotonic()
        with self._state_lock:
            st = self._circuits[provider]
            until = max(st.open_until, st.retry_after_until)
            if now < until:
                rem = round(until - now, 1)
                return True, f"{st.last_reason or 'Circuit open'} ({rem}s remaining)"
            return False, None

    def record_circuit_outcome(
        self,
        provider: str,
        *,
        success: bool,
        reason: str = "",
        retry_after_seconds: float | None = None,
    ) -> None:
        settings = get_settings()
        now = time.monotonic()
        with self._state_lock:
            st = self._circuits[provider]
            if success:
                st.consecutive_failures = 0
                st.open_until = 0.0
                st.retry_after_until = 0.0
                st.last_reason = ""
                return
            st.consecutive_failures += 1
            if reason:
                st.last_reason = reason[:240]
            if retry_after_seconds is not None and retry_after_seconds > 0:
                st.retry_after_until = max(st.retry_after_until, now + min(retry_after_seconds, 600.0))
            if st.consecutive_failures >= settings.provider_circuit_breaker_failures:
                st.open_until = max(st.open_until, now + settings.provider_circuit_breaker_cooldown_seconds)

    def execute_with_policy(
        self,
        provider: str,
        fn: Callable[[], T],
        *,
        max_retries: int | None = None,
    ) -> T:
        """
        Execute a provider network call under rate limiting, circuit breaker, Retry-After respect,
        and bounded exponential backoff.
        """
        settings = get_settings()
        allowed, reason = self.is_provider_allowed(provider)
        if not allowed:
            raise PermissionError(reason or f"Provider {provider} blocked by free-only policy")

        open_now, open_reason = self.is_circuit_open(provider)
        if open_now:
            self.record_fallback_reason(provider, open_reason or "Circuit breaker open")
            raise RuntimeError(f"Provider '{provider}' circuit open: {open_reason}")

        retries = settings.provider_max_retries if max_retries is None else max_retries
        last_exc: Exception | None = None

        for attempt in range(retries + 1):
            rl_ok, rl_wait = self.check_rate_limit(provider)
            if not rl_ok:
                self.record_circuit_outcome(provider, success=False, reason="Local RPM rate limit reached", retry_after_seconds=rl_wait)
                self.record_fallback_reason(provider, f"Local RPM limit reached ({rl_wait:.1f}s)")
                raise RuntimeError(f"Provider '{provider}' RPM limit exceeded")

            try:
                res = fn()
                self.record_circuit_outcome(provider, success=True)
                return res
            except httpx.HTTPStatusError as exc:
                last_exc = exc
                code = exc.response.status_code
                ra = parse_retry_after(exc.response.headers.get("Retry-After")) if exc.response is not None else None
                if code in (401, 403):
                    self.record_circuit_outcome(provider, success=False, reason=f"Auth error HTTP {code}")
                    self.record_fallback_reason(provider, f"HTTP {code} authentication/access error")
                    raise
                if code == 402:
                    self.record_circuit_outcome(provider, success=False, reason="Quota/credit limit HTTP 402", retry_after_seconds=300.0)
                    self.record_fallback_reason(provider, "HTTP 402 quota exhausted")
                    raise
                if code == 429 or code >= 500:
                    if ra is not None and ra > 8.0:
                        self.record_circuit_outcome(provider, success=False, reason=f"HTTP {code} Retry-After {ra:.0f}s", retry_after_seconds=ra)
                        self.record_fallback_reason(provider, f"HTTP {code} (Retry-After {ra:.0f}s)")
                        raise
                    self.record_circuit_outcome(provider, success=False, reason=f"HTTP {code}", retry_after_seconds=ra)
                    if attempt >= retries:
                        self.record_fallback_reason(provider, f"HTTP {code} after {attempt + 1} attempts")
                        raise
                    delay = ra if ra is not None else min(4.0, 0.4 * (2**attempt) + random.uniform(0.0, 0.25))
                    time.sleep(delay)
                    continue
                raise
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_exc = exc
                self.record_circuit_outcome(provider, success=False, reason=type(exc).__name__)
                if attempt >= retries:
                    self.record_fallback_reason(provider, f"{type(exc).__name__} after {attempt + 1} attempts")
                    raise
                time.sleep(min(3.0, 0.35 * (2**attempt) + random.uniform(0.0, 0.2)))

        assert last_exc is not None
        raise last_exc

    def run_singleflight(
        self,
        db: Session,
        *,
        provider: str,
        key_material: str,
        fetch_fn: Callable[[], dict[str, Any]],
    ) -> tuple[dict[str, Any], bool]:
        """
        Coalesce concurrent identical requests across parallel agents and reuse Neon cache.
        Returns (payload, was_cached_or_coalesced).
        """
        cached = self.get_cached(db, provider, key_material)
        if cached is not None:
            return cached, True

        skey = make_cache_key(provider, key_material)
        leader = False
        with self._inflight_lock:
            entry = self._inflight.get(skey)
            if entry is None:
                evt = threading.Event()
                box: dict[str, Any] = {}
                self._inflight[skey] = (evt, box)
                leader = True
            else:
                evt, box = entry

        if not leader:
            evt.wait(timeout=float(get_settings().provider_timeout_seconds + 5))
            if "error" in box:
                raise box["error"]
            if "data" in box:
                return box["data"], True
            return fetch_fn(), False

        try:
            data = fetch_fn()
            box["data"] = data
            return data, False
        except Exception as exc:
            box["error"] = exc
            raise
        finally:
            evt.set()
            with self._inflight_lock:
                self._inflight.pop(skey, None)

    def monthly_used(self, db: Session, provider: str, month_key: str | None = None) -> int:
        mk = month_key or current_month_key()
        used = db.scalar(
            select(func.coalesce(func.sum(ProviderUsageLog.units), 0)).where(
                ProviderUsageLog.provider == provider,
                ProviderUsageLog.month_key == mk,
                ProviderUsageLog.cached.is_(False),
                # Units include conservatively charged ambiguous requests.
            )
        )
        reserved = db.scalar(
            select(func.coalesce(func.sum(QuotaReservation.reserved_units), 0)).where(
                QuotaReservation.provider == provider,
                QuotaReservation.month_key == mk,
                QuotaReservation.status == "RESERVED",
            )
        )
        return int(used or 0) + int(reserved or 0)

    def daily_used(self, db: Session, provider: str) -> int:
        day_start = current_day_start()
        used = db.scalar(
            select(func.coalesce(func.sum(ProviderUsageLog.units), 0)).where(
                ProviderUsageLog.provider == provider,
                ProviderUsageLog.created_at >= day_start,
                ProviderUsageLog.cached.is_(False),
                # Units include conservatively charged ambiguous requests.
            )
        )
        reserved = db.scalar(
            select(func.coalesce(func.sum(QuotaReservation.reserved_units), 0)).where(
                QuotaReservation.provider == provider,
                QuotaReservation.created_at >= day_start,
                QuotaReservation.status == "RESERVED",
            )
        )
        return int(used or 0) + int(reserved or 0)

    def job_used(self, db: Session, provider: str, job_id: uuid.UUID | None) -> int:
        if job_id is None:
            return 0
        used = db.scalar(
            select(func.coalesce(func.sum(ProviderUsageLog.units), 0)).where(
                ProviderUsageLog.provider == provider,
                ProviderUsageLog.job_id == job_id,
                ProviderUsageLog.cached.is_(False),
                # Units include conservatively charged ambiguous requests.
            )
        )
        reserved = db.scalar(
            select(func.coalesce(func.sum(QuotaReservation.reserved_units), 0)).where(
                QuotaReservation.provider == provider,
                QuotaReservation.job_id == job_id,
                QuotaReservation.status == "RESERVED",
            )
        )
        return int(used or 0) + int(reserved or 0)

    def total_job_live_calls(self, db: Session, job_id: uuid.UUID | None) -> int:
        if job_id is None:
            return 0
        used = db.scalar(
            select(func.count(ProviderUsageLog.id)).where(
                ProviderUsageLog.job_id == job_id,
                ProviderUsageLog.cached.is_(False),
            )
        )
        in_flight = db.scalar(
            select(func.count(QuotaReservation.id)).where(
                QuotaReservation.job_id == job_id,
                QuotaReservation.status == "RESERVED",
            )
        )
        return int(used or 0) + int(in_flight or 0)

    def monthly_cache_hits(self, db: Session, provider: str, month_key: str | None = None) -> int:
        mk = month_key or current_month_key()
        hits = db.scalar(
            select(func.count(ProviderUsageLog.id)).where(
                ProviderUsageLog.provider == provider,
                ProviderUsageLog.month_key == mk,
                ProviderUsageLog.cached.is_(True),
            )
        )
        return int(hits or 0)

    @contextmanager
    def _ledger_session(self, db: Session) -> Iterator[Session]:
        """
        Short transaction for quota, usage, health and cache rows, separate from the caller's.

        It commits before the external call starts, so the per-provider advisory lock is never held
        across the network, and an agent rollback cannot erase usage that really happened.
        Non-Session handles (offline harness stubs) are used directly.
        """
        if not isinstance(db, Session):
            yield db
            return
        bind = db.info.get("transactional_bind") or db.get_bind()  # the advisory lock needs a real transaction
        with Session(bind=bind, autoflush=False, expire_on_commit=False) as ledger:
            yield ledger
            ledger.commit()

    def reserve_quota(
        self,
        db: Session,
        provider: str,
        job_id: uuid.UUID | None = None,
        units: int = 1,
    ) -> QuotaReservation | None:
        """
        Atomically enforce free-only policy + per-job, daily, and monthly budgets in Neon
        before an external request is made.
        """
        allowed, reason = self.is_provider_allowed(provider)
        if not allowed:
            if reason:
                self.record_fallback_reason(provider, reason)
            return None

        open_now, open_reason = self.is_circuit_open(provider)
        if open_now:
            self.record_fallback_reason(provider, open_reason or "Circuit breaker open")
            return None

        with self._ledger_session(db) as ledger:
            return self._reserve_locked(ledger, provider, job_id=job_id, units=units)

    def _reserve_locked(
        self, db: Session, provider: str, *, job_id: uuid.UUID | None, units: int
    ) -> QuotaReservation | None:
        settings = get_settings()
        m_limit = self.get_monthly_limit(provider)
        d_limit = self.get_daily_limit(provider)
        j_limit = self.get_per_job_limit(provider)
        mk = current_month_key()

        if db.get_bind().dialect.name == "postgresql":
            db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"ve-quota:{provider}:{mk}"})

        if job_id is not None and settings.max_provider_calls_per_job > 0:
            if self.total_job_live_calls(db, job_id) + units > settings.max_provider_calls_per_job:
                self.record_fallback_reason(provider, f"Per-job global provider budget ({settings.max_provider_calls_per_job}) reached")
                return None

        if job_id is not None and j_limit > 0:
            if self.job_used(db, provider, job_id) + units > j_limit:
                self.record_fallback_reason(provider, f"Per-job quota ({j_limit}) reached")
                return None

        if d_limit > 0 and self.daily_used(db, provider) + units > d_limit:
            self.record_fallback_reason(provider, f"Daily quota ({d_limit}) reached")
            return None

        if m_limit > 0:
            if self.monthly_used(db, provider, mk) + units > m_limit:
                self.record_fallback_reason(provider, f"Monthly quota ({m_limit}) reached")
                return None
            health = db.scalar(select(ProviderHealth).where(ProviderHealth.provider == provider))
            if health and health.status == "QUOTA_EXCEEDED":
                checked_at = health.checked_at
                if checked_at.tzinfo is None:
                    checked_at = checked_at.replace(tzinfo=timezone.utc)
                if datetime.now(timezone.utc) - checked_at < timedelta(minutes=5):
                    self.record_fallback_reason(provider, "Provider health reported QUOTA_EXCEEDED")
                    return None

        res = QuotaReservation(
            provider=provider,
            month_key=mk,
            job_id=job_id,
            reserved_units=units,
            consumed_units=0,
            status="RESERVED",
        )
        db.add(res)
        db.flush()
        return res

    def finalize_reservation(
        self,
        db: Session,
        reservation: QuotaReservation | None,
        *,
        provider: str,
        operation: str,
        job_id: uuid.UUID | None,
        success: bool,
        latency_ms: int | None = None,
        cached: bool = False,
        error: str | None = None,
        affect_health: bool = True,
        units_used: int | None = None,
        retry_after_seconds: float | None = None,
    ) -> None:
        mk = reservation.month_key if reservation is not None else current_month_key()
        actual_units = 0
        if reservation is not None:
            if not cached and (success or provider in ("tavily", "groq")):
                actual_units = max(1, units_used if units_used is not None else reservation.reserved_units)
                reservation.status = "CONSUMED"
                reservation.consumed_units = actual_units
            else:
                reservation.status = "RELEASED"
                reservation.consumed_units = 0
        elif success and not cached:
            actual_units = max(1, units_used if units_used is not None else 1)

        log = ProviderUsageLog(
            provider=provider,
            operation=operation,
            job_id=job_id,
            month_key=mk,
            units=actual_units if not cached else 0,
            success=success,
            latency_ms=latency_ms,
            cached=cached,
            error=error,
        )
        health: tuple[str, str] | None = None
        if cached or not affect_health:
            pass
        elif success:
            health = ("ENABLED", "OK")
            self.record_circuit_outcome(provider, success=True)
        else:
            err_text = error or "Request failed"
            health = ("QUOTA_EXCEEDED" if any(c in err_text for c in ("402", "429")) else "ERROR", err_text)
            self.record_circuit_outcome(provider, success=False, reason=err_text, retry_after_seconds=retry_after_seconds)
            self.record_fallback_reason(provider, err_text)

        with self._ledger_session(db) as ledger:
            if isinstance(reservation, QuotaReservation) and ledger is not db:
                ledger.merge(reservation)
            ledger.add(log)
            if health is not None:
                self._write_health(ledger, provider=provider, status=health[0], detail=health[1], latency_ms=latency_ms)
            ledger.flush()

    def get_cached(self, db: Session, provider: str, key_material: str) -> dict[str, Any] | None:
        ck = make_cache_key(provider, key_material)
        now = datetime.now(timezone.utc)
        row = db.scalar(select(SourceFetch).where(SourceFetch.cache_key == ck))
        if row is None:
            return None
        expires = row.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        if expires < now:
            return None
        return row.content_json

    def put_cached(
        self,
        db: Session,
        provider: str,
        key_material: str,
        url_or_query: str,
        content: dict[str, Any],
        ttl_seconds: int,
        status_code: int = 200,
    ) -> None:
        """Best-effort cache write; a concurrent insert of the same key must not fail the caller's research."""
        try:
            with self._ledger_session(db) as ledger:
                self._write_cache(ledger, provider, key_material, url_or_query, content, ttl_seconds, status_code)
        except IntegrityError:
            logger.info("Cache entry for %s was written concurrently; keeping the other copy", provider)

    def _write_cache(
        self,
        db: Session,
        provider: str,
        key_material: str,
        url_or_query: str,
        content: dict[str, Any],
        ttl_seconds: int,
        status_code: int,
    ) -> None:
        ck = make_cache_key(provider, key_material)
        expires = datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)
        existing = db.scalar(select(SourceFetch).where(SourceFetch.cache_key == ck))
        if existing is not None:
            existing.content_json = content
            existing.status_code = status_code
            existing.expires_at = expires
        else:
            db.add(
                SourceFetch(
                    cache_key=ck,
                    provider=provider,
                    url_or_query=url_or_query[:1024],
                    status_code=status_code,
                    content_json=content,
                    expires_at=expires,
                )
            )
        db.flush()

    def record_health(
        self,
        db: Session,
        *,
        provider: str,
        status: str,
        detail: str,
        latency_ms: int | None = None,
    ) -> None:
        with self._ledger_session(db) as ledger:
            self._write_health(ledger, provider=provider, status=status, detail=detail, latency_ms=latency_ms)

    def _write_health(
        self, db: Session, *, provider: str, status: str, detail: str, latency_ms: int | None
    ) -> None:
        row = db.scalar(select(ProviderHealth).where(ProviderHealth.provider == provider))
        now = datetime.now(timezone.utc)
        if row is None:
            row = ProviderHealth(
                provider=provider,
                status=status,
                detail=detail[:500],
                latency_ms=latency_ms,
                checked_at=now,
            )
            db.add(row)
        else:
            row.status = status
            row.detail = detail[:500]
            row.latency_ms = latency_ms
            row.checked_at = now
        db.flush()

    def get_all_providers_status(self, db: Session, *, force_probe: bool = False) -> list[dict[str, Any]]:
        """Evaluate configuration, free-only policy, daily/monthly budgets, cache hits, and live health."""
        settings = get_settings()
        results: list[dict[str, Any]] = []
        now = datetime.now(timezone.utc)
        for prov in self.REGISTERED_PROVIDERS:
            spec = self.get_spec(prov)
            m_limit = self.get_monthly_limit(prov)
            d_limit = self.get_daily_limit(prov)
            j_limit = self.get_per_job_limit(prov)
            allowed, policy_reason = self.is_provider_allowed(prov)
            has_creds = self.has_credentials(prov)
            configured = allowed and has_creds
            m_used = self.monthly_used(db, prov)
            d_used = self.daily_used(db, prov)
            cache_hits = self.monthly_cache_hits(db, prov)
            disabled_reason: str | None = None

            if not spec.free_verified or spec.cost_policy in ("unverified", "unknown"):
                status = "DISABLED"
                detail = policy_reason or "Free usage unverified; disabled by policy"
                disabled_reason = detail
                self.record_health(db, provider=prov, status=status, detail=detail, latency_ms=0)
            elif m_limit == 0 or d_limit == 0:
                status = "DISABLED"
                detail = (
                    "API key configured, but monthly limit is set to 0 (disabled)"
                    if has_creds
                    else "Monthly limit set to 0 (disabled to prevent paid usage)"
                )
                disabled_reason = detail
                self.record_health(db, provider=prov, status=status, detail=detail, latency_ms=0)
            elif not has_creds:
                status = "DISABLED"
                if prov == "groq":
                    detail = "Groq disabled, free allowance unconfirmed, or GROQ_API_KEY missing"
                elif prov in ("crawl4ai", "playwright", "wayback", "commoncrawl", "duckduckgo"):
                    detail = f"Optional provider '{prov}' disabled by configuration flag"
                else:
                    detail = "Credentials or base URL missing"
                disabled_reason = detail
                self.record_health(db, provider=prov, status=status, detail=detail, latency_ms=0)
            elif (m_limit > 0 and m_used >= m_limit) or (d_limit > 0 and d_used >= d_limit):
                status = "QUOTA_EXCEEDED"
                detail = (
                    f"Daily quota exhausted ({d_used}/{d_limit})"
                    if (d_limit > 0 and d_used >= d_limit)
                    else f"Local monthly quota exhausted ({m_used}/{m_limit})"
                )
                self.record_health(db, provider=prov, status=status, detail=detail, latency_ms=0)
            else:
                existing = db.scalar(select(ProviderHealth).where(ProviderHealth.provider == prov))
                checked_at = existing.checked_at if existing else None
                if checked_at and checked_at.tzinfo is None:
                    checked_at = checked_at.replace(tzinfo=timezone.utc)
                fresh_valid = (
                    existing is not None
                    and existing.status in ("ENABLED", "ERROR", "QUOTA_EXCEEDED", "HEALTHY", "DEGRADED")
                    and checked_at is not None
                    and (now - checked_at) < timedelta(minutes=5)
                )
                if force_probe or (prov in ("tavily", "firecrawl") and not fresh_valid):
                    t0 = time.perf_counter()
                    status, detail = self._live_probe(prov, settings)
                    lat = int((time.perf_counter() - t0) * 1000)
                    self.record_health(db, provider=prov, status=status, detail=detail, latency_ms=lat)
                elif fresh_valid and existing is not None:
                    status = "ENABLED" if existing.status == "HEALTHY" else ("ERROR" if existing.status == "DEGRADED" else existing.status)
                    detail = existing.detail
                else:
                    status = "UNVERIFIED"
                    detail = "No recent successful connectivity check"

            circuit_open, circuit_reason = self.is_circuit_open(prov)
            row = db.scalar(select(ProviderHealth).where(ProviderHealth.provider == prov))
            m_remaining = max(0, m_limit - m_used) if m_limit > 0 else None
            d_remaining = max(0, d_limit - d_used) if d_limit > 0 else None
            results.append(
                {
                    "provider": prov,
                    "capability": spec.capability,
                    "cost_policy": spec.cost_policy,
                    "free_verified": spec.free_verified,
                    "docs_url": spec.docs_url,
                    "configured": configured,
                    "monthly_limit": m_limit,
                    "monthly_limit_meaning": (
                        "disabled" if m_limit == 0 else ("unlimited" if m_limit == -1 else f"{m_limit}/month")
                    ),
                    "monthly_used": m_used,
                    "monthly_remaining": m_remaining,
                    "daily_limit": d_limit,
                    "daily_used": d_used,
                    "daily_remaining": d_remaining,
                    "per_job_limit": j_limit,
                    "cache_hits": cache_hits,
                    "circuit_state": "OPEN" if circuit_open else "CLOSED",
                    "disabled_reason": disabled_reason,
                    "fallback_reason": circuit_reason or self.get_fallback_reason(prov),
                    "status": status,
                    "detail": detail,
                    "latency_ms": row.latency_ms if row else None,
                    "checked_at": row.checked_at.isoformat() if row else None,
                }
            )
        return results

    def probe_all_health(self, db: Session) -> list[dict[str, Any]]:
        """Perform real lightweight health/configuration probes for all registered providers."""
        return self.get_all_providers_status(db, force_probe=True)

    def _live_probe(self, provider: str, settings: Any) -> tuple[str, str]:
        try:
            with httpx.Client(timeout=5.0, trust_env=False) as client:
                if provider == "groq":
                    r = client.get(
                        "https://api.groq.com/openai/v1/models",
                        headers={"Authorization": f"Bearer {settings.groq_api_key.strip()}"},
                    )
                    if r.status_code in (401, 403):
                        return "ERROR", f"Authentication failed (HTTP {r.status_code})"
                    if r.status_code == 429:
                        return "QUOTA_EXCEEDED", "Groq rate/quota limit exceeded (HTTP 429)"
                    return ("ENABLED" if r.is_success else "ERROR", f"HTTP {r.status_code}")
                if provider == "tavily":
                    r = client.get(
                        "https://api.tavily.com/usage",
                        headers={"Authorization": f"Bearer {settings.tavily_api_key.strip()}"},
                    )
                    return self._interpret_tavily_probe(r)
                if provider == "firecrawl":
                    r = client.get(
                        "https://api.firecrawl.dev/v2/team/credit-usage",
                        headers={"Authorization": f"Bearer {settings.firecrawl_api_key.strip()}"},
                    )
                    return self._interpret_firecrawl_probe(r)
                if provider == "gleif":
                    r = client.get("https://api.gleif.org/api/v1/lei-records?page[size]=1")
                    return ("ENABLED" if r.is_success else "ERROR", f"HTTP {r.status_code}")
        except Exception as exc:
            return "ERROR", f"Connection failed: {type(exc).__name__}"
        return "UNVERIFIED", "Availability is measured during research requests"

    @staticmethod
    def _interpret_tavily_probe(resp: Any) -> tuple[str, str]:
        if resp.status_code in (401, 403):
            return "ERROR", f"Authentication failed (HTTP {resp.status_code})"
        if resp.status_code == 429:
            return "QUOTA_EXCEEDED", "Quota or rate limit exceeded (HTTP 429)"
        if resp.status_code >= 400:
            return "ERROR", f"Tavily API error (HTTP {resp.status_code})"
        data = resp.json() if resp.content else {}
        acct = data.get("account") or {}
        key_info = data.get("key") or {}
        plan_limit = acct.get("plan_limit")
        plan_usage = acct.get("plan_usage") or 0
        key_limit = key_info.get("limit")
        key_usage = key_info.get("usage") or 0
        if (plan_limit is not None and plan_usage >= plan_limit) or (key_limit is not None and key_usage >= key_limit):
            return "QUOTA_EXCEEDED", f"Tavily API quota exhausted ({plan_usage}/{plan_limit})"
        plan_name = acct.get("current_plan") or "Active"
        if plan_limit is not None:
            return "ENABLED", f"Authenticated ({plan_name}, {max(0, plan_limit - plan_usage)} credits remaining)"
        return "ENABLED", f"Authenticated ({plan_name})"

    @staticmethod
    def _interpret_firecrawl_probe(resp: Any) -> tuple[str, str]:
        if resp.status_code in (401, 403):
            return "ERROR", f"Authentication failed (HTTP {resp.status_code})"
        if resp.status_code in (402, 429):
            return "QUOTA_EXCEEDED", f"Firecrawl quota exceeded (HTTP {resp.status_code})"
        if resp.status_code >= 400:
            return "ERROR", f"Firecrawl API error (HTTP {resp.status_code})"
        data = (resp.json() if resp.content else {}).get("data") or {}
        remaining = data.get("remainingCredits")
        plan_credits = data.get("planCredits")
        if remaining is not None and remaining <= 0:
            return "QUOTA_EXCEEDED", f"Firecrawl credits exhausted (0/{plan_credits or 0} remaining)"
        if remaining is not None:
            return "ENABLED", f"Authenticated ({remaining} credits remaining)"
        return "ENABLED", "Authenticated"


provider_manager = ProviderManager()
