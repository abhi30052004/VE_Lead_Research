from __future__ import annotations

import socket
import ssl
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import dns.resolver
import httpx
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import resolve_public_addresses
from app.services.providers.manager import provider_manager

logger = get_logger(__name__)


@dataclass
class DomainIntel:
    domain: str
    dns_resolved: bool = False
    mx_records: list[str] = field(default_factory=list)
    tls_valid: bool | None = None
    tls_issuer: str | None = None
    tls_not_after: str | None = None
    rdap_created_at: str | None = None
    domain_age_days: int | None = None
    registrar: str | None = None
    rdap_raw: dict[str, Any] = field(default_factory=dict)


def inspect_domain(db: Session, domain: str, *, job_id: uuid.UUID | None = None) -> DomainIntel:
    """Inspect DNS, TLS certificate, and RDAP registration age with DB caching."""
    settings = get_settings()
    clean_domain = domain.strip().lower().removeprefix("www.")
    cached = provider_manager.get_cached(db, "rdap_dns_tls", clean_domain)
    if cached is not None:
        provider_manager.finalize_reservation(
            db, None, provider="rdap_dns_tls", operation="domain_check", job_id=job_id, success=True, cached=True
        )
        return DomainIntel(**cached)

    t0 = time.perf_counter()
    intel = DomainIntel(domain=clean_domain)

    # 1. DNS A/MX check
    try:
        addresses = resolve_public_addresses(clean_domain, 443)
        intel.dns_resolved = True
    except Exception:
        intel.dns_resolved = False

    try:
        mx_answers = dns.resolver.resolve(clean_domain, "MX", lifetime=4.0)
        intel.mx_records = [str(r.exchange).rstrip(".") for r in mx_answers][:5]
    except Exception:
        intel.mx_records = []

    # 2. TLS inspection
    if intel.dns_resolved:
        try:
            ctx = ssl.create_default_context()
            with socket.create_connection((addresses[0], 443), timeout=5.0) as sock:
                with ctx.wrap_socket(sock, server_hostname=clean_domain) as ssock:
                    cert = ssock.getpeercert()
                    intel.tls_valid = True
                    if cert:
                        intel.tls_not_after = cert.get("notAfter")
                        issuer = dict(x[0] for x in cert.get("issuer", ()))
                        intel.tls_issuer = issuer.get("organizationName") or issuer.get("commonName")
        except Exception:
            intel.tls_valid = False

    # 3. RDAP lookup
    try:
        with httpx.Client(timeout=min(10, settings.provider_timeout_seconds), follow_redirects=True) as client:
            resp = client.get(f"https://rdap.org/domain/{clean_domain}")
            if resp.status_code == 200:
                rdap = resp.json()
                intel.rdap_raw = {
                    "ldhName": rdap.get("ldhName"),
                    "status": rdap.get("status", []),
                }
                for ev in rdap.get("events", []):
                    if ev.get("eventAction") in ("registration", "created"):
                        created_str = ev.get("eventDate")
                        if created_str:
                            intel.rdap_created_at = created_str
                            dt = datetime.fromisoformat(created_str.replace("Z", "+00:00"))
                            intel.domain_age_days = max(0, (datetime.now(timezone.utc) - dt).days)
                            break
                for ent in rdap.get("entities", []):
                    if "registrar" in (ent.get("roles") or []):
                        vcard = ent.get("vcardArray", [None, []])[1]
                        for item in vcard:
                            if isinstance(item, list) and len(item) >= 4 and item[0] == "fn":
                                intel.registrar = str(item[3])
                                break
    except Exception as exc:
        logger.debug("RDAP lookup unavailable for %s: %s", clean_domain, exc)

    lat = int((time.perf_counter() - t0) * 1000)
    provider_manager.finalize_reservation(
        db, None, provider="rdap_dns_tls", operation="domain_check", job_id=job_id,
        success=intel.dns_resolved or bool(intel.rdap_raw), latency_ms=lat
    )
    provider_manager.put_cached(
        db,
        "rdap_dns_tls",
        clean_domain,
        clean_domain,
        intel.__dict__,
        settings.cache_ttl_rdap_seconds,
    )
    return intel
