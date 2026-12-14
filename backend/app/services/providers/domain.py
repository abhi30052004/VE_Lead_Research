from __future__ import annotations

import ipaddress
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
from app.core.security import resolve_public_addresses, validate_url_ssrf
from app.services.pipeline.normalization import normalize_domain_psl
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
    resolved_ips: list[str] = field(default_factory=list)
    nameservers: list[str] = field(default_factory=list)
    txt_records: list[str] = field(default_factory=list)
    rdap_server: str | None = None
    tls_subject: str | None = None


def match_rdap_server_from_bootstrap(clean_domain: str, bootstrap_data: dict[str, Any] | None) -> str | None:
    """Resolve the authoritative RDAP base URL for a domain from IANA dns.json bootstrap data."""
    if not bootstrap_data or not isinstance(bootstrap_data, dict):
        return None
    parts = clean_domain.lower().strip(".").split(".")
    if len(parts) < 2:
        return None
    candidate_suffixes = [".".join(parts[i:]) for i in range(1, len(parts))]

    best_match_len = -1
    best_url: str | None = None
    for service in bootstrap_data.get("services", []):
        if not isinstance(service, list) or len(service) < 2:
            continue
        tlds, urls = service[0], service[1]
        if not isinstance(tlds, list) or not isinstance(urls, list) or not urls:
            continue
        norm_tlds = {str(t).strip().lower().lstrip(".") for t in tlds}
        for suffix in candidate_suffixes:
            if suffix in norm_tlds and len(suffix) > best_match_len:
                for u in urls:
                    cand = str(u).strip()
                    if cand.startswith("https://"):
                        try:
                            validate_url_ssrf(cand, resolve_dns=False)
                            best_match_len = len(suffix)
                            best_url = cand.rstrip("/") + "/"
                            break
                        except Exception:
                            continue
    return best_url


def _fetch_iana_rdap_bootstrap(timeout_seconds: int = 8) -> dict[str, Any] | None:
    settings = get_settings()
    target = settings.rdap_bootstrap_url.strip() or "https://data.iana.org/rdap/dns.json"
    validate_url_ssrf(target, resolve_dns=False)
    with httpx.Client(timeout=min(8, timeout_seconds), follow_redirects=False, trust_env=False) as client:
        resp = client.get(target)
        if resp.status_code == 200 and len(resp.content) <= 2_000_000:
            data = resp.json()
            if isinstance(data, dict) and "services" in data:
                return data
    return None


