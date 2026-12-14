from __future__ import annotations

import base64
import json
import re
import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.services.pipeline.normalization import fuzzy_name_similarity, normalize_company_name
from app.services.providers.manager import provider_manager

logger = get_logger(__name__)

# Explicit primary jurisdiction adapters and national coverage policy
COVERED_COUNTRIES: dict[str, list[str]] = {
    "GB": ["companies_house", "gleif"],
    "UK": ["companies_house", "gleif"],
    "UNITED KINGDOM": ["companies_house", "gleif"],
    "US": ["sec_edgar", "gleif"],
    "USA": ["sec_edgar", "gleif"],
    "UNITED STATES": ["sec_edgar", "gleif"],
    "AU": ["abr_au", "gleif"],
    "AUSTRALIA": ["abr_au", "gleif"],
    "CA": ["ca_orgbook", "gleif"],
    "CANADA": ["ca_orgbook", "gleif"],
}

_COUNTRY_ISO2_ALIASES: dict[str, str] = {
    "UK": "GB",
    "UNITED KINGDOM": "GB",
    "GREAT BRITAIN": "GB",
    "USA": "US",
    "UNITED STATES": "US",
    "UNITED STATES OF AMERICA": "US",
    "INDIA": "IN",
    "KENYA": "KE",
    "SINGAPORE": "SG",
    "AUSTRALIA": "AU",
    "CANADA": "CA",
    "GERMANY": "DE",
    "FRANCE": "FR",
    "NETHERLANDS": "NL",
    "UAE": "AE",
    "UNITED ARAB EMIRATES": "AE",
    "BRAZIL": "BR",
    "SOUTH AFRICA": "ZA",
    "NIGERIA": "NG",
    "IRELAND": "IE",
    "JAPAN": "JP",
}

_INACTIVE_STATUS_KEYWORDS = ("dissolved", "liquidation", "insolvency", "cancelled", "canceled", "struck", "inactive", "merged", "retired", "closed", "historical")


def _normalize_country_iso2(country: str) -> str:
    norm = " ".join((country or "").strip().upper().split())
    return _COUNTRY_ISO2_ALIASES.get(norm, norm)


def _is_company_active(legal_status: str | None) -> bool | None:
    if not legal_status:
        return None
    low = legal_status.strip().lower()
    if any(k in low for k in _INACTIVE_STATUS_KEYWORDS):
        return False
    if any(k in low for k in ("active", "registered", "issued", "reporting", "live", "open")):
        return True
    return None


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
    lookup_outcome: str = "NOT_FOUND"  # MATCHED | NOT_FOUND | AMBIGUOUS_MATCH | REGISTRY_UNAVAILABLE | JURISDICTION_NOT_COVERED
    company_active: bool | None = None
    registration_number: str | None = None
    legal_name: str | None = None
    legal_status: str | None = None
    registered_address: str | None = None
    incorporation_date: str | None = None
    officers: list[RegistryOfficer] = field(default_factory=list)
    candidate_matches: list[dict[str, Any]] = field(default_factory=list)
    match_confidence: float = 0.0
    match_reasoning: str = ""
    official_warnings: list[str] = field(default_factory=list)
    source_url: str = ""
    raw_record: dict[str, Any] = field(default_factory=dict)
    limitations: list[str] = field(default_factory=list)


def get_country_coverage(country: str) -> tuple[str, list[str]]:
    """Return ('COVERED'|'NOT_COVERED', adapter_keys) for a country or alias."""
    norm = " ".join((country or "").strip().upper().split())
    iso2 = _normalize_country_iso2(country)
    if norm in COVERED_COUNTRIES:
        return "COVERED", list(COVERED_COUNTRIES[norm])
    if iso2 in COVERED_COUNTRIES:
        return "COVERED", list(COVERED_COUNTRIES[iso2])
    if iso2 == "IN":
        return "NOT_COVERED", ["mca_india", "gleif"]
    return "NOT_COVERED", ["gleif"]


def _is_strong_name_match(submitted_name: str, registry_legal_name: str) -> bool:
    """Require exact normalized legal name equality (never loose partial match) before accepting registry hits."""
    sub_norm = normalize_company_name(submitted_name)
    reg_norm = normalize_company_name(registry_legal_name)
    if not sub_norm or not reg_norm:
        return False
    if sub_norm == reg_norm:
        return True
    # Permit exact minor punctuation/order variants only when RapidFuzz similarity >= 0.96
    return fuzzy_name_similarity(sub_norm, reg_norm) >= 0.96


class RegistryAdapter(ABC):
    """Jurisdiction-based free public corporate registry adapter interface."""

    adapter_name: str = ""
    supported_countries: tuple[str, ...] = ()
    requires_credentials: bool = False

    def is_available(self) -> tuple[bool, str | None]:
        """Check free-only policy and required public credentials."""
        allowed, reason = provider_manager.is_provider_allowed(self.adapter_name)
        if not allowed:
            return False, reason
        if self.requires_credentials and not provider_manager.has_credentials(self.adapter_name):
            return False, f"Optional free credentials/config missing for '{self.adapter_name}'."
        if not provider_manager.has_credentials(self.adapter_name):
            return False, f"Adapter '{self.adapter_name}' is disabled by configuration."
        return True, None

    @abstractmethod
    def lookup(
        self,
        db: Session,
        *,
        company_name: str,
        country_iso: str,
        timeout: int,
        job_id: uuid.UUID | None = None,
    ) -> RegistryLookupResult:
        """Query the registry for exact entity matches and return a structured RegistryLookupResult."""


