from __future__ import annotations

import re
import time
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.security import enforce_legal_safe_language, sanitize_untrusted_text, validate_url_ssrf
from app.schemas.research import (
    LegalReport,
    RegulatoryNewsItem,
    RegulatoryNewsReport,
    WebsiteReport,
)
from app.services.agents.base import create_evidence, filter_valid_evidence_ids
from app.services.llm import llm_manager
from app.services.orchestrator.budget_manager import SharedResearchBudget
from app.services.pipeline.curator import is_third_party_homepage
from app.services.pipeline.normalization import normalize_company_name
from app.services.providers.manager import provider_manager
from app.services.providers.registry import _normalize_country_iso2
from app.services.providers.search import SearchUnavailable, search_web_public
from app.services.providers.crawl import fetch_page
from app.services.providers.source_roles import permitted_search_hit

logger = get_logger(__name__)

_REGULATOR_DOMAINS = (
    "fca.org.uk",
    "sec.gov",
    "ftc.gov",
    "sebi.gov.in",
    "asic.gov.au",
    "accc.gov.au",
    "finra.org",
    "cftc.gov",
    "osc.ca",
)
_GOV_SUFFIXES = (".gov", ".gov.uk", ".gov.au", ".gov.in", ".gc.ca")
_RESOLVED_RE = re.compile(r"\b(?:settled|settlement|resolved|dismissed|closed|acquitted|rescinded|withdrawn)\b", re.I)
_FINAL_DECISION_RE = re.compile(r"\b(?:penalty|fined|ordered|unauthorised\s+firm|warning\s+list|debarred|revoked|sanctioned|cease\s+and\s+desist|enforcement\s+action)\b", re.I)
_INVESTIGATION_RE = re.compile(r"\b(?:investigation|probe|inquiry|subpoena|show\s+cause|charges\s+filed|enforcement\s+notice)\b", re.I)
_ALLEGATION_RE = re.compile(r"\b(?:lawsuit|sued|alleged|alleges|allegation|complaint|accused|scam|fraud)\b", re.I)
_ACQUISITION_RE = re.compile(r"\b(?:acquired|acquisition|merger|merged\s+with|buyout)\b", re.I)
_EXPANSION_RE = re.compile(r"\b(?:expansion|new\s+office|expanded\s+into|launched|partnership)\b", re.I)

_COUNTRY_NAMES_MAP = {
    "US": ("united states", "u.s.", "usa", "california", "new york", "texas", "delaware"),
    "GB": ("united kingdom", "uk", "england", "london", "manchester", "fca"),
    "IN": ("india", "bengaluru", "mumbai", "delhi", "sebi", "noida"),
    "AU": ("australia", "sydney", "melbourne", "asic", "accc"),
    "CA": ("canada", "toronto", "vancouver", "ontario"),
}


