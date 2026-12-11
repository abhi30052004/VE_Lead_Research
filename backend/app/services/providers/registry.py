from __future__ import annotations

import base64
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.services.pipeline.normalization import normalize_company_name
from app.services.providers.manager import provider_manager

logger = get_logger(__name__)

# Explicit country coverage policy
COVERED_COUNTRIES: dict[str, list[str]] = {
    "GB": ["companies_house", "gleif"],
    "UK": ["companies_house", "gleif"],
    "UNITED KINGDOM": ["companies_house", "gleif"],
    "US": ["sec_edgar", "gleif"],
    "USA": ["sec_edgar", "gleif"],
    "UNITED STATES": ["sec_edgar", "gleif"],
}


@dataclass
class RegistryOfficer:
    name: str
    role: str | None = None
    appointed_on: str | None = None
    resigned_on: str | None = None


@dataclass
class RegistryLookupResult:
    country: str
    coverage_status: str  # COVERED | NOT_COVERED
    registry_name: str
    match_found: bool = False
    registration_number: str | None = None
    legal_name: str | None = None
    legal_status: str | None = None
    registered_address: str | None = None
    incorporation_date: str | None = None
    officers: list[RegistryOfficer] = field(default_factory=list)
    match_confidence: float = 0.0
    match_reasoning: str = ""
    official_warnings: list[str] = field(default_factory=list)
    source_url: str = ""
    raw_record: dict[str, Any] = field(default_factory=dict)
    limitations: list[str] = field(default_factory=list)


def get_country_coverage(country: str) -> tuple[str, list[str]]:
    norm = country.strip().upper()
    if norm in COVERED_COUNTRIES:
        return "COVERED", COVERED_COUNTRIES[norm]
    return "NOT_COVERED", ["gleif"]


def lookup_company_registry(
    db: Session,
    *,
    company_name: str,
    country: str,
    candidate_names: list[str] | None = None,
    job_id: uuid.UUID | None = None,
) -> RegistryLookupResult:
    """Query available public registries and retain the limits of each lookup."""
    settings = get_settings()
    coverage_status, registries = get_country_coverage(country)
    # Website titles are self-reported. They cannot replace the submitted identity for a registry match.
    cache_key = f"exact-match:{country.upper()}:{company_name.lower()}"
    if "companies_house" in registries and not settings.companies_house_api_key:
        coverage_status = "NOT_COVERED"

    cached = provider_manager.get_cached(db, "registry", cache_key)
    if cached is not None:
        provider_manager.finalize_reservation(
            db, None, provider=cached.get("registry_name", "gleif"), operation="registry_lookup", job_id=job_id, success=True, cached=True
        )
        officers = [RegistryOfficer(**o) for o in cached.pop("officers", [])]
        res = RegistryLookupResult(**cached)
        res.officers = officers
        return res

    result = RegistryLookupResult(
        country=country,
        coverage_status=coverage_status,
        registry_name=registries[0] if registries else "gleif",
    )

    if coverage_status == "NOT_COVERED":
        result.limitations.append(
            f"Primary national corporate registry for '{country}' is NOT_COVERED by free automated APIs; "
            "global GLEIF lookup provides limited coverage."
        )

    # Try Companies House (UK)
    if "companies_house" in registries:
        if settings.companies_house_api_key:
            ch = _query_companies_house(db, company_name, settings.companies_house_api_key, settings.provider_timeout_seconds, job_id)
            if ch and ch.match_found:
                ch.coverage_status = coverage_status
                _cache_registry(db, cache_key, ch, settings.cache_ttl_registry_seconds)
                return ch
        else:
            result.limitations.append("Companies House API key is missing.")

    # Try SEC EDGAR (US public filings)
    if "sec_edgar" in registries:
        sec = _query_sec_edgar(db, company_name, settings.sec_edgar_user_agent, settings.provider_timeout_seconds, job_id)
        if sec and sec.match_found:
            sec.coverage_status = coverage_status
            _cache_registry(db, cache_key, sec, settings.cache_ttl_registry_seconds)
            return sec
        result.limitations.append("SEC EDGAR covers US public/SEC-reporting entities; private US LLCs/corps may not appear.")

    # Try GLEIF (global Legal Entity Identifier open API, no key required)
    gleif = _query_gleif(db, company_name, settings.provider_timeout_seconds, job_id, country=country)
    if gleif and gleif.match_found:
        gleif.coverage_status = coverage_status
        gleif.limitations.extend(result.limitations)
        _cache_registry(db, cache_key, gleif, settings.cache_ttl_registry_seconds)
        return gleif

    if not result.match_reasoning:
        result.match_reasoning = (
            "No unambiguous matching registry record was obtained. "
            + ("Country registry is not covered." if coverage_status == "NOT_COVERED" else "Entity may be private or registered under a different legal name.")
        )
    return result


