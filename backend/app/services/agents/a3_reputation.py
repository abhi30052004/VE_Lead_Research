from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import enforce_legal_safe_language
from app.db.models import Evidence, SocialProfile
from app.schemas.research import ReputationMention, ReputationReport, SocialProfileOut, WebsiteReport
from app.services.agents.base import create_evidence
from app.services.orchestrator.budget_manager import SharedResearchBudget
from app.services.pipeline.curator import is_third_party_homepage
from app.services.pipeline.normalization import normalize_company_name
from app.services.providers.search import SearchHit, SearchUnavailable, search_web_public

_ADVERSE_KEYWORDS = re.compile(r"\b(?:lawsuits?|complaints?|warnings?|sanctions?|fines?|penalt(?:y|ies)|scams?|fraud|enforcement|order)\b", re.I)
_REGULATORY_HOSTS = (".gov", ".gov.uk", ".gov.au", ".gc.ca", ".gov.in", "sec.gov", "fca.org.uk", "ftc.gov", "accc.gov.au", "asic.gov.au")
_REVIEW_HOSTS = ("trustpilot.com", "g2.com", "capterra.com", "yelp.com", "glassdoor.com", "bbb.org", "clutch.co", "goodfirms.co")
_SOCIAL_AND_DIR_HOSTS = {"linkedin.com", "facebook.com", "twitter.com", "x.com", "github.com", "google.com", "instagram.com", "youtube.com", "wikipedia.org", *_REVIEW_HOSTS}
_DOMAIN_IN_TEXT_RE = re.compile(r"\b([a-z0-9][a-z0-9\-]{1,62}\.(?:com|io|co|net|org|ai|dev|co\.uk|com\.au|ca|in|example))\b", re.I)


def _parse_iso_dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _matches_target_entity(hit: SearchHit, company_name: str, domain: str | None) -> bool:
    """Verify strict entity identity before associating a profile or mention with the target company."""
    blob = f"{hit.title} {hit.snippet} {hit.url}".lower()
    if domain:
        clean_dom = domain.lower().removeprefix("www.")
        if re.search(rf"(?<![\w.-]){re.escape(clean_dom)}(?![\w.-])", blob):
            return True
        mentioned_domains = {d.lower().removeprefix("www.") for d in _DOMAIN_IN_TEXT_RE.findall(f"{hit.title} {hit.snippet}")}
        third_party = mentioned_domains - {clean_dom, *_SOCIAL_AND_DIR_HOSTS}
        if third_party:
            return False

    norm_name = normalize_company_name(company_name)
    if norm_name and re.search(rf"(?<![\w]){re.escape(norm_name)}(?![\w])", blob):
        return True
    return False


def _detect_conflicting_domain(hit: SearchHit, official_domain: str | None) -> str | None:
    """Detect if a social profile snippet links to or promotes a different domain than the official website."""
    if not official_domain:
        return None
    clean_dom = official_domain.lower().removeprefix("www.")
    mentioned = {d.lower().removeprefix("www.") for d in _DOMAIN_IN_TEXT_RE.findall(f"{hit.title} {hit.snippet}")}
    ignore = {clean_dom, *_SOCIAL_AND_DIR_HOSTS}
    conflicts = sorted(d for d in mentioned if d not in ignore)
    return conflicts[0] if conflicts else None


def _detect_platform(url: str) -> str:
    host = (urlparse(url).hostname or "").lower().removeprefix("www.")
    if host == "linkedin.com" or host.endswith(".linkedin.com"):
        return "linkedin"
    if host == "facebook.com" or host.endswith(".facebook.com"):
        return "facebook"
    if host in {"twitter.com", "x.com"} or host.endswith(".twitter.com"):
        return "x"
    if host == "github.com" or host.endswith(".github.com"):
        return "github"
    if host in {"google.com", "maps.google.com", "business.google.com"} and ("maps" in url or "business" in url):
        return "google_business"
    return "other"


