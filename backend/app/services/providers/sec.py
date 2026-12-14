"""Structured SEC access with explicit identification and no access bypass."""
from __future__ import annotations

import re
import httpx
from app.core.config import get_settings
from app.services.providers.manager import provider_manager
from app.services.pipeline.normalization import normalize_company_name


def authorized_user_agent(value: str) -> bool:
    return bool(re.search(r"[^\s@]+@[^\s@]+\.[^\s@]+", value or "")) and not any(
        placeholder in value.lower() for placeholder in ("example.com", "example.org", "your-email", "changeme"))


def sec_json(db, url, *, job_id=None):
    settings = get_settings()
    if not authorized_user_agent(settings.sec_edgar_user_agent):
        raise PermissionError("SEC_EDGAR_USER_AGENT requires a real authorized contact")
    cached = provider_manager.get_cached(db, "sec_edgar", "structured-v2:" + url)
    if cached is not None:
        return cached
    reservation = provider_manager.reserve_quota(db, "sec_edgar", job_id=job_id)
    if reservation is None:
        raise RuntimeError("SEC request budget exhausted")
    try:
        def fetch():
            with httpx.Client(timeout=min(15, settings.provider_timeout_seconds), trust_env=False) as client:
                response = client.get(url, headers={"User-Agent": settings.sec_edgar_user_agent, "Accept": "application/json"})
                response.raise_for_status()
                if len(response.content) > 12_000_000:
                    raise ValueError("SEC payload exceeds response budget")
                return response.json()
        data = provider_manager.execute_with_policy("sec_edgar", fetch, max_retries=0)
        provider_manager.finalize_reservation(db, reservation, provider="sec_edgar", operation="financial_filing", job_id=job_id, success=True)
        provider_manager.put_cached(db, "sec_edgar", "structured-v2:" + url, url, data, 86400)
        return data
    except Exception as exc:
        provider_manager.finalize_reservation(db, reservation, provider="sec_edgar", operation="financial_filing", job_id=job_id, success=False, error=str(exc))
        raise


def discover_sec_entity(db, name, *, job_id=None):
    tickers = sec_json(db, "https://www.sec.gov/files/company_tickers.json", job_id=job_id)
    matches = {str(row["cik_str"]): row for row in tickers.values()
               if row.get("cik_str") and normalize_company_name(row.get("title", "")) == normalize_company_name(name)}
    if len(matches) != 1:
        return {"outcome": "AMBIGUOUS_MATCH" if matches else "NOT_FOUND", "candidates": list(matches.values())}
    cik = next(iter(matches))
    data = sec_json(db, f"https://data.sec.gov/submissions/CIK{cik.zfill(10)}.json", job_id=job_id)
    if normalize_company_name(data.get("name", "")) != normalize_company_name(name) or int(data.get("cik", -1)) != int(cik):
        return {"outcome": "AMBIGUOUS_MATCH", "candidates": list(matches.values())}
    return {"outcome": "MATCHED", "cik": cik, "submissions": data}


def financial_metrics(raw):
    """Keep period, units and filing attribution; do not confuse quarters with annual revenue."""
    output = {}
    gaap = raw.get("facts", {}).get("us-gaap", {})
    for field, tags in {"revenue": ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet"],
                        "net_income": ["NetIncomeLoss"], "assets": ["Assets"]}.items():
        candidates = []
        for tag in tags:
            for currency, entries in gaap.get(tag, {}).get("units", {}).items():
                for entry in entries:
                    if entry.get("form") not in ("10-K", "20-F", "40-F") or not isinstance(entry.get("val"), (int, float)):
                        continue
                    if field != "assets":
                        from datetime import date
                        try:
                            days = (date.fromisoformat(entry["end"]) - date.fromisoformat(entry["start"])).days
                        except (KeyError, ValueError):
                            continue
                        if not 300 <= days <= 400:
                            continue
                    candidates.append({"value": entry["val"], "currency": currency, "start": entry.get("start"),
                                       "end": entry.get("end"), "filed": entry.get("filed"), "accession": entry.get("accn"), "tag": tag})
        if candidates:
            output[field] = max(candidates, key=lambda row: (row.get("end") or "", row.get("filed") or ""))
    return output
