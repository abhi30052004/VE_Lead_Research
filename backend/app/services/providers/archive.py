from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import validate_url_ssrf
from app.services.providers.manager import provider_manager

logger = get_logger(__name__)


@dataclass
class HistoricalArchiveResult:
    domain: str
    wayback_available: bool = False
    wayback_snapshot_url: str | None = None
    wayback_latest_timestamp: str | None = None
    wayback_earliest_timestamp: str | None = None
    commoncrawl_available: bool = False
    commoncrawl_collection: str | None = None
    commoncrawl_sample_count: int = 0
    limitations: list[str] = field(default_factory=list)


def _fetch_wayback_status(clean_domain: str, timeout: int) -> dict[str, Any]:
    """Query Internet Archive Wayback Availability & bounded CDX summary politely."""
    headers = {"User-Agent": "VELeadResearchBot/1.0 (+https://virtualemployee.com; public-archive-check)"}
    out: dict[str, Any] = {
        "available": False,
        "snapshot_url": None,
        "latest_ts": None,
        "earliest_ts": None,
    }
    with httpx.Client(timeout=min(8, timeout), follow_redirects=False, trust_env=False, headers=headers) as client:
        avail_url = "https://archive.org/wayback/available"
        validate_url_ssrf(avail_url, resolve_dns=False)
        resp = client.get(avail_url, params={"url": clean_domain})
        resp.raise_for_status()
        if len(resp.content) <= 500_000:
            snap = ((resp.json().get("archived_snapshots") or {}).get("closest")) or {}
            if snap.get("available"):
                out["available"] = True
                snap_url = str(snap.get("url") or "").strip()
                if snap_url.startswith(("http://", "https://")):
                    out["snapshot_url"] = snap_url
                out["latest_ts"] = str(snap.get("timestamp") or "")[:14] or None

        cdx_url = "https://web.archive.org/cdx/search/cdx"
        validate_url_ssrf(cdx_url, resolve_dns=False)
        try:
            cdx = client.get(
                cdx_url,
                params={
                    "url": clean_domain,
                    "output": "json",
                    "limit": 3,
                    "fl": "timestamp,statuscode",
                    "filter": "statuscode:200",
                    "collapse": "timestamp:4",
                },
            )
        except httpx.TransportError:  # only the first-copy year is lost; the answer above still stands
            if not out["available"]:
                raise
            return out
        if cdx.status_code == 200 and len(cdx.content) <= 500_000:
            rows = cdx.json()
            if isinstance(rows, list) and len(rows) > 1:
                timestamps = [str(r[0])[:14] for r in rows[1:] if isinstance(r, list) and r]
                if timestamps:
                    out["available"] = True
                    out["earliest_ts"] = min(timestamps)
                    out["latest_ts"] = out["latest_ts"] or max(timestamps)
    return out