class CompaniesHouseAdapter(RegistryAdapter):
    """UK Companies House REST API (https://developer.company-information.service.gov.uk/)."""

    adapter_name = "companies_house"
    supported_countries = ("GB",)
    requires_credentials = True

    def lookup(
        self,
        db: Session,
        *,
        company_name: str,
        country_iso: str,
        timeout: int,
        job_id: uuid.UUID | None = None,
    ) -> RegistryLookupResult:
        settings = get_settings()
        api_key = settings.companies_house_api_key.strip()
        if not api_key:
            return RegistryLookupResult(
                country="GB",
                coverage_status="NOT_COVERED",
                registry_name="companies_house",
                lookup_outcome="REGISTRY_UNAVAILABLE",
                limitations=["Companies House free API key (COMPANIES_HOUSE_API_KEY) is not configured."],
            )
        t0 = time.perf_counter()
        token = base64.b64encode(f"{api_key}:".encode("utf-8")).decode("ascii")
        headers = {"Authorization": f"Basic {token}"}
        try:
            with httpx.Client(timeout=timeout, trust_env=False) as client:
                r = provider_manager.execute_with_policy(
                    "companies_house",
                    lambda: _ch_get(client, "https://api.company-information.service.gov.uk/search/companies", headers, {"q": company_name, "items_per_page": 5}),
                )
                items = r.json().get("items", [])
                matches = {
                    item["company_number"]: item
                    for item in items
                    if item.get("company_number") and _is_strong_name_match(company_name, item.get("title") or "")
                }
                if len(matches) > 1:
                    lat = int((time.perf_counter() - t0) * 1000)
                    provider_manager.finalize_reservation(
                        db, None, provider="companies_house", operation="registry_lookup", job_id=job_id, success=True, latency_ms=lat
                    )
                    candidates = [
                        {
                            "registration_number": num,
                            "legal_name": it.get("title"),
                            "legal_status": it.get("company_status"),
                            "registered_address": it.get("address_snippet"),
                        }
                        for num, it in list(matches.items())[:5]
                    ]
                    return RegistryLookupResult(
                        country="GB",
                        coverage_status="COVERED",
                        registry_name="companies_house",
                        match_found=False,
                        lookup_outcome="AMBIGUOUS_MATCH",
                        candidate_matches=candidates,
                        match_confidence=0.4,
                        match_reasoning=f"Multiple distinct Companies House registrations ({len(matches)}) matched '{company_name}'; ambiguous entities kept separate.",
                        limitations=["Ambiguous multiple Companies House records require human disambiguation."],
                    )
                if not matches:
                    lat = int((time.perf_counter() - t0) * 1000)
                    provider_manager.finalize_reservation(
                        db, None, provider="companies_house", operation="registry_lookup", job_id=job_id, success=True, latency_ms=lat
                    )
                    return RegistryLookupResult(
                        country="GB",
                        coverage_status="COVERED",
                        registry_name="companies_house",
                        match_found=False,
                        lookup_outcome="NOT_FOUND",
                        match_reasoning=f"No exact Companies House match found for '{company_name}'.",
                    )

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
            active = _is_company_active(status)
            warnings = []
            if active is False:
                warnings.append(f"Companies House status is inactive/non-operating ('{status}')")
            return RegistryLookupResult(
                country="GB",
                coverage_status="COVERED",
                registry_name="companies_house",
                match_found=True,
                lookup_outcome="MATCHED",
                company_active=active,
                registration_number=company_num,
                legal_name=top.get("title"),
                legal_status=status,
                registered_address=top.get("address_snippet"),
                incorporation_date=top.get("date_of_creation"),
                officers=officers,
                match_confidence=0.88 if active is not False else 0.85,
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
            return RegistryLookupResult(
                country="GB",
                coverage_status="COVERED",
                registry_name="companies_house",
                match_found=False,
                lookup_outcome="REGISTRY_UNAVAILABLE",
                limitations=[f"Companies House registry request failed ({type(exc).__name__})."],
            )


def _ch_get(client: httpx.Client, url: str, headers: dict[str, str], params: dict[str, Any] | None = None) -> httpx.Response:
    r = client.get(url, params=params, headers=headers)
    r.raise_for_status()
    return r


class SecEdgarAdapter(RegistryAdapter):
    """US SEC EDGAR Public Filings API (https://www.sec.gov/search-filings/edgar-application-programming-interfaces)."""

    adapter_name = "sec_edgar"
    supported_countries = ("US",)
    requires_credentials = False

    def lookup(
        self,
        db: Session,
        *,
        company_name: str,
        country_iso: str,
        timeout: int,
        job_id: uuid.UUID | None = None,
    ) -> RegistryLookupResult:
        settings = get_settings()
        user_agent = settings.sec_edgar_user_agent
        t0 = time.perf_counter()
        try:
            with httpx.Client(timeout=timeout, trust_env=False) as client:
                r = client.get(
                    "https://efts.sec.gov/LATEST/search-index",
                    params={"q": f'"{company_name}"', "forms": "10-K,10-Q,20-F,S-1"},
                    headers={"User-Agent": user_agent},
                )
                if r.status_code != 200:
                    lat = int((time.perf_counter() - t0) * 1000)
                    provider_manager.finalize_reservation(
                        db, None, provider="sec_edgar", operation="registry_lookup", job_id=job_id, success=False, latency_ms=lat, error=f"HTTP {r.status_code}"
                    )
                    return RegistryLookupResult(
                        country="US",
                        coverage_status="COVERED",
                        registry_name="sec_edgar",
                        lookup_outcome="REGISTRY_UNAVAILABLE",
                        limitations=[f"SEC EDGAR returned HTTP {r.status_code}; service temporarily unavailable."],
                    )
                hits = r.json().get("hits", {}).get("hits", [])
                matches: dict[str, tuple[str, dict[str, Any]]] = {}
                for hit in hits:
                    src = hit.get("_source", {})
                    ciks = src.get("ciks") or []
                    for idx, display_name in enumerate(src.get("display_names", [])):
                        match = re.fullmatch(r"(.+?)\s*\(CIK\s+(\d+)\)", display_name, re.IGNORECASE)
                        if not match:
                            continue
                        raw_entity = re.sub(r"\s*\([A-Z0-9.,\s]{1,24}\)\s*$", "", match[1]).strip()
                        cik_val = match[2] or (str(ciks[idx]) if idx < len(ciks) else "")
                        if _is_strong_name_match(company_name, raw_entity):
                            matches[cik_val] = (raw_entity, src)

                if len(matches) > 1:
                    lat = int((time.perf_counter() - t0) * 1000)
                    provider_manager.finalize_reservation(
                        db, None, provider="sec_edgar", operation="registry_lookup", job_id=job_id, success=True, latency_ms=lat
                    )
                    return RegistryLookupResult(
                        country="US",
                        coverage_status="COVERED",
                        registry_name="sec_edgar",
                        match_found=False,
                        lookup_outcome="AMBIGUOUS_MATCH",
                        candidate_matches=[{"registration_number": f"CIK-{c}", "legal_name": ln} for c, (ln, _) in list(matches.items())[:5]],
                        match_confidence=0.4,
                        match_reasoning=f"Multiple SEC EDGAR CIKs ({len(matches)}) matched '{company_name}'; ambiguous matches not auto-merged.",
                        limitations=["Multiple matching SEC EDGAR entities detected."],
                    )

                if not matches:
                    lat = int((time.perf_counter() - t0) * 1000)
                    provider_manager.finalize_reservation(
                        db, None, provider="sec_edgar", operation="registry_lookup", job_id=job_id, success=True, latency_ms=lat
                    )
                    return RegistryLookupResult(
                        country="US",
                        coverage_status="COVERED",
                        registry_name="sec_edgar",
                        match_found=False,
                        lookup_outcome="NOT_FOUND",
                        match_reasoning="Entity did not appear in SEC EDGAR public filings. Non-appearance in SEC EDGAR does not mean a private US company is unregistered.",
                        limitations=["SEC EDGAR covers US public/SEC-reporting entities; private US LLCs/corporations are usually absent and may still be validly registered at state level."],
                    )

                cik, (legal_name, src) = next(iter(matches.items()))
                reg_address = None
                inc_date = None
                try:
                    if cik and cik.isdigit():
                        sub_r = client.get(
                            f"https://data.sec.gov/submissions/CIK{cik.zfill(10)}.json",
                            headers={"User-Agent": user_agent},
                        )
                        if sub_r.status_code == 200 and len(sub_r.content) <= 2_000_000:
                            sub_data = sub_r.json()
                            biz_addr = ((sub_data.get("addresses") or {}).get("business") or {})
                            addr_parts = [biz_addr.get("street1"), biz_addr.get("city"), biz_addr.get("stateOrCountry"), biz_addr.get("zipCode")]
                            reg_address = ", ".join(str(p).strip() for p in addr_parts if p) or None
                            legal_name = sub_data.get("name") or legal_name
                            filings_dates = ((sub_data.get("filings") or {}).get("recent") or {}).get("filingDate") or []
                            if filings_dates:
                                inc_date = str(filings_dates[-1])
                except Exception:
                    pass

                lat = int((time.perf_counter() - t0) * 1000)
                provider_manager.finalize_reservation(
                    db, None, provider="sec_edgar", operation="registry_lookup", job_id=job_id, success=True, latency_ms=lat
                )
                return RegistryLookupResult(
                    country="US",
                    coverage_status="COVERED",
                    registry_name="sec_edgar",
                    match_found=True,
                    lookup_outcome="MATCHED",
                    company_active=True,
                    registration_number=f"CIK-{cik}" if cik else None,
                    legal_name=legal_name,
                    legal_status="SEC Reporting Entity",
                    registered_address=reg_address,
                    incorporation_date=inc_date,
                    match_confidence=0.84,
                    match_reasoning=f"Matched SEC EDGAR public filing record for '{legal_name}'.",
                    source_url=f"https://www.sec.gov/edgar/browse/?CIK={cik}" if cik else "https://www.sec.gov/edgar/searchedgar/companysearch",
                    raw_record=src,
                    limitations=["SEC EDGAR index search does not publish full officer rosters; check proxy statements (DEF 14A) if needed."],
                )
        except Exception as exc:
            lat = int((time.perf_counter() - t0) * 1000)
            provider_manager.finalize_reservation(
                db, None, provider="sec_edgar", operation="registry_lookup", job_id=job_id, success=False, latency_ms=lat, error=str(exc)
            )
            return RegistryLookupResult(
                country="US",
                coverage_status="COVERED",
                registry_name="sec_edgar",
                lookup_outcome="REGISTRY_UNAVAILABLE",
                limitations=[f"SEC EDGAR unavailable ({type(exc).__name__})."],
            )


class AustraliaAbrAdapter(RegistryAdapter):
    """Australian Business Register (ABR) free ABN Lookup Web Services (https://abr.business.gov.au/Tools/WebServices)."""

    adapter_name = "abr_au"
    supported_countries = ("AU",)
    requires_credentials = True

    def lookup(
        self,
        db: Session,
        *,
        company_name: str,
        country_iso: str,
        timeout: int,
        job_id: uuid.UUID | None = None,
    ) -> RegistryLookupResult:
        settings = get_settings()
        guid = settings.abr_guid.strip()
        if not guid:
            return RegistryLookupResult(
                country="AU",
                coverage_status="COVERED",
                registry_name="abr_au",
                lookup_outcome="REGISTRY_UNAVAILABLE",
                limitations=["ABR_GUID not configured; free ABR Web Services registration at abr.business.gov.au required."],
            )
        t0 = time.perf_counter()
        try:
            with httpx.Client(timeout=timeout, trust_env=False) as client:
                r = client.get(
                    "https://abr.business.gov.au/json/MatchingNames.aspx",
                    params={"name": company_name, "maxResults": 5, "guid": guid},
                )
                r.raise_for_status()
                raw_txt = r.text.strip()
                if raw_txt.startswith("callback(") and raw_txt.endswith(")"):
                    raw_txt = raw_txt[9:-1]
                data = json.loads(raw_txt)
            lat = int((time.perf_counter() - t0) * 1000)
            provider_manager.finalize_reservation(
                db, None, provider="abr_au", operation="registry_lookup", job_id=job_id, success=True, latency_ms=lat
            )
            names = data.get("Names") or []
            matches = [n for n in names if n.get("Abn") and _is_strong_name_match(company_name, n.get("Name") or "")]
            if len(matches) > 1:
                return RegistryLookupResult(
                    country="AU",
                    coverage_status="COVERED",
                    registry_name="abr_au",
                    lookup_outcome="AMBIGUOUS_MATCH",
                    candidate_matches=[{"registration_number": m.get("Abn"), "legal_name": m.get("Name"), "legal_status": m.get("AbnStatus")} for m in matches[:5]],
                    match_confidence=0.4,
                    match_reasoning=f"Multiple distinct ABNs ({len(matches)}) matched '{company_name}' in ABR.",
                )
            if not matches:
                return RegistryLookupResult(
                    country="AU",
                    coverage_status="COVERED",
                    registry_name="abr_au",
                    lookup_outcome="NOT_FOUND",
                    match_reasoning=f"No exact match found for '{company_name}' in Australian Business Register.",
                )
            top = matches[0]
            abn = str(top.get("Abn"))
            status = str(top.get("AbnStatus") or "Unknown")
            active = _is_company_active(status)
            warnings = [f"ABR ABN status is '{status}'"] if active is False else []
            loc_parts = [top.get("State"), top.get("Postcode"), "AU"]
            return RegistryLookupResult(
                country="AU",
                coverage_status="COVERED",
                registry_name="abr_au",
                match_found=True,
                lookup_outcome="MATCHED",
                company_active=active,
                registration_number=f"ABN-{abn}",
                legal_name=top.get("Name"),
                legal_status=status,
                registered_address=", ".join(str(p) for p in loc_parts if p),
                match_confidence=0.84,
                match_reasoning=f"Matched Australian Business Register ABN {abn} for '{top.get('Name')}'.",
                official_warnings=warnings,
                source_url=f"https://abr.business.gov.au/ABN/View?abn={abn}",
                raw_record=top,
                limitations=["ABR public search does not publish corporate officer rosters."],
            )
        except Exception as exc:
            lat = int((time.perf_counter() - t0) * 1000)
            provider_manager.finalize_reservation(
                db, None, provider="abr_au", operation="registry_lookup", job_id=job_id, success=False, latency_ms=lat, error=str(exc)
            )
            return RegistryLookupResult(
                country="AU",
                coverage_status="COVERED",
                registry_name="abr_au",
                lookup_outcome="REGISTRY_UNAVAILABLE",
                limitations=[f"Australian Business Register request failed ({type(exc).__name__})."],
            )


class CanadaOrgBookAdapter(RegistryAdapter):
    """Canadian OrgBook free public registry API (https://orgbook.gov.bc.ca/api/v4/)."""

    adapter_name = "ca_orgbook"
    supported_countries = ("CA",)
    requires_credentials = False

    def lookup(
        self,
        db: Session,
        *,
        company_name: str,
        country_iso: str,
        timeout: int,
        job_id: uuid.UUID | None = None,
    ) -> RegistryLookupResult:
        t0 = time.perf_counter()
        try:
            with httpx.Client(timeout=timeout, trust_env=False) as client:
                r = client.get(
                    "https://orgbook.gov.bc.ca/api/v4/search/topic",
                    params={"q": company_name, "inactive": "any", "latest": "true"},
                )
                r.raise_for_status()
                results = r.json().get("results") or []
            lat = int((time.perf_counter() - t0) * 1000)
            provider_manager.finalize_reservation(
                db, None, provider="ca_orgbook", operation="registry_lookup", job_id=job_id, success=True, latency_ms=lat
            )
            matches: list[dict[str, Any]] = []
            for item in results:
                names = item.get("names") or []
                entity_name = (names[0].get("text") if names else "") or item.get("source_id") or ""
                if entity_name and _is_strong_name_match(company_name, entity_name):
                    matches.append({"item": item, "name": entity_name})
            if len(matches) > 1:
                return RegistryLookupResult(
                    country="CA",
                    coverage_status="COVERED",
                    registry_name="ca_orgbook",
                    lookup_outcome="AMBIGUOUS_MATCH",
                    candidate_matches=[{"registration_number": m["item"].get("source_id"), "legal_name": m["name"]} for m in matches[:5]],
                    match_confidence=0.4,
                    match_reasoning=f"Multiple Canadian OrgBook records ({len(matches)}) matched '{company_name}'.",
                )
            if not matches:
                return RegistryLookupResult(
                    country="CA",
                    coverage_status="COVERED",
                    registry_name="ca_orgbook",
                    lookup_outcome="NOT_FOUND",
                    match_reasoning="No exact match in Canadian OrgBook public index; federal or non-participating provincial registrations may exist.",
                    limitations=["OrgBook covers participating Canadian jurisdictions (primarily BC / VON) without interactive portal scraping."],
                )
            top = matches[0]["item"]
            legal_name = matches[0]["name"]
            source_id = str(top.get("source_id") or "")
            inactive_flag = bool(top.get("inactive"))
            status = "Historical / Inactive" if inactive_flag else "Active"
            warnings = ["Canadian OrgBook entity is marked Historical/Inactive"] if inactive_flag else []
            return RegistryLookupResult(
                country="CA",
                coverage_status="COVERED",
                registry_name="ca_orgbook",
                match_found=True,
                lookup_outcome="MATCHED",
                company_active=not inactive_flag,
                registration_number=source_id or None,
                legal_name=legal_name,
                legal_status=status,
                registered_address="Canada (OrgBook Public Registry)",
                match_confidence=0.82,
                match_reasoning=f"Matched Canadian OrgBook record {source_id or 'N/A'} for '{legal_name}'.",
                official_warnings=warnings,
                source_url=f"https://orgbook.gov.bc.ca/entity/{source_id}" if source_id else "https://orgbook.gov.bc.ca/",
                raw_record=top,
                limitations=["Canadian OrgBook publishes registration status without officer details."],
            )
        except Exception as exc:
            lat = int((time.perf_counter() - t0) * 1000)
            provider_manager.finalize_reservation(
                db, None, provider="ca_orgbook", operation="registry_lookup", job_id=job_id, success=False, latency_ms=lat, error=str(exc)
            )
            return RegistryLookupResult(
                country="CA",
                coverage_status="COVERED",
                registry_name="ca_orgbook",
                lookup_outcome="REGISTRY_UNAVAILABLE",
                limitations=[f"Canadian OrgBook API unavailable ({type(exc).__name__})."],
            )


class IndiaMcaPublicAdapter(RegistryAdapter):
    """
    India MCA / authorized OGD public dataset adapter (https://www.mca.gov.in/).
    Never bypasses interactive CAPTCHA walls and never requires GST, PAN, or CIN input.
    """

    adapter_name = "mca_india"
    supported_countries = ("IN",)
    requires_credentials = True

    def lookup(
        self,
        db: Session,
        *,
        company_name: str,
        country_iso: str,
        timeout: int,
        job_id: uuid.UUID | None = None,
    ) -> RegistryLookupResult:
        settings = get_settings()
        ogd_key = settings.data_gov_in_api_key.strip()
        if not ogd_key:
            return RegistryLookupResult(
                country="IN",
                coverage_status="NOT_COVERED",
                registry_name="mca_india",
                lookup_outcome="REGISTRY_UNAVAILABLE",
                match_reasoning=(
                    "India MCA interactive master-data verification is respected and never bypassed; "
                    "no automated OGD API key configured."
                ),
                limitations=[
                    "Official MCA portal (mca.gov.in) enforces interactive verification; automated lookup requires an authorized OGD dataset key (DATA_GOV_IN_API_KEY) and does not require GST/PAN/CIN input."
                ],
            )
        t0 = time.perf_counter()
        try:
            with httpx.Client(timeout=timeout, trust_env=False) as client:
                r = client.get(
                    "https://api.data.gov.in/resource/4dbe5667-7b6b-41d7-82af-211562424d9a",
                    params={"api-key": ogd_key, "format": "json", "filters[CompanyName]": company_name, "limit": 5},
                )
                r.raise_for_status()
                records = r.json().get("records") or []
            lat = int((time.perf_counter() - t0) * 1000)
            provider_manager.finalize_reservation(
                db, None, provider="mca_india", operation="registry_lookup", job_id=job_id, success=True, latency_ms=lat
            )
            matches = [rec for rec in records if _is_strong_name_match(company_name, str(rec.get("CompanyName") or rec.get("company_name") or ""))]
            if len(matches) > 1:
                return RegistryLookupResult(
                    country="IN",
                    coverage_status="COVERED",
                    registry_name="mca_india",
                    lookup_outcome="AMBIGUOUS_MATCH",
                    candidate_matches=[{"registration_number": m.get("CIN") or m.get("cin"), "legal_name": m.get("CompanyName") or m.get("company_name")} for m in matches[:5]],
                    match_confidence=0.4,
                    match_reasoning=f"Multiple Indian MCA OGD records ({len(matches)}) matched '{company_name}'.",
                )
            if not matches:
                return RegistryLookupResult(
                    country="IN",
                    coverage_status="COVERED",
                    registry_name="mca_india",
                    lookup_outcome="NOT_FOUND",
                    match_reasoning=f"No exact match found in authorized MCA OGD dataset for '{company_name}'.",
                )
            top = matches[0]
            cin = str(top.get("CIN") or top.get("cin") or "")
            legal_name = str(top.get("CompanyName") or top.get("company_name") or company_name)
            status = str(top.get("CompanyStatus") or top.get("company_status") or "Unknown")
            active = _is_company_active(status)
            warnings = [f"MCA company status is '{status}'"] if active is False else []
            return RegistryLookupResult(
                country="IN",
                coverage_status="COVERED",
                registry_name="mca_india",
                match_found=True,
                lookup_outcome="MATCHED",
                company_active=active,
                registration_number=cin or None,
                legal_name=legal_name,
                legal_status=status,
                registered_address=str(top.get("Registered_Office_Address") or top.get("registered_office_address") or "") or None,
                incorporation_date=str(top.get("CompanyRegistrationdate_date") or top.get("date_of_incorporation") or "") or None,
                match_confidence=0.83,
                match_reasoning=f"Matched authorized MCA dataset record {cin or 'N/A'} for '{legal_name}'.",
                official_warnings=warnings,
                source_url="https://www.mca.gov.in/content/mca/global/en/mca/master-data/MDS.html",
                raw_record=top,
                limitations=["Director DIN details require interactive MCA verification and are omitted unless publicly authorized."],
            )
        except Exception as exc:
            lat = int((time.perf_counter() - t0) * 1000)
            provider_manager.finalize_reservation(
                db, None, provider="mca_india", operation="registry_lookup", job_id=job_id, success=False, latency_ms=lat, error=str(exc)
            )
            return RegistryLookupResult(
                country="IN",
                coverage_status="NOT_COVERED",
                registry_name="mca_india",
                lookup_outcome="REGISTRY_UNAVAILABLE",
                limitations=[f"Authorized MCA OGD dataset request failed ({type(exc).__name__})."],
            )


class GleifAdapter(RegistryAdapter):
    """Global Legal Entity Identifier Foundation (GLEIF) public API (https://api.gleif.org/api/v1/lei-records)."""

    adapter_name = "gleif"
    supported_countries = ("*",)
    requires_credentials = False

    def lookup(
        self,
        db: Session,
        *,
        company_name: str,
        country_iso: str,
        timeout: int,
        job_id: uuid.UUID | None = None,
    ) -> RegistryLookupResult:
        t0 = time.perf_counter()
        try:
            with httpx.Client(timeout=timeout, trust_env=False) as client:
                r = client.get(
                    "https://api.gleif.org/api/v1/lei-records",
                    params={"filter[entity.legalName]": company_name, "page[size]": 5},
                )
                lat = int((time.perf_counter() - t0) * 1000)
                if r.status_code != 200:
                    provider_manager.finalize_reservation(
                        db, None, provider="gleif", operation="registry_lookup", job_id=job_id, success=False, latency_ms=lat, error=f"HTTP {r.status_code}"
                    )
                    return RegistryLookupResult(
                        country=country_iso,
                        coverage_status="NOT_COVERED",
                        registry_name="gleif",
                        lookup_outcome="REGISTRY_UNAVAILABLE",
                        limitations=[f"GLEIF API returned HTTP {r.status_code}."],
                    )
                data = r.json().get("data", [])
                provider_manager.finalize_reservation(
                    db, None, provider="gleif", operation="registry_lookup", job_id=job_id, success=True, latency_ms=lat
                )
                country_code = _normalize_country_iso2(country_iso)
                matches = []
                for row in data:
                    entity = row.get("attributes", {}).get("entity", {})
                    record_country = entity.get("legalAddress", {}).get("country")
                    legal_name = entity.get("legalName", {}).get("name") or ""
                    if row.get("id") and _is_strong_name_match(company_name, legal_name) and (
                        len(country_code) != 2 or country_code in ("WORLDWIDE", "GLOBAL") or country_code == record_country
                    ):
                        matches.append(row)
                if len(matches) > 1:
                    return RegistryLookupResult(
                        country=country_iso,
                        coverage_status="NOT_COVERED",
                        registry_name="gleif",
                        lookup_outcome="AMBIGUOUS_MATCH",
                        candidate_matches=[
                            {
                                "registration_number": m.get("id"),
                                "legal_name": ((m.get("attributes") or {}).get("entity") or {}).get("legalName", {}).get("name"),
                                "country": ((m.get("attributes") or {}).get("entity") or {}).get("legalAddress", {}).get("country"),
                            }
                            for m in matches[:5]
                        ],
                        match_confidence=0.4,
                        match_reasoning=f"Multiple distinct GLEIF LEI records ({len(matches)}) matched '{company_name}'.",
                    )
                if not matches:
                    return RegistryLookupResult(
                        country=country_iso,
                        coverage_status="NOT_COVERED",
                        registry_name="gleif",
                        lookup_outcome="NOT_FOUND",
                        match_reasoning="Entity not found in GLEIF LEI database; non-appearance does not imply a company is unregistered.",
                        limitations=["GLEIF covers only entities with a Legal Entity Identifier (LEI)."],
                    )
                rec = matches[0]
                attrs = rec.get("attributes", {})
                ent = attrs.get("entity", {})
                addr = ent.get("legalAddress", {})
                addr_parts = [*(addr.get("addressLines") or []), addr.get("city"), addr.get("postalCode"), addr.get("country")]
                lei = rec.get("id")
                legal_name = ent.get("legalName", {}).get("name")
                status = ent.get("status")
                active = _is_company_active(status)
                warnings = [f"GLEIF entity status is '{status}'"] if active is False else []
                inc_date = ent.get("creationDate") or (attrs.get("registration") or {}).get("initialRegistrationDate")
                return RegistryLookupResult(
                    country=addr.get("country", ""),
                    coverage_status="COVERED",
                    registry_name="gleif",
                    match_found=True,
                    lookup_outcome="MATCHED",
                    company_active=active,
                    registration_number=lei,
                    legal_name=legal_name,
                    legal_status=status,
                    registered_address=", ".join([p for p in addr_parts if p]),
                    incorporation_date=str(inc_date)[:32] if inc_date else None,
                    match_confidence=0.82,
                    match_reasoning=f"Matched GLEIF LEI record {lei} for '{legal_name}'.",
                    official_warnings=warnings,
                    source_url=f"https://search.gleif.org/#/record/{lei}",
                    raw_record=attrs,
                    limitations=["GLEIF records cover entities with a Legal Entity Identifier (LEI) and do not publish corporate directors."],
                )
        except Exception as exc:
            lat = int((time.perf_counter() - t0) * 1000)
            provider_manager.finalize_reservation(
                db, None, provider="gleif", operation="registry_lookup", job_id=job_id, success=False, latency_ms=lat, error=str(exc)
            )
            return RegistryLookupResult(
                country=country_iso,
                coverage_status="NOT_COVERED",
                registry_name="gleif",
                lookup_outcome="REGISTRY_UNAVAILABLE",
                limitations=[f"GLEIF API unavailable ({type(exc).__name__})."],
            )


ADAPTER_REGISTRY: dict[str, RegistryAdapter] = {
    "companies_house": CompaniesHouseAdapter(),
    "sec_edgar": SecEdgarAdapter(),
    "abr_au": AustraliaAbrAdapter(),
    "ca_orgbook": CanadaOrgBookAdapter(),
    "mca_india": IndiaMcaPublicAdapter(),
    "gleif": GleifAdapter(),
}


def get_jurisdiction_adapters(country: str) -> tuple[str, list[RegistryAdapter]]:
    """Select jurisdiction coverage status and ordered RegistryAdapter instances."""
    coverage_status, keys = get_country_coverage(country)
    adapters = [ADAPTER_REGISTRY[k] for k in keys if k in ADAPTER_REGISTRY]
    return coverage_status, adapters


def _query_companies_house(db: Session, name: str, api_key: str, timeout: int, job_id: uuid.UUID | None) -> RegistryLookupResult | None:
    res = ADAPTER_REGISTRY["companies_house"].lookup(db, company_name=name, country_iso="GB", timeout=timeout, job_id=job_id)
    return res if res.match_found else None


def _query_sec_edgar(db: Session, name: str, user_agent: str, timeout: int, job_id: uuid.UUID | None) -> RegistryLookupResult | None:
    res = ADAPTER_REGISTRY["sec_edgar"].lookup(db, company_name=name, country_iso="US", timeout=timeout, job_id=job_id)
    return res if res.match_found else None


def _query_gleif(db: Session, name: str, timeout: int, job_id: uuid.UUID | None, *, country: str = "") -> RegistryLookupResult | None:
    res = ADAPTER_REGISTRY["gleif"].lookup(db, company_name=name, country_iso=country, timeout=timeout, job_id=job_id)
    return res if res.match_found else None


def lookup_company_registry(
    db: Session,
    *,
    company_name: str,
    country: str,
    candidate_names: list[str] | None = None,
    job_id: uuid.UUID | None = None,
) -> RegistryLookupResult:
    """Query jurisdiction-specific RegistryAdapters and preserve explicit coverage/unavailability/ambiguity outcomes."""
    settings = get_settings()
    coverage_status, adapters = get_jurisdiction_adapters(country)
    country_iso = _normalize_country_iso2(country)
    # Website titles are self-reported. They cannot replace the submitted identity for a registry match.
    cache_key = f"exact-match:{country.upper()}:{company_name.lower()}"

    if any(a.adapter_name == "companies_house" for a in adapters) and not settings.companies_house_api_key.strip():
        coverage_status = "NOT_COVERED"
    elif any(a.adapter_name == "abr_au" for a in adapters) and not settings.abr_guid.strip():
        coverage_status = "NOT_COVERED"
    elif any(a.adapter_name == "mca_india" for a in adapters) and settings.data_gov_in_api_key.strip():
        coverage_status = "COVERED"

    cached = provider_manager.get_cached(db, "registry", cache_key)
    if cached is not None:
        provider_manager.finalize_reservation(
            db, None, provider=cached.get("registry_name", "gleif"), operation="registry_lookup", job_id=job_id, success=True, cached=True
        )
        cached_copy = dict(cached)
        officers = [RegistryOfficer(**o) for o in cached_copy.pop("officers", [])]
        res = RegistryLookupResult(**cached_copy)
        res.officers = officers
        return res

    limitations: list[str] = []
    if coverage_status == "NOT_COVERED":
        limitations.append(
            f"Primary national corporate registry for '{country}' is NOT_COVERED by free non-interactive APIs; "
            "global GLEIF lookup covers only LEI holders."
        )

    saw_unavailable = False
    primary_unavailable = False
    saw_not_found = False
    primary_registry = adapters[0].adapter_name if adapters else "gleif"

    for adapter in adapters:
        res = adapter.lookup(
            db,
            company_name=company_name,
            country_iso=country_iso,
            timeout=settings.provider_timeout_seconds,
            job_id=job_id,
        )
        if res.match_found:
            res.coverage_status = coverage_status
            res.limitations = list(dict.fromkeys([*limitations, *res.limitations]))
            _cache_registry(db, cache_key, res, settings.cache_ttl_registry_seconds)
            return res
        if res.lookup_outcome == "AMBIGUOUS_MATCH":
            res.coverage_status = coverage_status
            res.limitations = list(dict.fromkeys([*limitations, *res.limitations]))
            return res
        if res.lookup_outcome == "REGISTRY_UNAVAILABLE":
            saw_unavailable = True
            if adapter.adapter_name != "gleif" and coverage_status == "COVERED":
                primary_unavailable = True
            limitations.extend(res.limitations)
        elif res.lookup_outcome == "NOT_FOUND":
            saw_not_found = True
            limitations.extend(res.limitations)

    if coverage_status == "NOT_COVERED" and not any(a.adapter_name != "gleif" and a.is_available()[0] for a in adapters):
        outcome = "JURISDICTION_NOT_COVERED"
    elif primary_unavailable or (saw_unavailable and not saw_not_found):
        outcome = "REGISTRY_UNAVAILABLE"
    elif saw_not_found:
        outcome = "NOT_FOUND"
    else:
        outcome = "JURISDICTION_NOT_COVERED"

    reasoning = (
        f"Jurisdiction '{country}' primary registry is not covered by automated free APIs; absence from GLEIF does not imply an unregistered business."
        if outcome == "JURISDICTION_NOT_COVERED"
        else (
            "Configured registry adapter was unavailable or blocked by interactive verification; unable to confirm registration status."
            if outcome == "REGISTRY_UNAVAILABLE"
            else "No matching registration found in queried public registries; absence from SEC EDGAR or GLEIF does not prove a company is unregistered."
        )
    )
    return RegistryLookupResult(
        country=country,
        coverage_status=coverage_status,
        registry_name=primary_registry,
        match_found=False,
        lookup_outcome=outcome,
        match_reasoning=reasoning,
        limitations=list(dict.fromkeys(limitations)),
    )


def _cache_registry(db: Session, cache_key: str, res: RegistryLookupResult, ttl: int) -> None:
    payload = res.__dict__.copy()
    payload["officers"] = [o.__dict__ for o in res.officers]
    provider_manager.put_cached(db, "registry", cache_key, cache_key, payload, ttl)