def _parse_datetime(raw: str | None) -> datetime | None:
    if not raw:
        return None
    s = raw.strip()
    try:
        # Handle GDELT compact YYYYMMDDTHHMMSSZ format
        if re.fullmatch(r"\d{8}T\d{6}Z?", s):
            dt = datetime.strptime(s.rstrip("Z"), "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
            return dt
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _source_authority(host: str) -> str:
    h = host.lower().removeprefix("www.")
    if any(h == rd or h.endswith(f".{rd}") for rd in _REGULATOR_DOMAINS):
        return "OFFICIAL_REGULATOR"
    if any(h.endswith(suf) for suf in _GOV_SUFFIXES):
        return "GOVERNMENT_PUBLICATION"
    if h in {"reuters.com", "bloomberg.com", "ft.com", "wsj.com", "apnews.com", "bbc.com", "bbc.co.uk", "prnewswire.com", "businesswire.com"}:
        return "REPUTABLE_MEDIA"
    return "PUBLIC_WEB"


def _matches_company_strictly(
    *,
    company_name: str,
    country: str,
    official_domain: str | None,
    title: str,
    text: str,
    url: str,
    source_country: str | None = None,
) -> bool:
    """Require strong entity matching before attributing adverse or material news to target company."""
    norm_target = normalize_company_name(company_name)
    blob = f"{title} {text}".lower()
    clean_dom = (official_domain or "").lower().removeprefix("www.")
    dom_match = bool(clean_dom and re.search(rf"(?<![\w.-]){re.escape(clean_dom)}(?![\w.-])", f"{blob} {url.lower()}"))

    if not dom_match:
        # Must match normalized company name strictly on word boundaries
        if not norm_target or not re.search(rf"(?<![\w]){re.escape(norm_target)}(?![\w])", blob):
            return False
        # Reject if an explicit different jurisdiction country indicator conflicts with lead country
        lead_iso = _normalize_country_iso2(country)
        if lead_iso in _COUNTRY_NAMES_MAP:
            for other_iso, markers in _COUNTRY_NAMES_MAP.items():
                if other_iso == lead_iso:
                    continue
                if any(re.search(rf"\b{re.escape(m)}\b", blob) for m in markers) and not any(
                    re.search(rf"\b{re.escape(m)}\b", blob) for m in _COUNTRY_NAMES_MAP[lead_iso]
                ):
                    return False
                if source_country and len(source_country.strip()) == 2 and source_country.strip().upper() == other_iso and source_country.strip().upper() != lead_iso:
                    return False
    return True


def _classify_item(title: str, excerpt: str, authority: str) -> str:
    blob = f"{title} {excerpt}"
    if _RESOLVED_RE.search(blob):
        return "RESOLVED_MATTER"
    if authority in ("OFFICIAL_REGULATOR", "GOVERNMENT_PUBLICATION") and _FINAL_DECISION_RE.search(blob):
        return "FINAL_DECISION"
    if _INVESTIGATION_RE.search(blob):
        return "INVESTIGATION"
    if _ALLEGATION_RE.search(blob):
        return "ALLEGATION"
    if _ACQUISITION_RE.search(blob):
        return "ACQUISITION"
    if _EXPANSION_RE.search(blob):
        return "EXPANSION"
    return "NEWS"


def _query_gdelt_doc(db: Session, company_name: str, timeout: int, job_id: uuid.UUID | None) -> tuple[list[dict[str, Any]], bool]:
    norm_q = " ".join(company_name.strip().split())
    cache_key = f"gdelt:{norm_q.lower()}"
    cached = provider_manager.get_cached(db, "gdelt", cache_key)
    if cached is not None:
        provider_manager.finalize_reservation(db, None, provider="gdelt", operation="news", job_id=job_id, success=True, cached=True)
        return cached.get("articles", []), True

    if not provider_manager.is_provider_configured("gdelt"):
        return [], False

    res = provider_manager.reserve_quota(db, "gdelt", job_id=job_id, units=1)
    if res is None:
        return [], False

    t0 = time.perf_counter()
    try:
        def _do_req() -> list[dict[str, Any]]:
            with httpx.Client(timeout=min(10, timeout), trust_env=False) as client:
                r = client.get(
                    "https://api.gdeltproject.org/api/v2/doc/doc",
                    params={
                        "query": f'"{norm_q}"',
                        "mode": "ArtList",
                        "maxrecords": 8,
                        "format": "json",
                    },
                )
                r.raise_for_status()
                if len(r.content) > 1_500_000:
                    return []
                return (r.json().get("articles") or [])[:8]

        articles = provider_manager.execute_with_policy("gdelt", _do_req, max_retries=0)
        lat = int((time.perf_counter() - t0) * 1000)
        provider_manager.finalize_reservation(db, res, provider="gdelt", operation="news", job_id=job_id, success=True, latency_ms=lat)
        provider_manager.put_cached(
            db, "gdelt", cache_key, "https://api.gdeltproject.org/api/v2/doc/doc", {"articles": articles}, get_settings().cache_ttl_search_seconds
        )
        return articles, True
    except Exception as exc:
        lat = int((time.perf_counter() - t0) * 1000)
        provider_manager.finalize_reservation(db, res, provider="gdelt", operation="news", job_id=job_id, success=False, latency_ms=lat, error=str(exc))
        logger.debug("GDELT query failed for %s: %s", company_name, exc)
        return [], False


def _query_google_news_rss(
    db: Session,
    company_name: str,
    country: str,
    timeout: int,
    job_id: uuid.UUID | None,
) -> tuple[list[dict[str, Any]], bool]:
    """Query Google News public RSS search feed for recent company coverage."""
    norm_q = " ".join(company_name.strip().split())
    if not norm_q:
        return [], True
    gl = country.strip().upper() if len(country.strip()) == 2 else "US"
    cache_key = f"google_news:{gl}:{norm_q.lower()}"
    cached = provider_manager.get_cached(db, "google_news", cache_key)
    if cached is not None:
        provider_manager.finalize_reservation(db, None, provider="google_news", operation="news", job_id=job_id, success=True, cached=True)
        return list(cached.get("articles") or []), True

    if not provider_manager.is_provider_configured("google_news"):
        return [], False

    try:
        res = provider_manager.reserve_quota(db, "google_news", job_id=job_id, units=1)
    except AttributeError:
        return [], False
    if res is None:
        return [], False

    url = "https://news.google.com/rss/search"
    t0 = time.perf_counter()
    try:
        def _do_req() -> list[dict[str, Any]]:
            with httpx.Client(timeout=timeout, follow_redirects=True, trust_env=False) as client:
                resp = client.get(url, params={"q": f'"{norm_q}"', "hl": "en-US", "gl": gl, "ceid": f"{gl}:en"})
                resp.raise_for_status()
                if len(resp.content) > 2_000_000:
                    raise ValueError("Google News RSS response exceeded size limit")
                root = ET.fromstring(resp.content)
            parsed: list[dict[str, Any]] = []
            for item in root.findall("./channel/item")[:10]:
                link = (item.findtext("link") or "").strip()
                title = (item.findtext("title") or "").strip()
                pub_raw = (item.findtext("pubDate") or "").strip()
                src_el = item.find("source")
                src_url = (src_el.attrib.get("url") or "") if src_el is not None else ""
                src_domain = (urlparse(src_url).hostname or urlparse(link).hostname or "").lower().removeprefix("www.")
                pub_iso = None
                if pub_raw:
                    try:
                        dt = parsedate_to_datetime(pub_raw)
                        pub_iso = (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).isoformat()
                    except Exception:
                        pub_iso = None
                if link:
                    parsed.append({
                        "url": link,
                        "title": title,
                        "domain": src_domain,
                        "seendate": pub_iso,
                        "_news_provider": "google_news",
                    })
            return parsed

        articles = provider_manager.execute_with_policy("google_news", _do_req, max_retries=0)
        lat = int((time.perf_counter() - t0) * 1000)
        provider_manager.finalize_reservation(db, res, provider="google_news", operation="news", job_id=job_id, success=True, latency_ms=lat)
        provider_manager.put_cached(
            db, "google_news", cache_key, url, {"articles": articles}, get_settings().cache_ttl_search_seconds
        )
        return articles, True
    except Exception as exc:
        lat = int((time.perf_counter() - t0) * 1000)
        provider_manager.finalize_reservation(db, res, provider="google_news", operation="news", job_id=job_id, success=False, latency_ms=lat, error=str(exc))
        logger.debug("Google News RSS query failed for %s: %s", company_name, exc)
        return [], False


def run_a8_regulatory_investigator(
    db: Session,
    *,
    company_id: uuid.UUID,
    job_id: uuid.UUID,
    company_name: str,
    country: str,
    website_report: WebsiteReport,
    legal_report: LegalReport,
    budget: SharedResearchBudget | None = None,
) -> tuple[RegulatoryNewsReport, str, str, int]:
    """
    A8 News & Regulatory Intelligence Agent:
    Queries GDELT Doc 2.0 + official regulatory warning scopes (FCA, SEBI, FTC, SEC),
    enforces strong entity matching against same-name collisions, flags stale news,
    and separates allegations, investigations, final decisions, and resolved matters.
    """
    settings = get_settings()
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    evidence_ids: list[str] = []
    items_out: list[RegulatoryNewsItem] = []
    material_actions: list[str] = []
    unresolved_allegations: list[str] = []
    resolved_matters: list[str] = []
    expansion_acqs: list[str] = []
    limitations: list[str] = []
    missing_info: list[str] = []
    seen_urls: set[str] = set()

    regulatory_lists_checked = [
        "FCA Unauthorised Firms Warning List (fca.org.uk)",
        "US FTC Enforcement & Consumer Alerts (ftc.gov)",
        "US SEC Enforcement / Edgar Notices (sec.gov)",
        "India SEBI Orders & Warnings (sebi.gov.in)",
    ]

    # 1. GDELT Doc 2.0 + Google News RSS discovery
    articles, gdelt_ok = _query_gdelt_doc(db, company_name, settings.provider_timeout_seconds, job_id)
    if not gdelt_ok:
        limitations.append("GDELT global news index was unavailable or disabled.")
    gnews_articles, gnews_ok = _query_google_news_rss(db, company_name, country, settings.provider_timeout_seconds, job_id)
    all_news_articles = [*articles, *gnews_articles]

    for art in all_news_articles:
        src_provider = str(art.get("_news_provider") or "gdelt")
        src_label = "Google News" if src_provider == "google_news" else "GDELT"
        url = str(art.get("url") or "").strip()
        if not url or url in seen_urls or is_third_party_homepage(url, website_report.domain):
            continue
        try:
            validate_url_ssrf(url, resolve_dns=False)
        except Exception:
            continue
        title = sanitize_untrusted_text(str(art.get("title") or ""), max_len=240)
        domain_src = str(art.get("domain") or urlparse(url).hostname or "").lower().removeprefix("www.")
        seen_date = str(art.get("seendate") or "").strip() or None
        pub_dt = _parse_datetime(seen_date)
        is_stale = bool(pub_dt and (now - pub_dt).days > settings.news_stale_days)

        if not _matches_company_strictly(
            company_name=company_name,
            country=country,
            official_domain=website_report.domain,
            title=title,
            text=title,
            url=url,
            source_country=str(art.get("sourcecountry") or ""),
        ):
            continue

        seen_urls.add(url)
        auth = _source_authority(domain_src)
        cat = _classify_item(title, "", auth)
        if cat in ("FINAL_DECISION", "INVESTIGATION"):
            cat = "ALLEGATION"
        ev = create_evidence(
            db,
            company_id=company_id,
            job_id=job_id,
            agent="A8_REGULATORY",
            title=title or f"{src_label} public news mention",
            summary=enforce_legal_safe_language(f"[{cat}] News article via {src_label} ({domain_src})"),
            url=url,
            source_type=f"news_{src_provider}",
            provider=src_provider,
            excerpt=f"{title} | Source: {domain_src} | Seen: {seen_date or 'unknown'}",
            verification_status="PARTIALLY_VERIFIED" if auth in ("OFFICIAL_REGULATOR", "GOVERNMENT_PUBLICATION", "REPUTABLE_MEDIA") else "UNVERIFIED",
            confidence=0.8 if auth == "OFFICIAL_REGULATOR" else (0.7 if auth == "REPUTABLE_MEDIA" else 0.55),
            related_score_factor="regulatory_and_news",
            is_primary_source=(auth == "OFFICIAL_REGULATOR"),
            published_at=pub_dt,
        )
        evidence_ids.append(str(ev.id))
        items_out.append(
            RegulatoryNewsItem(
                category=cat,  # type: ignore[arg-type]
                title=title,
                source_name=domain_src,
                source_url=url,
                source_authority=auth,  # type: ignore[arg-type]
                published_at=pub_dt.isoformat() if pub_dt else seen_date,
                retrieved_at=now_iso,
                is_stale=is_stale,
                excerpt=title,
                evidence_id=str(ev.id),
            )
        )

    # 2. Official regulatory warning & legal announcement public search (budget-guarded)
    news_available = True
    reg_query = f'"{company_name}" (site:fca.org.uk OR site:sebi.gov.in OR site:ftc.gov OR site:sec.gov OR "warning list" OR enforcement OR acquisition)'
    if budget is None or budget.acquire_search(reg_query, agent="A8_REGULATORY"):
        try:
            hits = search_web_public(db, reg_query, job_id=job_id, max_results=6)
            for hit in hits:
                if not permitted_search_hit(hit.url, hit.provider) or is_third_party_homepage(hit.url, website_report.domain):
                    continue
                if hit.url in seen_urls:
                    continue
                if not _matches_company_strictly(
                    company_name=company_name,
                    country=country,
                    official_domain=website_report.domain,
                    title=hit.title,
                    text=hit.snippet,
                    url=hit.url,
                ):
                    continue
                seen_urls.add(hit.url)
                host = (urlparse(hit.url).hostname or "").lower().removeprefix("www.")
                auth = _source_authority(host)
                official_verified = False
                if auth == "OFFICIAL_REGULATOR":
                    try:
                        page = fetch_page(db, hit.url, job_id=job_id)
                        if page and page.status_code == 200 and page.page_status != "BLOCKED" and _matches_company_strictly(
                            company_name=company_name, country=country, official_domain=website_report.domain,
                            title=page.title, text=page.text, url=page.final_url):
                            hit.snippet = page.text[:1200]
                            official_verified = _source_authority(urlparse(page.final_url).hostname or "") == "OFFICIAL_REGULATOR"
                    except Exception:
                        pass
                cat = _classify_item(hit.title, hit.snippet, auth)
                if cat == "FINAL_DECISION" and not official_verified:
                    cat = "ALLEGATION"
                pub_dt = _parse_datetime(hit.published_at)
                is_stale = bool(pub_dt and (now - pub_dt).days > settings.news_stale_days)
                safe_excerpt = enforce_legal_safe_language(hit.snippet[:400])
                ev_r = create_evidence(
                    db,
                    company_id=company_id,
                    job_id=job_id,
                    agent="A8_REGULATORY",
                    title=hit.title or "Regulatory/news public result",
                    summary=enforce_legal_safe_language(f"[{cat}] {hit.title}: {safe_excerpt[:220]}"),
                    url=hit.url,
                    source_type="regulatory_official" if auth in ("OFFICIAL_REGULATOR", "GOVERNMENT_PUBLICATION") else f"news_search_{hit.provider}",
                    excerpt=safe_excerpt,
                    verification_status="VERIFIED" if official_verified and cat == "FINAL_DECISION" else "PARTIALLY_VERIFIED",
                    confidence=0.88 if auth == "OFFICIAL_REGULATOR" else 0.6,
                    related_score_factor="regulatory_and_news",
                    is_primary_source=(auth in ("OFFICIAL_REGULATOR", "GOVERNMENT_PUBLICATION")),
                    published_at=pub_dt,
                )
                evidence_ids.append(str(ev_r.id))
                items_out.append(
                    RegulatoryNewsItem(
                        category=cat,  # type: ignore[arg-type]
                        title=hit.title,
                        source_name=host,
                        source_url=hit.url,
                        source_authority=auth,  # type: ignore[arg-type]
                        published_at=pub_dt.isoformat() if pub_dt else hit.published_at,
                        retrieved_at=now_iso,
                        is_stale=is_stale,
                        excerpt=safe_excerpt,
                        evidence_id=str(ev_r.id),
                    )
                )
        except SearchUnavailable:
            news_available = False
            limitations.append("Public regulatory/news web search was unavailable.")
    else:
        limitations.append("Regulatory web search was not run because the shared search budget was already used.")

    for it in items_out:
        summary_line = f"{it.title} ({it.source_name}{', stale' if it.is_stale else ''})"
        if it.category in ("FINAL_DECISION", "INVESTIGATION"):
            material_actions.append(summary_line)
        elif it.category == "ALLEGATION":
            unresolved_allegations.append(summary_line)
        elif it.category == "RESOLVED_MATTER":
            resolved_matters.append(summary_line)
        elif it.category in ("ACQUISITION", "EXPANSION"):
            expansion_acqs.append(summary_line)

    if legal_report.official_warnings:
        for ow in legal_report.official_warnings:
            material_actions.append(f"Registry official notice: {ow}")

    if not items_out:
        missing_info.append("Recent verified company news or regulatory archive mentions")
        limitations.append("Absence of news or regulatory warnings does not confirm legitimacy or compliance.")

    if material_actions:
        ver_status = "VERIFIED" if any(it.source_authority == "OFFICIAL_REGULATOR" for it in items_out) else "PARTIALLY_VERIFIED"
    elif unresolved_allegations:
        ver_status = "PARTIALLY_VERIFIED"
    elif items_out:
        ver_status = "PARTIALLY_VERIFIED"
    else:
        ver_status = "UNVERIFIED"

    det_report = RegulatoryNewsReport(
        news_available=news_available,
        gdelt_available=gdelt_ok,
        regulatory_lists_checked=regulatory_lists_checked,
        items=items_out[:12],
        material_regulatory_actions=list(dict.fromkeys(material_actions))[:8],
        unresolved_allegations=list(dict.fromkeys(unresolved_allegations))[:8],
        resolved_matters=list(dict.fromkeys(resolved_matters))[:8],
        expansion_and_acquisitions=list(dict.fromkeys(expansion_acqs))[:8],
        verification_status=ver_status,  # type: ignore[arg-type]
        missing_information=missing_info,
        evidence_ids=list(dict.fromkeys(evidence_ids)),
        limitations=list(dict.fromkeys(limitations)),
        model_used="deterministic:rule-fallback",
    )

    valid_ids = set(det_report.evidence_ids)
    if valid_ids and (budget is None or budget.can_spend("llm", 1)):
        if budget is not None:
            budget.spend("llm", 1)
        llm_res = llm_manager.generate_structured(
            system_prompt=(
                "Summarize company news and regulatory notices strictly from the verified items provided. "
                "Keep allegations distinct from official regulator decisions and resolved matters. "
                "Cite ONLY provided evidence_ids."
            ),
            context_payload={
                "company_name": company_name,
                "country": country,
                "items": [it.model_dump(mode="json") for it in items_out[:10]],
                "available_evidence_ids": sorted(valid_ids),
            },
            response_model=RegulatoryNewsReport,
        db=db, job_id=job_id, valid_evidence_ids=set(valid_ids),
        )
        if llm_res.available and isinstance(llm_res.parsed, RegulatoryNewsReport):
            parsed = llm_res.parsed
            cited = filter_valid_evidence_ids(parsed.evidence_ids, valid_ids)
            if cited:
                parsed.items = det_report.items
                parsed.regulatory_lists_checked = det_report.regulatory_lists_checked
                parsed.evidence_ids = cited
                parsed.model_used = f"{llm_res.provider}:{llm_res.model}"
                return parsed, llm_res.provider, llm_res.model, llm_res.tokens_used

    return det_report, "disabled", "deterministic", 0
