from __future__ import annotations

import hashlib
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.models import ProviderHealth, ProviderUsageLog, QuotaReservation, SourceFetch

logger = get_logger(__name__)


def current_month_key() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def make_cache_key(provider: str, key_material: str) -> str:
    digest = hashlib.sha256(f"{provider}:{key_material}".encode("utf-8")).hexdigest()
    return f"{provider}:{digest}"


class ProviderManager:
    """Centralized provider quota, caching, usage logging, and health manager."""

    REGISTERED_PROVIDERS = (
        "tavily",
        "searxng",
        "duckduckgo",
        "firecrawl",
        "http_crawler",
        "rdap_dns_tls",
        "companies_house",
        "sec_edgar",
        "gleif",
        "fca",
    )

    def get_monthly_limit(self, provider: str) -> int:
        settings = get_settings()
        mapping = {
            "tavily": settings.tavily_monthly_limit,
            "firecrawl": settings.firecrawl_monthly_limit,
        }
        return mapping.get(provider, -1)  # free open providers default to unlimited (-1)

    def has_credentials(self, provider: str) -> bool:
        """Return whether required credentials or endpoint configuration are present."""
        settings = get_settings()
        if provider == "tavily":
            return bool(settings.tavily_api_key.strip())
        if provider == "firecrawl":
            return bool(settings.firecrawl_api_key.strip())
        if provider == "searxng":
            return bool(settings.searxng_base_url.strip())
        if provider == "companies_house":
            return bool(settings.companies_house_api_key.strip())
        if provider == "fca":
            return False
        return True

    def is_provider_configured(self, provider: str) -> bool:
        return self.has_credentials(provider) and self.get_monthly_limit(provider) != 0

    def monthly_used(self, db: Session, provider: str, month_key: str | None = None) -> int:
        mk = month_key or current_month_key()
        used = db.scalar(
            select(func.coalesce(func.sum(ProviderUsageLog.units), 0)).where(
                ProviderUsageLog.provider == provider,
                ProviderUsageLog.month_key == mk,
                ProviderUsageLog.cached.is_(False),
                ProviderUsageLog.success.is_(True),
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

    def reserve_quota(
        self,
        db: Session,
        provider: str,
        job_id: uuid.UUID | None = None,
        units: int = 1,
    ) -> QuotaReservation | None:
        """
        Reserve monthly quota units.
        limit == 0 -> DISABLED (returns None, never allows request).
        limit == -1 -> UNLIMITED (returns reservation without cap).
        limit > 0 -> enforces monthly cap.
        """
        limit = self.get_monthly_limit(provider)
        if limit == 0:
            return None
        mk = current_month_key()
        if limit > 0:
            if db.get_bind().dialect.name == "postgresql":
                db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"ve-quota:{provider}:{mk}"})
            current = self.monthly_used(db, provider, mk)
            if current + units > limit:
                return None
            health = db.scalar(select(ProviderHealth).where(ProviderHealth.provider == provider))
            if health and health.status == "QUOTA_EXCEEDED":
                checked_at = health.checked_at
                if checked_at.tzinfo is None:
                    checked_at = checked_at.replace(tzinfo=timezone.utc)
                if datetime.now(timezone.utc) - checked_at < timedelta(minutes=5):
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
    ) -> None:
        mk = reservation.month_key if reservation is not None else current_month_key()
        if reservation is not None:
            if success and not cached:
                reservation.status = "CONSUMED"
                reservation.consumed_units = reservation.reserved_units
            else:
                reservation.status = "RELEASED"
                reservation.consumed_units = 0

        log = ProviderUsageLog(
            provider=provider,
            operation=operation,
            job_id=job_id,
            month_key=mk,
            units=(reservation.reserved_units if reservation is not None else 1) if success and not cached else 0,
            success=success,
            latency_ms=latency_ms,
            cached=cached,
            error=error,
        )
        db.add(log)
        if cached:
            db.flush()
            return
        if success:
            runtime_status = "ENABLED"
            runtime_detail = "OK"
        else:
            err_text = error or "Request failed"
            runtime_status = "QUOTA_EXCEEDED" if any(c in err_text for c in ("402", "429")) else "ERROR"
            runtime_detail = err_text
        self.record_health(
            db,
            provider=provider,
            status=runtime_status,
            detail=runtime_detail,
            latency_ms=latency_ms,
        )
        db.flush()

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
        """Evaluate configuration, quota, and live connectivity status for all registered providers."""
        settings = get_settings()
        results: list[dict[str, Any]] = []
        now = datetime.now(timezone.utc)
        for prov in self.REGISTERED_PROVIDERS:
            limit = self.get_monthly_limit(prov)
            has_creds = self.has_credentials(prov)
            configured = has_creds and limit != 0
            used = self.monthly_used(db, prov)

            if limit == 0:
                status = "DISABLED"
                detail = (
                    "API key configured, but monthly limit is set to 0 (disabled)"
                    if has_creds
                    else "Monthly limit set to 0 (disabled to prevent paid usage)"
                )
                self.record_health(db, provider=prov, status=status, detail=detail, latency_ms=0)
            elif not has_creds:
                status = "DISABLED"
                detail = "No FCA lookup is implemented" if prov == "fca" else "Credentials or base URL missing"
                self.record_health(db, provider=prov, status=status, detail=detail, latency_ms=0)
            elif limit > 0 and used >= limit:
                status = "QUOTA_EXCEEDED"
                detail = f"Local monthly quota exhausted ({used}/{limit})"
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

            row = db.scalar(select(ProviderHealth).where(ProviderHealth.provider == prov))
            results.append(
                {
                    "provider": prov,
                    "configured": configured,
                    "monthly_limit": limit,
                    "monthly_limit_meaning": (
                        "disabled" if limit == 0 else ("unlimited" if limit == -1 else f"{limit}/month")
                    ),
                    "monthly_used": used,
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
        import httpx

        try:
            with httpx.Client(timeout=5.0) as client:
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
                if provider == "searxng" and settings.searxng_base_url.strip():
                    r = client.get(settings.searxng_base_url.strip().rstrip("/") + "/healthz")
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
