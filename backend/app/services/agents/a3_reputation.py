from __future__ import annotations

import re
import uuid
from urllib.parse import urlparse

from sqlalchemy.orm import Session

from app.core.security import enforce_legal_safe_language
from app.db.models import SocialProfile
from app.schemas.research import ReputationReport, SocialProfileOut, WebsiteReport
from app.services.agents.base import create_evidence
from app.services.providers.search import SearchHit, SearchUnavailable, search_web_public

_ADVERSE_KEYWORDS = re.compile(r"\b(?:lawsuits?|complaints?|warnings?|sanctions?|fines?|penalt(?:y|ies)|scams?|fraud)\b", re.I)


def _detect_platform(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    if host == "linkedin.com" or host.endswith(".linkedin.com"):
        return "linkedin"
    if host == "facebook.com" or host.endswith(".facebook.com"):
        return "facebook"
    if host in {"twitter.com", "x.com", "www.twitter.com", "www.x.com"}:
        return "x"
    if host in {"google.com", "www.google.com", "maps.google.com", "business.google.com"} and ("maps" in url or "business" in url):
        return "google_business"
    return "other"


def run_a3_reputation_investigator(
    db: Session,
    *,
    company_id: uuid.UUID,
    job_id: uuid.UUID,
    company_name: str,
    country: str,
    website_report: WebsiteReport,
) -> tuple[ReputationReport, list[SearchHit]]:
    """
    A3 Reputation & Online Presence Investigator:
    Uses only public search snippets & official website social links. Never logs in or bypasses auth walls.
    """
    domain = website_report.domain
    evidence_ids: list[str] = []
    profiles_out: list[SocialProfileOut] = []
    employee_signals: list[str] = []
    complaints_or_news: list[str] = []
    seen_urls: set[str] = set()
    search_available = True

    # 1. Start with social links found directly on the official website (verified backlink!)
    for platform, url in (website_report.social_links or {}).items():
        if url in seen_urls:
            continue
        seen_urls.add(url)
        ev = create_evidence(
            db,
            company_id=company_id,
            job_id=job_id,
            agent="A3_REPUTATION",
            title=f"{platform.title()} link published by the company website",
            summary=f"Company website links to {url}. The profile itself was not accessed.",
            url=url,
            source_type="official_social_link",
            excerpt=f"Platform: {platform}; URL: {url}",
            verification_status="VERIFIED",
            confidence=0.9,
            related_score_factor="social_presence",
            is_primary_source=True,
        )
        evidence_ids.append(str(ev.id))
        db.add(
            SocialProfile(
                company_id=company_id,
                job_id=job_id,
                platform=platform,
                url=url,
                links_to_official_domain=True,
                verified=True,
                evidence_id=ev.id,
            )
        )
        profiles_out.append(
            SocialProfileOut(
                platform=platform,
                url=url,
                links_to_official_domain=True,
                verified=True,
                evidence_id=str(ev.id),
            )
        )

    # 2. Public search for LinkedIn / Facebook / X / Google Business (public snippets only)
    try:
        social_hits = search_web_public(
            db,
            f'"{company_name}" {country} (site:linkedin.com/company OR site:facebook.com OR site:x.com OR site:google.com/maps)',
            job_id=job_id,
            max_results=5,
        )
    except SearchUnavailable:
        search_available = False
        social_hits = []
    for hit in social_hits:
        if hit.url in seen_urls:
            continue
        platform = _detect_platform(hit.url)
        if platform == "other":
            continue
        seen_urls.add(hit.url)
        mentions_domain = bool(domain and re.search(rf"(?<![\w.-]){re.escape(domain)}(?![\w.-])", hit.snippet or "", re.I))
        emp_match = re.search(r"(\d[\d,]*\+?)\s+employees", hit.snippet or "", re.I) if mentions_domain else None
        emp_signal = f"{emp_match.group(1)} employees (public snippet)" if emp_match else None
        if emp_signal:
            employee_signals.append(emp_signal)

        ev = create_evidence(
            db,
            company_id=company_id,
            job_id=job_id,
            agent="A3_REPUTATION",
            title=hit.title or f"Public {platform} result",
            summary=f"Public search snippet for {platform} profile.",
            url=hit.url,
            source_type=f"social_search_{hit.provider}",
            excerpt=hit.snippet,
            verification_status="PARTIALLY_VERIFIED",
            confidence=0.65 if mentions_domain else 0.5,
            related_score_factor="social_presence",
            is_primary_source=False,
        )
        evidence_ids.append(str(ev.id))
        db.add(
            SocialProfile(
                company_id=company_id,
                job_id=job_id,
                platform=platform,
                url=hit.url,
                links_to_official_domain=False,
                verified=False,
                employee_signal=emp_signal,
                evidence_id=ev.id,
            )
        )
        profiles_out.append(
            SocialProfileOut(
                platform=platform,
                url=hit.url,
                links_to_official_domain=False,
                verified=False,
                employee_signal=emp_signal,
                evidence_id=str(ev.id),
            )
        )

    # 3. Public reviews, complaints & news search
    try:
        rep_hits = search_web_public(
            db,
            f'"{company_name}" {country} (reviews OR complaints OR news OR "regulatory warning")',
            job_id=job_id,
            max_results=5,
        )
    except SearchUnavailable:
        search_available = False
        rep_hits = []
    for hit in rep_hits:
        if hit.url in seen_urls:
            continue
        seen_urls.add(hit.url)
        lower = f"{hit.title} {hit.snippet}".lower()
        ev = create_evidence(
            db,
            company_id=company_id,
            job_id=job_id,
            agent="A3_REPUTATION",
            title=hit.title or "Public reputation mention",
            summary=enforce_legal_safe_language(hit.snippet[:350] or "Public web mention"),
            url=hit.url,
            source_type=f"reputation_{hit.provider}",
            excerpt=hit.snippet,
            verification_status="PARTIALLY_VERIFIED",
            confidence=0.6,
            related_score_factor="public_reputation",
            is_primary_source=False,
        )
        evidence_ids.append(str(ev.id))
        if _ADVERSE_KEYWORDS.search(lower):
            complaints_or_news.append(enforce_legal_safe_language(f"{hit.title}: {hit.snippet[:200]}"))

    db.flush()
    reviews_summary = (
        f"Discovered {len(profiles_out)} public social profile(s) and {len(rep_hits)} reputation/news result(s)."
        if (profiles_out or rep_hits)
        else "Limited public social or review footprint discovered."
    )
    limitations = [
        "Profile pages were not accessed. Findings use links published by the website and public search excerpts."
    ]
    if not search_available:
        limitations.append("One or more public searches were unavailable. Coverage and absence of results could not be established.")
        if not profiles_out and not rep_hits:
            reviews_summary = "Public social or review searches could not be completed."
    return (
        ReputationReport(
            profiles=profiles_out,
            public_reviews_summary=reviews_summary,
            search_available=search_available,
            complaints_or_news=complaints_or_news[:5],
            employee_presence_signals=employee_signals,
            evidence_ids=evidence_ids,
            limitations=limitations,
        ),
        social_hits + rep_hits,
    )
