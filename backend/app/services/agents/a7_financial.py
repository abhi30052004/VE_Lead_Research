from __future__ import annotations

import base64
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import enforce_legal_safe_language, sanitize_untrusted_text
from app.schemas.research import (
    BusinessActivityReport,
    FinancialReport,
    LegalReport,
    ReputationReport,
    WebsiteReport,
)
from app.services.agents.base import create_evidence, filter_valid_evidence_ids
from app.services.llm import llm_manager
from app.services.orchestrator.budget_manager import SharedResearchBudget
from app.services.pipeline.normalization import normalize_company_name
from app.services.providers.manager import provider_manager
from app.services.providers.search import SearchUnavailable, search_web_public

logger = get_logger(__name__)

_FUNDING_RE = re.compile(r"\b(?:raised|series\s+[a-d]|seed\s+round|funding|acquired|acquisition|ipo|annual\s+report)\b", re.I)


def _fetch_sec_company_facts(db: Session, cik_raw: str, user_agent: str, timeout: int, job_id: uuid.UUID | None) -> dict[str, Any] | None:
    cik_digits = re.sub(r"\D", "", cik_raw or "")
    if not cik_digits:
        return None
    cik10 = cik_digits.zfill(10)
    cache_key = f"companyfacts:{cik10}"
    cached = provider_manager.get_cached(db, "sec_edgar", cache_key)
    if cached is not None:
        provider_manager.finalize_reservation(
            db, None, provider="sec_edgar", operation="financial_filing", job_id=job_id, success=True, cached=True
        )
        return cached

    url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik10}.json"
    t0 = time.perf_counter()
    try:
        def _do_get() -> dict[str, Any]:
            with httpx.Client(timeout=timeout, trust_env=False) as client:
                r = client.get(url, headers={"User-Agent": user_agent, "Accept": "application/json"})
                r.raise_for_status()
                if len(r.content) > 8_000_000:
                    raise ValueError("SEC CompanyFacts payload exceeded cap")
                return r.json()

        raw = provider_manager.execute_with_policy("sec_edgar", _do_get)
        lat = int((time.perf_counter() - t0) * 1000)
        provider_manager.finalize_reservation(
            db, None, provider="sec_edgar", operation="financial_filing", job_id=job_id, success=True, latency_ms=lat
        )

        us_gaap = ((raw.get("facts") or {}).get("us-gaap") or {})
        rev_val: float | None = None
        rev_curr: str | None = None
        rev_period: str | None = None
        for tag in ("RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet"):
            units = (us_gaap.get(tag) or {}).get("units") or {}
            for unit_key, entries in units.items():
                annual = [
                    e for e in (entries or [])
                    if isinstance(e, dict) and e.get("form") in ("10-K", "20-F", "40-F") and isinstance(e.get("val"), (int, float))
                ]
                if not annual:
                    annual = [e for e in (entries or []) if isinstance(e, dict) and isinstance(e.get("val"), (int, float))]
                if annual:
                    latest = max(annual, key=lambda e: str(e.get("end") or e.get("filed") or ""))
                    rev_val = float(latest["val"])
                    rev_curr = str(unit_key)
                    end_dt = str(latest.get("end") or "")
                    fy = latest.get("fy")
                    fp = latest.get("fp")
                    rev_period = f"FY{fy} {fp or ''} (ended {end_dt})".strip() if fy else (end_dt or None)
                    break
            if rev_val is not None:
                break

        emp_count: int | None = None
        dei = ((raw.get("facts") or {}).get("dei") or {})
        for emp_tag in ("EntityNumberOfEmployees",):
            emp_entries = (((dei.get(emp_tag) or {}).get("units") or {}).get("pure") or [])
            if emp_entries:
                latest_emp = max(emp_entries, key=lambda e: str(e.get("end") or e.get("filed") or ""))
                if isinstance(latest_emp.get("val"), (int, float)):
                    emp_count = int(latest_emp["val"])

        summary_payload = {
            "cik10": cik10,
            "source_url": f"https://www.sec.gov/edgar/browse/?CIK={cik_digits}",
            "revenue": rev_val,
            "currency": rev_curr,
            "reporting_period": rev_period,
            "employee_count": emp_count,
            "entity_name": raw.get("entityName"),
        }
        provider_manager.put_cached(db, "sec_edgar", cache_key, url, summary_payload, settings.cache_ttl_registry_seconds if (settings := get_settings()) else 604800)
        return summary_payload
    except Exception as exc:
        lat = int((time.perf_counter() - t0) * 1000)
        provider_manager.finalize_reservation(
            db, None, provider="sec_edgar", operation="financial_filing", job_id=job_id, success=False, latency_ms=lat, error=str(exc)
        )
        logger.debug("SEC CompanyFacts lookup failed for %s: %s", cik10, exc)
        return None