def _cache_registry(db: Session, cache_key: str, res: RegistryLookupResult, ttl: int) -> None:
    payload = res.__dict__.copy()
    payload["officers"] = [o.__dict__ for o in res.officers]
    provider_manager.put_cached(db, "registry", cache_key, cache_key, payload, ttl)


def _query_companies_house(
    db: Session, name: str, api_key: str, timeout: int, job_id: uuid.UUID | None
) -> RegistryLookupResult | None:
    t0 = time.perf_counter()
    token = base64.b64encode(f"{api_key}:".encode("utf-8")).decode("ascii")
    headers = {"Authorization": f"Basic {token}"}
    try:
        with httpx.Client(timeout=timeout) as client:
            r = client.get(
                "https://api.company-information.service.gov.uk/search/companies",
                params={"q": name, "items_per_page": 3},
                headers=headers,
            )
            r.raise_for_status()
            items = r.json().get("items", [])
            matches = {item['company_number']: item for item in items if item.get('company_number')
                       and normalize_company_name(item.get('title') or '') == normalize_company_name(name)}
            if len(matches) != 1:
                provider_manager.finalize_reservation(
                    db, None, provider="companies_house", operation="registry_lookup", job_id=job_id, success=True, latency_ms=int((time.perf_counter() - t0) * 1000)
                )
                return None
            top = next(iter(matches.values()))
            company_num = top.get("company_number")
            officers: list[RegistryOfficer] = []
            if company_num:
                off_r = client.get(
                    f"https://api.company-information.service.gov.uk/company/{company_num}/officers",
                    headers=headers,
                )
                if off_r.status_code == 200:
                    for o in off_r.json().get("items", [])[:10]:
                        officers.append(
                            RegistryOfficer(
                                name=o.get("name", "Unknown"),
                                role=o.get("officer_role"),
                                appointed_on=o.get("appointed_on"),
                                resigned_on=o.get("resigned_on"),
                            )
                        )
        lat = int((time.perf_counter() - t0) * 1000)
        provider_manager.finalize_reservation(
            db, None, provider="companies_house", operation="registry_lookup", job_id=job_id, success=True, latency_ms=lat
        )
        status = top.get("company_status", "unknown")
        warnings = []
        if status and status.lower() in ("dissolved", "liquidation", "insolvency"):
            warnings.append(f"Companies House status is '{status}'")
        return RegistryLookupResult(
            country="GB",
            coverage_status="COVERED",
            registry_name="companies_house",
            match_found=True,
            registration_number=company_num,
            legal_name=top.get("title"),
            legal_status=status,
            registered_address=top.get("address_snippet"),
            incorporation_date=top.get("date_of_creation"),
            officers=officers,
            match_confidence=0.85,
            match_reasoning=f"Matched Companies House record #{company_num} for '{top.get('title')}'.",
            official_warnings=warnings,
            source_url=f"https://find-and-update.company-information.service.gov.uk/company/{company_num}",
            raw_record=top,
        )
    except Exception as exc:
        lat = int((time.perf_counter() - t0) * 1000)
        provider_manager.finalize_reservation(
            db, None, provider="companies_house", operation="registry_lookup", job_id=job_id, success=False, latency_ms=lat, error=str(exc)
        )
        return None