def _extract_handle(url: str, platform: str) -> str | None:
    path = urlparse(url).path.strip("/")
    if not path:
        return None
    parts = [p for p in path.split("/") if p]
    if platform == "linkedin" and len(parts) >= 2 and parts[0] in ("company", "in"):
        return parts[1][:80]
    return parts[-1][:80] if parts else None


def _classify_mention(hit: SearchHit) -> str:
    host = (urlparse(hit.url).hostname or "").lower().removeprefix("www.")
    blob = f"{hit.title} {hit.snippet}".lower()
    if any(host.endswith(rh) or host == rh.lstrip(".") for rh in _REGULATORY_HOSTS) and _ADVERSE_KEYWORDS.search(blob):
        return "CONFIRMED_REGULATORY_FINDING"
    if any(host == rh or host.endswith(f".{rh}") for rh in _REVIEW_HOSTS) or ("review" in blob or "rating" in blob or "stars" in blob):
        return "CUSTOMER_OPINION"
    if _ADVERSE_KEYWORDS.search(blob):
        return "UNVERIFIED_ALLEGATION"
    return "NEWS_MENTION"


def run_a3_reputation_investigator(
    db: Session,
    *,
    company_id: uuid.UUID,
    job_id: uuid.UUID,
    company_name: str,
    country: str,
    website_report: WebsiteReport,
    budget: SharedResearchBudget | None = None,
    evidence_since: datetime | None = None,
) -> tuple[ReputationReport, list[SearchHit]]:
    """
    A3 Reputation & Online Presence Investigator:
    Reuses existing official links & already-collected evidence first, uses public search snippets only
    (never logs in or scrapes restricted social sites), verifies ownership, and classifies mentions.
    """
    domain = website_report.domain
    evidence_ids: list[str] = []
    profiles_out: list[SocialProfileOut] = []
    mentions_out: list[ReputationMention] = []
    employee_signals: list[str] = []
    complaints_or_news: list[str] = []
    inconsistent_profiles: list[str] = []
    seen_urls: set[str] = set()
    search_available = True

    # 0. Reuse existing collected job evidence first to avoid duplicate work
    existing_evs: list[Evidence] = []
    try:
        stmt = select(Evidence).where(Evidence.job_id == job_id)
        if evidence_since is not None:
            # Earlier runs' evidence is not in this run's report, so its URLs must not be skipped.
            stmt = stmt.where(Evidence.retrieved_at >= evidence_since)
        rows = db.scalars(stmt)
        existing_evs = list(rows.all()) if rows is not None else []
    except Exception:
        existing_evs = []
    reused_urls = {ev.url for ev in existing_evs if getattr(ev, "url", None)}

    # 1. Start with social links published directly by the official website + JSON-LD sameAs (verified ownership!)
    official_social_urls: dict[str, str] = {
        platform: url for platform, url in (website_report.social_links or {}).items() if not is_third_party_homepage(url, domain)
    }
    for sa in (website_report.json_ld_org or {}).get("sameAs") or []:
        plat = _detect_platform(sa)
        if plat != "other" and plat not in official_social_urls and not is_third_party_homepage(sa, domain):
            official_social_urls[plat] = sa

    for platform, url in official_social_urls.items():
        if url in seen_urls:
            continue
        seen_urls.add(url)
        ev = create_evidence(
            db,
            company_id=company_id,
            job_id=job_id,
            agent="A3_REPUTATION",
            title=f"{platform.title()} link published by the company website",
            summary=f"Official website links to {url} (profile page not accessed).",
            url=url,
            source_type="official_social_link",
            excerpt=f"Platform: {platform}; Official website outbound social link: {url}",
            verification_status="VERIFIED",
            confidence=0.9,
            related_score_factor="social_presence",
            is_primary_source=True,
        )
        evidence_ids.append(str(ev.id))
        handle = _extract_handle(url, platform)
        db.add(
            SocialProfile(
                company_id=company_id,
                job_id=job_id,
                platform=platform,
                url=url,
                handle=handle,
                links_to_official_domain=True,
                verified=True,
                evidence_id=ev.id,
            )
        )
        profiles_out.append(
            SocialProfileOut(
                platform=platform,
                url=url,
                handle=handle,
                links_to_official_domain=True,
                verified=True,
                ownership_status="VERIFIED_OWNERSHIP",
                evidence_id=str(ev.id),
            )
        )

    # 2. Public search for LinkedIn / Facebook / X / Google Business / GitHub (public snippets only, no login)
    country_hint = "" if country.strip().upper() in ("WORLDWIDE", "GLOBAL", "") else f" {country.strip()}"
    social_hits: list[SearchHit] = []
    social_query = f'"{company_name}"{country_hint} (site:linkedin.com/company OR site:facebook.com OR site:x.com OR site:google.com/maps)'
    if len(profiles_out) < 4 and (budget is None or budget.acquire_search(social_query, agent="A3_REPUTATION")):
        try:
            social_hits = search_web_public(
                db,
                social_query,
                job_id=job_id,
                max_results=5,
            )
        except SearchUnavailable:
            search_available = False
            social_hits = []

    social_hits = [hit for hit in social_hits if not is_third_party_homepage(hit.url, domain)]
    for hit in social_hits:
        if hit.url in seen_urls or hit.url in reused_urls:
            continue
        platform = _detect_platform(hit.url)
        if platform == "other":
            continue

        conflict_dom = _detect_conflicting_domain(hit, domain)
        norm_name = normalize_company_name(company_name)
        name_in_blob = bool(norm_name and re.search(rf"(?<![\w]){re.escape(norm_name)}(?![\w])", f"{hit.title} {hit.snippet}".lower()))
        if conflict_dom and name_in_blob:
            seen_urls.add(hit.url)
            inconsistent_profiles.append(f"{platform}: {hit.url} (references different domain '{conflict_dom}')")
            ev_inc = create_evidence(
                db,
                company_id=company_id,
                job_id=job_id,
                agent="A3_REPUTATION",
                title=f"Potentially misleading or unlinked {platform} profile",
                summary=f"Social search result references '{conflict_dom}', conflicting with official domain '{domain}'.",
                url=hit.url,
                source_type=f"social_search_{hit.provider}",
                excerpt=hit.snippet,
                verification_status="CONFLICTING",
                confidence=0.65,
                related_score_factor="social_presence",
                is_primary_source=False,
                published_at=_parse_iso_dt(hit.published_at),
            )
            evidence_ids.append(str(ev_inc.id))
            profiles_out.append(
                SocialProfileOut(
                    platform=platform,
                    url=hit.url,
                    handle=_extract_handle(hit.url, platform),
                    links_to_official_domain=False,
                    verified=False,
                    ownership_status="INCONSISTENT",
                    evidence_id=str(ev_inc.id),
                )
            )
            continue

        if not _matches_target_entity(hit, company_name, domain):
            continue

        seen_urls.add(hit.url)
        mentions_domain = bool(domain and re.search(rf"(?<![\w.-]){re.escape(domain.lower())}(?![\w.-])", (hit.snippet or "").lower()))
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
            confidence=0.68 if mentions_domain else 0.5,
            related_score_factor="social_presence",
            is_primary_source=False,
            published_at=_parse_iso_dt(hit.published_at),
        )
        evidence_ids.append(str(ev.id))
        handle = _extract_handle(hit.url, platform)
        db.add(
            SocialProfile(
                company_id=company_id,
                job_id=job_id,
                platform=platform,
                url=hit.url,
                handle=handle,
                links_to_official_domain=mentions_domain,
                verified=False,
                employee_signal=emp_signal,
                evidence_id=ev.id,
            )
        )
        profiles_out.append(
            SocialProfileOut(
                platform=platform,
                url=hit.url,
                handle=handle,
                links_to_official_domain=mentions_domain,
                verified=False,
                ownership_status="IDENTITY_MATCHED" if mentions_domain else "UNVERIFIED",
                employee_signal=emp_signal,
                evidence_id=str(ev.id),
            )
        )

    # 3. Public reviews, complaints, news & regulatory warning search
    rep_hits: list[SearchHit] = []
    rep_query = f'"{company_name}"{country_hint} (reviews OR complaints OR news OR "regulatory warning")'
    if budget is None or budget.acquire_search(rep_query, agent="A3_REPUTATION"):
        try:
            rep_hits = search_web_public(db, rep_query, job_id=job_id, max_results=5)
        except SearchUnavailable:
            search_available = False

    rep_hits = [hit for hit in rep_hits if not is_third_party_homepage(hit.url, domain)]
    for hit in rep_hits:
        if hit.url in seen_urls or hit.url in reused_urls:
            continue
        if not _matches_target_entity(hit, company_name, domain):
            continue
        seen_urls.add(hit.url)
        cls = _classify_mention(hit)
        ver_status = "PARTIALLY_VERIFIED" if cls in ("CONFIRMED_REGULATORY_FINDING", "CUSTOMER_OPINION", "NEWS_MENTION") else "UNVERIFIED"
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
            verification_status=ver_status,
            confidence=0.75 if cls == "CONFIRMED_REGULATORY_FINDING" else 0.58,
            related_score_factor="public_reputation",
            is_primary_source=False,
            published_at=_parse_iso_dt(hit.published_at),
        )
        evidence_ids.append(str(ev.id))
        source_host = (urlparse(hit.url).hostname or "").lower().removeprefix("www.")
        mentions_out.append(
            ReputationMention(
                classification=cls,  # type: ignore[arg-type]
                title=hit.title or "Public mention",
                source_url=hit.url,
                source_name=source_host,
                published_at=hit.published_at,
                excerpt=enforce_legal_safe_language(hit.snippet[:400]),
                evidence_id=str(ev.id),
            )
        )
        if cls in ("UNVERIFIED_ALLEGATION", "CONFIRMED_REGULATORY_FINDING"):
            complaints_or_news.append(enforce_legal_safe_language(f"[{cls}] {hit.title}: {hit.snippet[:200]}"))

    db.flush()

    missing_info: list[str] = []
    if not any(p.verified for p in profiles_out):
        missing_info.append("Official website-verified social profile backlink")
    if not mentions_out:
        missing_info.append("Independent public customer reviews or press coverage")

    if inconsistent_profiles:
        rep_ver_status = "CONFLICTING"
    elif any(p.verified for p in profiles_out):
        rep_ver_status = "VERIFIED"
    elif profiles_out or mentions_out:
        rep_ver_status = "PARTIALLY_VERIFIED"
    else:
        rep_ver_status = "UNVERIFIED"

    reviews_summary = (
        f"Discovered {len(profiles_out)} social profile(s) and {len(mentions_out)} classified public mention(s); "
        "missing profiles or negative customer feedback alone do not establish fraud."
        if (profiles_out or mentions_out)
        else "Limited public social or review footprint discovered; absence of profiles or reviews does not imply fraud."
    )
    limitations = [
        "Restricted social platform pages were not scraped and no login credentials were used; findings rely on official website links and public search excerpts.",
        "Customer reviews, unverified complaints/allegations, and confirmed regulatory findings are kept distinct; negative opinions alone do not establish misconduct.",
    ]
    if not search_available:
        limitations.append("One or more public searches were unavailable. Coverage and absence of results could not be established.")
        if not profiles_out and not mentions_out:
            reviews_summary = "Public social or review searches could not be completed."

    return (
        ReputationReport(
            profiles=profiles_out,
            mentions=mentions_out,
            public_reviews_summary=reviews_summary,
            search_available=search_available,
            complaints_or_news=complaints_or_news[:8],
            employee_presence_signals=employee_signals,
            inconsistent_profiles=inconsistent_profiles,
            verification_status=rep_ver_status,  # type: ignore[arg-type]
            missing_information=missing_info,
            evidence_ids=evidence_ids,
            limitations=limitations,
        ),
        social_hits + rep_hits,
    )