def _fetch_ch_accounts_filings(db: Session, company_num: str, api_key: str, timeout: int, job_id: uuid.UUID | None) -> list[dict[str, str]]:
    if not company_num or not api_key:
        return []
    cache_key = f"ch-accounts:{company_num}"
    cached = provider_manager.get_cached(db, "companies_house", cache_key)
    if cached is not None:
        return cached.get("items", [])

    token = base64.b64encode(f"{api_key}:".encode("utf-8")).decode("ascii")
    headers = {"Authorization": f"Basic {token}"}
    url = f"https://api.company-information.service.gov.uk/company/{company_num}/filing-history"
    t0 = time.perf_counter()
    try:
        with httpx.Client(timeout=timeout, trust_env=False) as client:
            r = client.get(url, params={"category": "accounts", "items_per_page": 3}, headers=headers)
            r.raise_for_status()
            items = [
                {
                    "date": str(it.get("date") or ""),
                    "description": str(it.get("description") or ""),
                    "made_up_date": str((it.get("description_values") or {}).get("made_up_date") or ""),
                }
                for it in (r.json().get("items") or [])[:3]
            ]
        provider_manager.finalize_reservation(
            db, None, provider="companies_house", operation="financial_filing", job_id=job_id, success=True, latency_ms=int((time.perf_counter() - t0) * 1000)
        )
        provider_manager.put_cached(db, "companies_house", cache_key, url, {"items": items}, get_settings().cache_ttl_registry_seconds)
        return items
    except Exception as exc:
        provider_manager.finalize_reservation(
            db, None, provider="companies_house", operation="financial_filing", job_id=job_id, success=False, latency_ms=int((time.perf_counter() - t0) * 1000), error=str(exc)
        )
        return []


def _assess_maturity(
    *,
    is_public_reporting: bool,
    website_report: WebsiteReport,
    legal_report: LegalReport,
    funding_signals: list[str],
) -> str:
    if is_public_reporting:
        return "Public / SEC-Reporting"
    age = website_report.domain_age_days
    if age is not None and age >= 1095 and (legal_report.match_found or website_report.reachable):
        return "Established"
    if age is not None and age >= 180:
        return "Developing"
    if funding_signals and website_report.reachable:
        return "Developing"
    if age is not None and age < 180:
        return "Early / Nascent"
    return "Unknown"


def _derive_size_range_estimate(reputation_report: ReputationReport, business_report: BusinessActivityReport) -> str | None:
    """Label any inferred employee range strictly as an evidence-based estimate (never precise fabrication)."""
    for sig in reputation_report.employee_presence_signals:
        m = re.search(r"(\d[\d,]*)\+?\s+employees", sig, re.I)
        if m:
            num = int(m.group(1).replace(",", ""))
            if num <= 10:
                return "Estimate: 1-10 employees (derived from public profile snippet)"
            if num <= 50:
                return "Estimate: 11-50 employees (derived from public profile snippet)"
            if num <= 200:
                return "Estimate: 51-200 employees (derived from public profile snippet)"
            if num <= 1000:
                return "Estimate: 201-1,000 employees (derived from public profile snippet)"
            return "Estimate: 1,000+ employees (derived from public profile snippet)"
    if business_report.hiring_and_expansion_signals:
        return "Estimate: Active hiring observed; exact headcount unverified"
    return None