def inspect_domain_network(
    clean_domain: str,
    timeout_seconds: int = 10,
    rdap_bootstrap: dict[str, Any] | None = None,
) -> tuple[DomainIntel, int]:
    """Perform pure network DNS, MX, NS/TXT, TLS, and IANA-bootstrapped RDAP checks (thread-safe, no DB calls)."""
    t0 = time.perf_counter()
    intel = DomainIntel(domain=clean_domain)
    addresses: list[str] = []

    # 1. DNS A/AAAA public address verification + MX/NS/TXT checks
    try:
        addresses = resolve_public_addresses(clean_domain, 443)
        intel.dns_resolved = True
        intel.resolved_ips = addresses[:8]
    except Exception:
        intel.dns_resolved = False

    if not intel.dns_resolved and get_settings().enable_google_public_dns:
        try:
            with httpx.Client(timeout=min(5, timeout_seconds), trust_env=False) as client:
                response = client.get("https://dns.google/resolve", params={"name": clean_domain, "type": "A"})
                response.raise_for_status()
                addresses = [a["data"] for a in response.json().get("Answer", []) if a.get("type") == 1 and ipaddress.ip_address(a["data"]).is_global]
                intel.resolved_ips = addresses[:8]
                intel.dns_resolved = bool(addresses)
        except (httpx.HTTPError, ValueError, KeyError):
            pass

    try:
        mx_answers = dns.resolver.resolve(clean_domain, "MX", lifetime=3.0)
        intel.mx_records = [str(r.exchange).rstrip(".") for r in mx_answers][:5]
    except Exception:
        intel.mx_records = []

    try:
        ns_answers = dns.resolver.resolve(clean_domain, "NS", lifetime=3.0)
        intel.nameservers = [str(r.target).rstrip(".") for r in ns_answers][:5]
    except Exception:
        intel.nameservers = []

    try:
        txt_answers = dns.resolver.resolve(clean_domain, "TXT", lifetime=3.0)
        intel.txt_records = [str(r).strip('"')[:160] for r in txt_answers][:6]
    except Exception:
        intel.txt_records = []

    # 2. TLS inspection (prefer IPv4 addresses first on hosts without IPv6 egress)
    if intel.dns_resolved and addresses:
        ordered_addrs = sorted(addresses, key=lambda a: (":" in a, a))
        for addr in ordered_addrs[:2]:
            try:
                ctx = ssl.create_default_context()
                with socket.create_connection((addr, 443), timeout=4.0) as sock:
                    with ctx.wrap_socket(sock, server_hostname=clean_domain) as ssock:
                        cert = ssock.getpeercert()
                        intel.tls_valid = True
                        if cert:
                            intel.tls_not_after = cert.get("notAfter")
                            issuer = dict(x[0] for x in cert.get("issuer", ()))
                            intel.tls_issuer = issuer.get("organizationName") or issuer.get("commonName")
                            subject = dict(x[0] for x in cert.get("subject", ()))
                            intel.tls_subject = subject.get("commonName") or subject.get("organizationName")
                        break
            except Exception:
                intel.tls_valid = False

    # 3. Authoritative RDAP lookup via IANA dns.json bootstrap, falling back to rdap.org.
    # Registries only hold registered domains: query tcs.com, never info.tcs.com.
    rdap_domain = normalize_domain_psl(clean_domain).get("registered_domain") or clean_domain
    try:
        auth_base = match_rdap_server_from_bootstrap(rdap_domain, rdap_bootstrap)
        candidate_rdap_urls: list[tuple[str, str]] = []
        if auth_base:
            candidate_rdap_urls.append((auth_base, f"{auth_base}domain/{rdap_domain}"))
        candidate_rdap_urls.append(("https://rdap.org/", f"https://rdap.org/domain/{rdap_domain}"))

        def _validate_rdap_redirect(resp: httpx.Response) -> None:
            if resp.is_redirect and "location" in resp.headers:
                loc = str(resp.url.join(resp.headers["location"]))
                validate_url_ssrf(loc, resolve_dns=True)

        with httpx.Client(
            timeout=min(8, timeout_seconds),
            follow_redirects=True,
            max_redirects=4,
            trust_env=False,
            event_hooks={"response": [_validate_rdap_redirect]},
        ) as client:
            for server_label, rdap_url in candidate_rdap_urls:
                try:
                    validate_url_ssrf(rdap_url, resolve_dns=False)
                    resp = client.get(rdap_url, headers={"Accept": "application/rdap+json, application/json"})
                    if resp.status_code != 200 or len(resp.content) > 1_000_000:
                        continue
                    rdap = resp.json()
                    intel.rdap_server = server_label
                    intel.rdap_raw = {
                        "ldhName": rdap.get("ldhName"),
                        "status": rdap.get("status", []),
                        "rdapServer": server_label,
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
                    break
                except Exception:
                    continue
    except Exception as exc:
        logger.debug("RDAP lookup unavailable for %s: %s", clean_domain, exc)

    lat = int((time.perf_counter() - t0) * 1000)
    return intel, lat


def persist_domain_intel(
    db: Session,
    clean_domain: str,
    intel: DomainIntel,
    lat: int,
    *,
    job_id: uuid.UUID | None = None,
) -> DomainIntel:
    settings = get_settings()
    provider_manager.finalize_reservation(
        db,
        None,
        provider="rdap_dns_tls",
        operation="domain_check",
        job_id=job_id,
        success=intel.dns_resolved or bool(intel.rdap_raw),
        latency_ms=lat,
        affect_health=False,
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


def get_cached_rdap_bootstrap(db: Session) -> dict[str, Any] | None:
    """Return cached IANA RDAP dns.json bootstrap data, refreshing once per cache TTL."""
    settings = get_settings()
    cached = provider_manager.get_cached(db, "rdap_dns_tls", "__iana_bootstrap__")
    if cached is not None:
        return cached
    try:
        data = _fetch_iana_rdap_bootstrap(timeout_seconds=settings.provider_timeout_seconds)
        if data:
            provider_manager.put_cached(
                db,
                "rdap_dns_tls",
                "__iana_bootstrap__",
                settings.rdap_bootstrap_url,
                data,
                settings.cache_ttl_rdap_seconds,
            )
            return data
    except Exception as exc:
        logger.debug("IANA RDAP bootstrap fetch skipped/failed: %s", exc)
    return None


def inspect_domain(db: Session, domain: str, *, job_id: uuid.UUID | None = None) -> DomainIntel:
    """Inspect DNS, MX, NS, TXT, TLS certificate, and IANA-bootstrapped RDAP registration age with Neon caching."""
    settings = get_settings()
    clean_domain = domain.strip().lower().removeprefix("www.")
    cached = provider_manager.get_cached(db, "rdap_dns_tls", clean_domain)
    if cached is not None:
        provider_manager.finalize_reservation(
            db, None, provider="rdap_dns_tls", operation="domain_check", job_id=job_id, success=True, cached=True
        )
        return DomainIntel(**cached)

    bootstrap = get_cached_rdap_bootstrap(db)
    intel, lat = inspect_domain_network(
        clean_domain,
        timeout_seconds=settings.provider_timeout_seconds,
        rdap_bootstrap=bootstrap,
    )
    return persist_domain_intel(db, clean_domain, intel, lat, job_id=job_id)