def _query_sec_edgar(
    db: Session, name: str, user_agent: str, timeout: int, job_id: uuid.UUID | None
) -> RegistryLookupResult | None:
    t0 = time.perf_counter()
    try:
        with httpx.Client(timeout=timeout) as client:
            r = client.get(
                "https://efts.sec.gov/LATEST/search-index",
                params={"q": f'"{name}"', "forms": "10-K"},
                headers={"User-Agent": user_agent},
            )
            if r.status_code != 200:
                provider_manager.finalize_reservation(
                    db, None, provider="sec_edgar", operation="registry_lookup", job_id=job_id, success=False, latency_ms=int((time.perf_counter() - t0) * 1000), error=f"HTTP {r.status_code}"
                )
                return None
            hits = r.json().get("hits", {}).get("hits", [])
            lat = int((time.perf_counter() - t0) * 1000)
            provider_manager.finalize_reservation(
                db, None, provider="sec_edgar", operation="registry_lookup", job_id=job_id, success=True, latency_ms=lat
            )
            matches = {}
            for hit in hits:
                src = hit.get("_source", {})
                for display_name in src.get("display_names", []):
                    match = re.fullmatch(r"(.+?)\s*\(CIK\s+(\d+)\)", display_name, re.IGNORECASE)
                    if match and normalize_company_name(match[1]) == normalize_company_name(name):
                        matches[match[2]] = (match[1], src)
            if len(matches) != 1:
                return None
            cik, (legal_name, src) = next(iter(matches.items()))
            return RegistryLookupResult(
                country="US",
                coverage_status="COVERED",
                registry_name="sec_edgar",
                match_found=True,
                registration_number=f"CIK-{cik}" if cik else None,
                legal_name=legal_name,
                legal_status="SEC Reporting Entity",
                match_confidence=0.8,
                match_reasoning=f"Found SEC EDGAR 10-K filing match for '{legal_name}'.",
                source_url=f"https://www.sec.gov/edgar/browse/?CIK={cik}" if cik else "https://www.sec.gov/edgar/searchedgar/companysearch",
                raw_record=src,
                limitations=["SEC EDGAR does not provide full current officer roster via index search alone."],
            )
    except Exception as exc:
        lat = int((time.perf_counter() - t0) * 1000)
        provider_manager.finalize_reservation(
            db, None, provider="sec_edgar", operation="registry_lookup", job_id=job_id, success=False, latency_ms=lat, error=str(exc)
        )
        return None


def _query_gleif(db: Session, name: str, timeout: int, job_id: uuid.UUID | None, *, country: str = "") -> RegistryLookupResult | None:
    t0 = time.perf_counter()
    try:
        with httpx.Client(timeout=timeout) as client:
            r = client.get(
                "https://api.gleif.org/api/v1/lei-records",
                params={"filter[entity.legalName]": name, "page[size]": 3},
            )
            lat = int((time.perf_counter() - t0) * 1000)
            if r.status_code != 200:
                provider_manager.finalize_reservation(
                    db, None, provider="gleif", operation="registry_lookup", job_id=job_id, success=False, latency_ms=lat, error=f"HTTP {r.status_code}"
                )
                return None
            data = r.json().get("data", [])
            provider_manager.finalize_reservation(
                db, None, provider="gleif", operation="registry_lookup", job_id=job_id, success=True, latency_ms=lat
            )
            country_code = {"UK": "GB", "UNITED KINGDOM": "GB", "USA": "US", "UNITED STATES": "US"}.get(country.upper(), country.upper())
            matches = []
            for row in data:
                entity = row.get("attributes", {}).get("entity", {})
                record_country = entity.get("legalAddress", {}).get("country")
                if row.get("id") and normalize_company_name(entity.get("legalName", {}).get("name") or "") == normalize_company_name(name) and (len(country_code) != 2 or country_code == record_country):
                    matches.append(row)
            if len(matches) != 1:
                return None
            rec = matches[0]
            attrs = rec.get("attributes", {})
            ent = attrs.get("entity", {})
            addr = ent.get("legalAddress", {})
            addr_parts = [
                *(addr.get("addressLines") or []),
                addr.get("city"),
                addr.get("postalCode"),
                addr.get("country"),
            ]
            lei = rec.get("id")
            legal_name = ent.get("legalName", {}).get("name")
            status = ent.get("status")
            return RegistryLookupResult(
                country=addr.get("country", ""),
                coverage_status="COVERED",
                registry_name="gleif",
                match_found=True,
                registration_number=lei,
                legal_name=legal_name,
                legal_status=status,
                registered_address=", ".join([p for p in addr_parts if p]),
                match_confidence=0.82,
                match_reasoning=f"Matched GLEIF LEI record {lei} for '{legal_name}'.",
                source_url=f"https://search.gleif.org/#/record/{lei}",
                raw_record=attrs,
                limitations=["GLEIF records cover entities with a Legal Entity Identifier (LEI) and do not publish corporate directors."],
            )
    except Exception as exc:
        lat = int((time.perf_counter() - t0) * 1000)
        provider_manager.finalize_reservation(
            db, None, provider="gleif", operation="registry_lookup", job_id=job_id, success=False, latency_ms=lat, error=str(exc)
        )
        return None