def _fetch_commoncrawl_status(clean_domain: str, timeout: int, collinfo: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Query the latest Common Crawl index politely with strict User-Agent & bounded limit."""
    headers = {"User-Agent": "VELeadResearchBot/1.0 (+https://virtualemployee.com; public-archive-check)"}
    out: dict[str, Any] = {"available": False, "collection": None, "sample_count": 0}
    with httpx.Client(timeout=min(8, timeout), follow_redirects=False, trust_env=False, headers=headers) as client:
        collections = collinfo
        fetched: list[dict[str, Any]] | None = None
        if not collections:
            coll_url = "https://index.commoncrawl.org/collinfo.json"
            validate_url_ssrf(coll_url, resolve_dns=False)
            r_coll = client.get(coll_url)
            r_coll.raise_for_status()
            if len(r_coll.content) <= 1_000_000:
                collections = r_coll.json()
                if isinstance(collections, list):
                    fetched = collections[:3]
        if not isinstance(collections, list) or not collections:
            return out
        latest = collections[0]
        cdx_api = str(latest.get("cdx-api") or "").strip()
        coll_id = str(latest.get("id") or "").strip() or None
        if not cdx_api:
            return out
        validate_url_ssrf(cdx_api, resolve_dns=False)
        resp = client.get(cdx_api, params={"url": f"{clean_domain}/*", "output": "json", "limit": 5})
        if resp.status_code == 404:
            return {"available": False, "collection": coll_id, "sample_count": 0, "fetched_collections": fetched}
        resp.raise_for_status()
        lines = [ln for ln in resp.text.splitlines() if ln.strip()]
        parsed_count = 0
        for ln in lines[:5]:
            try:
                json.loads(ln)
                parsed_count += 1
            except Exception:
                continue
        return {
            "available": parsed_count > 0,
            "collection": coll_id,
            "sample_count": parsed_count,
            "fetched_collections": fetched,
        }


def check_historical_website(
    db: Session,
    domain: str,
    *,
    job_id: uuid.UUID | None = None,
) -> HistoricalArchiveResult:
    """
    Optional historical website check via Internet Archive Wayback Machine and Common Crawl,
    respecting rate limits, usage terms, Retry-After, and Neon TTL caching.
    """
    settings = get_settings()
    clean_domain = (domain or "").strip().lower().removeprefix("www.")
    if not clean_domain:
        return HistoricalArchiveResult(domain="", limitations=["Empty domain supplied for historical archive check."])

    if not settings.enable_historical_checks:
        return HistoricalArchiveResult(
            domain=clean_domain,
            limitations=["Historical archive checks (Wayback/Common Crawl) are disabled by configuration."],
        )

    cached = provider_manager.get_cached(db, "wayback", f"archive:{clean_domain}")
    if cached is not None:
        provider_manager.finalize_reservation(
            db, None, provider="wayback", operation="archive", job_id=job_id, success=True, cached=True
        )
        return HistoricalArchiveResult(**cached)

    result = HistoricalArchiveResult(domain=clean_domain)

    # 1. Internet Archive Wayback check
    if provider_manager.is_provider_configured("wayback"):
        res_wb = provider_manager.reserve_quota(db, "wayback", job_id=job_id, units=1)
        if res_wb is not None:
            t0 = time.perf_counter()
            try:
                wb = provider_manager.execute_with_policy(
                    "wayback",
                    lambda: _fetch_wayback_status(clean_domain, settings.provider_timeout_seconds),
                )
                lat = int((time.perf_counter() - t0) * 1000)
                provider_manager.finalize_reservation(db, res_wb, provider="wayback", operation="archive", job_id=job_id, success=True, latency_ms=lat)
                result.wayback_available = bool(wb.get("available"))
                result.wayback_snapshot_url = wb.get("snapshot_url")
                result.wayback_latest_timestamp = wb.get("latest_ts")
                result.wayback_earliest_timestamp = wb.get("earliest_ts")
            except Exception as exc:
                lat = int((time.perf_counter() - t0) * 1000)
                provider_manager.finalize_reservation(db, res_wb, provider="wayback", operation="archive", job_id=job_id, success=False, latency_ms=lat, error=str(exc))
                result.limitations.append(f"Wayback check unavailable: {exc}")

    # 2. Common Crawl index check
    if provider_manager.is_provider_configured("commoncrawl"):
        collinfo_cached = provider_manager.get_cached(db, "commoncrawl", "__collinfo__")
        collinfo_list = collinfo_cached.get("collections") if isinstance(collinfo_cached, dict) else None
        res_cc = provider_manager.reserve_quota(db, "commoncrawl", job_id=job_id, units=1)
        if res_cc is not None:
            t0 = time.perf_counter()
            try:
                cc = provider_manager.execute_with_policy(
                    "commoncrawl",
                    lambda: _fetch_commoncrawl_status(clean_domain, settings.provider_timeout_seconds, collinfo=collinfo_list),
                )
                lat = int((time.perf_counter() - t0) * 1000)
                provider_manager.finalize_reservation(db, res_cc, provider="commoncrawl", operation="archive", job_id=job_id, success=True, latency_ms=lat)
                if cc.get("fetched_collections"):
                    provider_manager.put_cached(
                        db,
                        "commoncrawl",
                        "__collinfo__",
                        "https://index.commoncrawl.org/collinfo.json",
                        {"collections": cc["fetched_collections"]},
                        settings.cache_ttl_archive_seconds,
                    )
                result.commoncrawl_available = bool(cc.get("available"))
                result.commoncrawl_collection = cc.get("collection")
                result.commoncrawl_sample_count = int(cc.get("sample_count") or 0)
            except Exception as exc:
                lat = int((time.perf_counter() - t0) * 1000)
                provider_manager.finalize_reservation(db, res_cc, provider="commoncrawl", operation="archive", job_id=job_id, success=False, latency_ms=lat, error=str(exc))
                result.limitations.append(f"Common Crawl check unavailable: {exc}")

    provider_manager.put_cached(
        db,
        "wayback",
        f"archive:{clean_domain}",
        clean_domain,
        result.__dict__,
        settings.cache_ttl_archive_seconds,
    )
    return result
