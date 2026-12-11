from __future__ import annotations

import hashlib
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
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

    def get_monthly_limit(self, provider: str) -> int:
        settings = get_settings()
        mapping = {
            "tavily": settings.tavily_monthly_limit,
            "firecrawl": settings.firecrawl_monthly_limit,
        }
        return mapping.get(provider, -1)  # free open providers default to unlimited (-1)

    def is_provider_configured(self, provider: str) -> bool:
        settings = get_settings()
        if provider == "tavily":
            return bool(settings.tavily_api_key) and settings.tavily_monthly_limit != 0
        if provider == "firecrawl":
            return bool(settings.firecrawl_api_key) and settings.firecrawl_monthly_limit != 0
        if provider == "searxng":
            return bool(settings.searxng_base_url)
        if provider == "companies_house":
            return bool(settings.companies_house_api_key)
        return True  # free fallbacks (http_crawler, duckduckgo, rdap, dns_tls, sec_edgar, gleif, fca)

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
            current = self.monthly_used(db, provider, mk)
            if current + units > limit:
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
        mk = current_month_key()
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
            units=1 if (success and not cached) else 0,
            success=success,
            latency_ms=latency_ms,
            cached=cached,
            error=error,
        )
        db.add(log)
        self.record_health(
            db,
            provider=provider,
            status="HEALTHY" if success else "DEGRADED",
            detail="OK" if success else (error or "Request failed"),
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

    def probe_all_health(self, db: Session) -> list[dict[str, Any]]:
        """Perform real lightweight health/configuration probes for all registered providers."""
        settings = get_settings()
        providers = [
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
        ]
        results: list[dict[str, Any]] = []
        for prov in providers:
            limit = self.get_monthly_limit(prov)
            configured = self.is_provider_configured(prov)
            if prov in ("tavily", "firecrawl") and limit == 0:
                status = "DISABLED"
                detail = f"Monthly limit set to 0 (disabled to prevent paid usage)"
                self.record_health(db, provider=prov, status=status, detail=detail, latency_ms=0)
            elif not configured:
                status = "UNAVAILABLE"
                detail = "Optional credentials/URL not configured; free fallback active"
                self.record_health(db, provider=prov, status=status, detail=detail, latency_ms=0)
            else:
                # Live lightweight probe where safe, otherwise mark ready
                t0 = time.perf_counter()
                status, detail = self._live_probe(prov, settings)
                lat = int((time.perf_counter() - t0) * 1000)
                self.record_health(db, provider=prov, status=status, detail=detail, latency_ms=lat)

            row = db.scalar(select(ProviderHealth).where(ProviderHealth.provider == prov))
            used = self.monthly_used(db, prov)
            results.append(
                {
                    "provider": prov,
                    "configured": configured,
                    "monthly_limit": limit,
                    "monthly_limit_meaning": (
                        "disabled" if limit == 0 else ("unlimited" if limit == -1 else f"{limit}/month")
                    ),
                    "monthly_used": used,
                    "status": row.status if row else "UNKNOWN",
                    "detail": row.detail if row else "",
                    "latency_ms": row.latency_ms if row else None,
                    "checked_at": row.checked_at.isoformat() if row else None,
                }
            )
        return results

    def _live_probe(self, provider: str, settings: Any) -> tuple[str, str]:
        import httpx

        try:
            with httpx.Client(timeout=3.0) as client:
                if provider == "gleif":
                    r = client.get("https://api.gleif.org/api/v1/lei-records?page[size]=1")
                    return ("HEALTHY", f"HTTP {r.status_code}") if r.status_code < 500 else ("DEGRADED", f"HTTP {r.status_code}")
                if provider == "searxng" and settings.searxng_base_url:
                    r = client.get(settings.searxng_base_url.rstrip("/") + "/healthz")
                    return ("HEALTHY", f"HTTP {r.status_code}") if r.status_code < 500 else ("DEGRADED", f"HTTP {r.status_code}")
        except Exception as exc:
            return "DEGRADED", f"Probe unreachable: {type(exc).__name__}"
        return "HEALTHY", "Configured and ready"


provider_manager = ProviderManager()