def run_a7_financial_investigator(
    db: Session,
    *,
    company_id: uuid.UUID,
    job_id: uuid.UUID,
    company_name: str,
    country: str,
    website_report: WebsiteReport,
    legal_report: LegalReport,
    reputation_report: ReputationReport,
    business_report: BusinessActivityReport,
    budget: SharedResearchBudget | None = None,
) -> tuple[FinancialReport, str, str, int]:
    """
    A7 Financial Intelligence Agent:
    Collects public financial filings (SEC EDGAR XBRL CompanyFacts, UK Companies House accounts filings)
    and public funding/acquisition announcements where available. Uses NOT_AVAILABLE for private entities
    without reliable disclosures and never fabricates revenue or precise employee counts.
    """
    settings = get_settings()
    evidence_ids: list[str] = []
    filings_checked: list[str] = []
    limitations: list[str] = []
    missing_info: list[str] = []
    funding_and_acqs: list[str] = []
    expansion_and_hiring: list[str] = list(business_report.hiring_and_expansion_signals[:5])

    disclosure_status = "NOT_AVAILABLE"
    reporting_period: str | None = None
    currency: str | None = None
    reported_revenue: float | None = None
    revenue_display: str | None = None
    reported_employee_count: int | None = None
    is_public_reporting = False

    # 1. SEC EDGAR CompanyFacts XBRL (when legal_report matched a US SEC-reporting CIK)
    if legal_report.match_found and legal_report.registry_used == "sec_edgar" and legal_report.registration_number:
        filings_checked.append("sec_edgar_companyfacts")
        facts = _fetch_sec_company_facts(
            db,
            legal_report.registration_number,
            settings.sec_edgar_user_agent,
            settings.provider_timeout_seconds,
            job_id,
        )
        if facts and facts.get("revenue") is not None:
            is_public_reporting = True
            reported_revenue = float(facts["revenue"])
            currency = facts.get("currency") or "USD"
            reporting_period = facts.get("reporting_period")
            revenue_display = f"{currency} {reported_revenue:,.0f}"
            reported_employee_count = facts.get("employee_count")
            disclosure_status = "AVAILABLE"
            ev = create_evidence(
                db,
                company_id=company_id,
                job_id=job_id,
                agent="A7_FINANCIAL",
                title=f"SEC EDGAR Financial Filing ({reporting_period or 'Latest'})",
                summary=f"Reported revenue {revenue_display} for {reporting_period or 'latest period'}.",
                url=facts["source_url"],
                source_type="financial_sec_edgar",
                excerpt=f"Entity: {facts.get('entity_name') or company_name} | Revenue: {revenue_display} | Period: {reporting_period or 'N/A'}",
                verification_status="VERIFIED",
                confidence=0.92,
                related_score_factor="financial_disclosure",
                is_primary_source=True,
            )
            evidence_ids.append(str(ev.id))
        else:
            limitations.append("SEC EDGAR XBRL financial facts could not be retrieved or revenue tag was absent.")

    # 2. Companies House Accounts Filing History (UK)
    if legal_report.match_found and legal_report.registry_used == "companies_house" and legal_report.registration_number and settings.companies_house_api_key:
        filings_checked.append("companies_house_accounts")
        ch_items = _fetch_ch_accounts_filings(
            db,
            legal_report.registration_number,
            settings.companies_house_api_key.strip(),
            settings.provider_timeout_seconds,
            job_id,
        )
        if ch_items:
            latest = ch_items[0]
            reporting_period = latest.get("made_up_date") or latest.get("date") or None
            if disclosure_status == "NOT_AVAILABLE":
                disclosure_status = "PARTIAL"
            ev_ch = create_evidence(
                db,
                company_id=company_id,
                job_id=job_id,
                agent="A7_FINANCIAL",
                title=f"Companies House Accounts Filing ({latest.get('date') or 'Latest'})",
                summary=f"Accounts filing recorded ({latest.get('description') or 'annual accounts'}); numeric revenue figures require document extraction.",
                url=f"https://find-and-update.company-information.service.gov.uk/company/{legal_report.registration_number}/filing-history",
                source_type="financial_companies_house",
                excerpt=f"Filing date: {latest.get('date')} | Description: {latest.get('description')} | Made up to: {latest.get('made_up_date')}",
                verification_status="VERIFIED",
                confidence=0.85,
                related_score_factor="financial_disclosure",
                is_primary_source=True,
            )
            evidence_ids.append(str(ev_ch.id))
            limitations.append("UK Companies House filing metadata confirms accounts submission dates; private SME micro-entity filings may omit turnover figures.")

    # 3. Public funding / acquisition / annual report announcements (budget-guarded)
    norm_target = normalize_company_name(company_name)
    domain_clean = (website_report.domain or "").lower().removeprefix("www.")
    can_search = True if budget is None else budget.can_spend("search", 1)
    q = f'"{company_name}" (funding OR raised OR acquisition OR "annual report" OR expansion)'
    if can_search and (budget is None or budget.record_query(q)):
        if budget is not None:
            budget.spend("search", 1)
        try:
            hits = search_web_public(db, q, job_id=job_id, max_results=4)
            for hit in hits:
                blob = f"{hit.title} {hit.snippet}".lower()
                matches_entity = (
                    (domain_clean and re.search(rf"(?<![\w.-]){re.escape(domain_clean)}(?![\w.-])", blob))
                    or (norm_target and re.search(rf"(?<![\w]){re.escape(norm_target)}(?![\w])", blob))
                )
                if not matches_entity or not _FUNDING_RE.search(blob):
                    continue
                ev_f = create_evidence(
                    db,
                    company_id=company_id,
                    job_id=job_id,
                    agent="A7_FINANCIAL",
                    title=hit.title or "Public financial/expansion news",
                    summary=enforce_legal_safe_language(hit.snippet[:300]),
                    url=hit.url,
                    source_type=f"financial_search_{hit.provider}",
                    excerpt=hit.snippet,
                    verification_status="PARTIALLY_VERIFIED",
                    confidence=0.62,
                    related_score_factor="financial_disclosure",
                    is_primary_source=False,
                )
                evidence_ids.append(str(ev_f.id))
                funding_and_acqs.append(sanitize_untrusted_text(f"{hit.title}: {hit.snippet[:180]}", max_len=240))
        except SearchUnavailable:
            limitations.append("Public web search for funding/acquisition news was unavailable.")

    if disclosure_status == "NOT_AVAILABLE":
        missing_info.append("Audited revenue, currency, and reporting period unavailable (private company or no public filings)")
        limitations.append("Private companies often lack public financial filings; NOT_AVAILABLE does not indicate financial distress.")
    if reported_employee_count is None:
        missing_info.append("Verified official employee headcount unavailable")

    size_estimate = None if reported_employee_count is not None else _derive_size_range_estimate(reputation_report, business_report)
    maturity = _assess_maturity(
        is_public_reporting=is_public_reporting,
        website_report=website_report,
        legal_report=legal_report,
        funding_signals=funding_and_acqs,
    )

    if disclosure_status == "AVAILABLE":
        ver_status = "VERIFIED"
    elif disclosure_status == "PARTIAL" or funding_and_acqs:
        ver_status = "PARTIALLY_VERIFIED"
    else:
        ver_status = "UNVERIFIED"

    det_report = FinancialReport(
        disclosure_status=disclosure_status,  # type: ignore[arg-type]
        reporting_period=reporting_period,
        currency=currency,
        reported_revenue=reported_revenue,
        revenue_display=revenue_display,
        reported_employee_count=reported_employee_count,
        estimated_company_size_range=size_estimate,
        funding_and_acquisitions=funding_and_acqs[:6],
        expansion_and_hiring_signals=expansion_and_hiring,
        business_maturity=maturity,
        filings_checked=filings_checked,
        verification_status=ver_status,  # type: ignore[arg-type]
        missing_information=missing_info,
        evidence_ids=list(dict.fromkeys(evidence_ids)),
        limitations=limitations,
        model_used="deterministic:rule-fallback",
    )

    # 4. Optional grounded LLM synthesis (only when evidence exists & budget permits; numeric figures locked to deterministic values)
    valid_ids = set(det_report.evidence_ids)
    if valid_ids and (budget is None or budget.can_spend("llm", 1)):
        if budget is not None:
            budget.spend("llm", 1)
        llm_res = llm_manager.generate_structured(
            system_prompt=(
                "Synthesize public financial disclosures and business maturity strictly from the supplied JSON. "
                "NEVER fabricate revenue, reporting periods, or employee counts. Cite only available evidence_ids."
            ),
            context_payload={
                "company_name": company_name,
                "country": country,
                "deterministic_financial": det_report.model_dump(mode="json"),
                "available_evidence_ids": sorted(valid_ids),
            },
            response_model=FinancialReport,
        )
        if llm_res.available and isinstance(llm_res.parsed, FinancialReport):
            parsed = llm_res.parsed
            cited = filter_valid_evidence_ids(parsed.evidence_ids, valid_ids)
            if cited:
                # Preserve verified numeric fields & disclosure policy deterministically (prevent AI number fabrication)
                parsed.disclosure_status = det_report.disclosure_status
                parsed.reported_revenue = det_report.reported_revenue
                parsed.currency = det_report.currency
                parsed.reporting_period = det_report.reporting_period
                parsed.revenue_display = det_report.revenue_display
                parsed.reported_employee_count = det_report.reported_employee_count
                parsed.estimated_company_size_range = det_report.estimated_company_size_range
                parsed.evidence_ids = cited
                parsed.model_used = f"{llm_res.provider}:{llm_res.model}"
                return parsed, llm_res.provider, llm_res.model, llm_res.tokens_used

    return det_report, "disabled", "deterministic", 0
