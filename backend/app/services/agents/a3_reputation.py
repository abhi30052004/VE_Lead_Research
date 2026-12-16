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
from app.services.providers.crawl import fetch_page
from app.services.providers.manager import provider_manager
from app.services.providers.search import SearchBudgetExceeded, SearchHit, SearchUnavailable, search_web_public
from app.services.providers.source_roles import CANONICAL_SOCIAL_PLATFORMS, normalize_platform_url

_ADVERSE_KEYWORDS = re.compile(r"\b(?:lawsuits?|complaints?|warnings?|sanctions?|fines?|penalt(?:y|ies)|scams?|fraud|enforcement|order)\b", re.I)
_REGULATORY_HOSTS = (".gov", ".gov.uk", ".gov.au", ".gc.ca", ".gov.in", "sec.gov", "fca.org.uk", "ftc.gov", "accc.gov.au", "asic.gov.au")
_REVIEW_HOSTS = ("trustpilot.com", "g2.com", "capterra.com", "yelp.com", "glassdoor.com", "bbb.org", "clutch.co", "goodfirms.co")
_SOCIAL_AND_DIR_HOSTS = {"linkedin.com", "facebook.com", "twitter.com", "x.com", "github.com", "google.com", "instagram.com", "youtube.com", "wikipedia.org", *_REVIEW_HOSTS}
_DOMAIN_IN_TEXT_RE = re.compile(r"\b([a-z0-9][a-z0-9\-]{1,62}\.(?:com|io|co|net|org|ai|dev|co\.uk|com\.au|ca|in|example))\b", re.I)
_LOGIN_WALL_RE = re.compile(r"\b(?:sign\s+in|log\s+in|join\s+linkedin|create\s+an\s+account|authwall)\b", re.I)
_LOGIN_URL_RE = re.compile(r"/(?:login|signin|authwall|uas/login|accounts/login)(?:/|$|\?)", re.I)
_FOLLOWER_RE = re.compile(r"(\d[\d,.]*[KkMm]?\+?)\s+(?:followers?|subscribers?|members?)\b", re.I)
_EMPLOYEE_RE = re.compile(r"(\d[\d,]*\+?)\s+employees\b", re.I)


def _extract_profile_details(title: str, meta_desc: str, text: str, published_at: str | None) -> dict[str, str | None]:
    blob = f"{title} {meta_desc} {text[:3000]}"
    emp_m = _EMPLOYEE_RE.search(blob)
    fol_m = _FOLLOWER_RE.search(blob)
    about = (meta_desc or "").strip() or (text[:280].strip() if text else "")
    latest_post: str | None = None
    if published_at and text:
        snippet = " ".join(text[:220].split())
        latest_post = f"[{published_at[:10]}] {snippet}" if snippet else None
    return {
        "about_summary": about[:300] or None,
        "employee_signal": f"{emp_m.group(1)} employees" if emp_m else None,
        "follower_signal": f"{fol_m.group(1)} followers" if fol_m else None,
        "latest_post": latest_post,
    }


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


_PLATFORM_SITE_FILTERS: dict[str, str] = {
    "linkedin": "site:linkedin.com/company",
    "facebook": "site:facebook.com",
    "instagram": "site:instagram.com",
    "x": "site:x.com",
    "youtube": "site:youtube.com",
    "github": "site:github.com",
    "google_business": "site:google.com/maps",
}
_DISCOVERY_PLATFORMS: tuple[str, ...] = (*CANONICAL_SOCIAL_PLATFORMS, "google_business")


def _detect_platform(url: str) -> str:
    match = normalize_platform_url(url)
    if match and match.category == "social":
        return match.platform
    return "other"


def _extract_handle(url: str, platform: str) -> str | None:
    match = normalize_platform_url(url)
    if match and match.platform == platform and match.handle:
        return match.handle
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
    search_budget_exhausted = False
    completed_searches = 0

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

    # 1. Start with social links published directly by the official website + JSON-LD sameAs
    #    (outbound link from official site; profile page itself is not opened).
    official_social_urls: dict[str, str] = {}
    for _plat, url in (website_report.social_links or {}).items():
        if is_third_party_homepage(url, domain):
            continue
        match = normalize_platform_url(url)
        if match and match.category == "social":
            official_social_urls.setdefault(match.platform, match.canonical_url)
    for sa in (website_report.json_ld_org or {}).get("sameAs") or []:
        if is_third_party_homepage(sa, domain):
            continue
        match = normalize_platform_url(sa)
        if match and match.category == "social" and match.platform not in official_social_urls:
            official_social_urls[match.platform] = match.canonical_url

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
            verification_status="PARTIALLY_VERIFIED",
            confidence=0.75,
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
                links_to_official_domain=False,
                verified=False,
                evidence_id=ev.id,
            )
        )
        profiles_out.append(
            SocialProfileOut(
                platform=platform,
                url=url,
                handle=handle,
                links_to_official_domain=False,
                verified=False,
                ownership_status="UNVERIFIED",
                outbound_from_official_site=True,
                evidence_id=str(ev.id),
            )
        )

    # 2. Public search for missing enabled platforms (public snippets only, no login)
    country_hint = "" if country.strip().upper() in ("WORLDWIDE", "GLOBAL", "") else f" {country.strip()}"
    social_hits: list[SearchHit] = []
    found_platforms = {p.platform for p in profiles_out}
    missing_platforms = [p for p in _DISCOVERY_PLATFORMS if p not in found_platforms and p in _PLATFORM_SITE_FILTERS]
    for i in range(0, len(missing_platforms), 4):
        chunk = missing_platforms[i : i + 4]
        site_clause = " OR ".join(_PLATFORM_SITE_FILTERS[p] for p in chunk)
        social_query = f'"{company_name}"{country_hint} ({site_clause})'
        if budget is not None and not budget.acquire_search(social_query, agent="A3_REPUTATION"):
            search_budget_exhausted = True
            continue
        try:
            batch_hits = search_web_public(
                db,
                social_query,
                job_id=job_id,
                max_results=5,
            )
            completed_searches += 1
            social_hits.extend(batch_hits)
        except SearchBudgetExceeded:
            search_budget_exhausted = True
        except SearchUnavailable:
            search_available = False

    social_hits = [hit for hit in social_hits if not is_third_party_homepage(hit.url, domain)]
    for hit in social_hits:
        match = normalize_platform_url(hit.url)
        if not match or match.category != "social":
            continue
        canonical_url = match.canonical_url
        if canonical_url in seen_urls or canonical_url in reused_urls or hit.url in seen_urls or hit.url in reused_urls:
            continue
        platform = match.platform

        conflict_dom = _detect_conflicting_domain(hit, domain)
        norm_name = normalize_company_name(company_name)
        name_in_blob = bool(norm_name and re.search(rf"(?<![\w]){re.escape(norm_name)}(?![\w])", f"{hit.title} {hit.snippet}".lower()))
        if conflict_dom and name_in_blob:
            seen_urls.add(canonical_url)
            inconsistent_profiles.append(f"{platform}: {canonical_url} (references different domain '{conflict_dom}')")
            ev_inc = create_evidence(
                db,
                company_id=company_id,
                job_id=job_id,
                agent="A3_REPUTATION",
                title=f"Potentially misleading or unlinked {platform} profile",
                summary=f"Social search result references '{conflict_dom}', conflicting with official domain '{domain}'.",
                url=canonical_url,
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
                    url=canonical_url,
                    handle=_extract_handle(canonical_url, platform),
                    links_to_official_domain=False,
                    verified=False,
                    ownership_status="INCONSISTENT",
                    evidence_id=str(ev_inc.id),
                )
            )
            continue

        if not _matches_target_entity(hit, company_name, domain):
            continue

        seen_urls.add(canonical_url)
        mentions_domain = bool(domain and re.search(rf"(?<![\w.-]){re.escape(domain.lower())}(?![\w.-])", f"{hit.title} {hit.snippet}".lower()))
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
            url=canonical_url,
            source_type=f"social_search_{hit.provider}",
            excerpt=hit.snippet,
            verification_status="PARTIALLY_VERIFIED",
            confidence=0.68 if mentions_domain else 0.5,
            related_score_factor="social_presence",
            is_primary_source=False,
            published_at=_parse_iso_dt(hit.published_at),
        )
        evidence_ids.append(str(ev.id))
        handle = _extract_handle(canonical_url, platform)
        db.add(
            SocialProfile(
                company_id=company_id,
                job_id=job_id,
                platform=platform,
                url=canonical_url,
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
                url=canonical_url,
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
    if budget is not None and not budget.acquire_search(rep_query, agent="A3_REPUTATION"):
        search_budget_exhausted = True
    else:
        try:
            rep_hits = search_web_public(db, rep_query, job_id=job_id, max_results=5)
            completed_searches += 1
        except SearchBudgetExceeded:
            search_budget_exhausted = True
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

    # 4. When Playwright is enabled, inspect up to 6 discovered public profile pages
    #    (strictly obeying robots.txt, SSRF, and stopping immediately on 401/403/429/login walls).
    profile_fetch_blocked = False
    restricted_platforms: list[str] = []
    if provider_manager.is_provider_configured("playwright") and profiles_out:
        inspected = 0
        for prof in profiles_out:
            if inspected >= 6 or prof.ownership_status == "INCONSISTENT":
                continue
            inspected += 1
            try:
                page = fetch_page(db, prof.url, job_id=job_id)
            except Exception as exc:
                profile_fetch_blocked = True
                prof.fetch_status = "RESTRICTED"
                restricted_platforms.append(prof.platform)
                provider_manager.finalize_reservation(
                    db, None, provider=prof.platform, operation="social_profile", job_id=job_id,
                    success=False, error=str(exc), affect_health=False,
                )
                continue
            if page is None:
                continue
            final_url = page.final_url or page.url
            text_blob = f"{page.title} {page.meta_description} {page.text[:2000]}"
            is_login_wall = bool(_LOGIN_URL_RE.search(urlparse(final_url).path) or (len(page.text.strip()) < 400 and _LOGIN_WALL_RE.search(text_blob)))
            if (
                page.page_status in ("BLOCKED", "ROBOTS_DISALLOWED", "NOT_FOUND", "INACCESSIBLE")
                or page.status_code in (401, 403, 404, 410, 429)
                or not (200 <= page.status_code < 300)
                or is_login_wall
                or len(page.text.strip()) < 80
            ):
                profile_fetch_blocked = True
                prof.fetch_status = "LOGIN_WALL" if is_login_wall else "RESTRICTED"
                restricted_platforms.append(prof.platform)
                err_msg = "403 blocked by login wall" if is_login_wall else (page.error_detail or f"HTTP {page.status_code} ({page.page_status})")
                provider_manager.finalize_reservation(
                    db, None, provider=prof.platform, operation="social_profile", job_id=job_id,
                    success=False, error=err_msg, affect_health=False,
                )
                continue

            prof.fetch_status = "EXTRACTED"
            provider_manager.finalize_reservation(
                db, None, provider=prof.platform, operation="social_profile", job_id=job_id,
                success=True, affect_health=False,
            )
            details = _extract_profile_details(page.title, page.meta_description, page.text, page.published_at)
            prof.about_summary = details["about_summary"]
            prof.follower_signal = details["follower_signal"]
            if details["employee_signal"] and not prof.employee_signal:
                prof.employee_signal = details["employee_signal"]
                employee_signals.append(f"{details['employee_signal']} ({prof.platform})")
            prof.latest_post = details["latest_post"]

            clean_dom = (domain or "").lower().removeprefix("www.")
            has_backlink = bool(clean_dom and re.search(rf"(?<![\w.-]){re.escape(clean_dom)}(?![\w.-])", text_blob.lower()))
            excerpt_parts = [p for p in (prof.about_summary, prof.follower_signal, prof.employee_signal, prof.latest_post) if p]
            ev_prof = create_evidence(
                db,
                company_id=company_id,
                job_id=job_id,
                agent="A3_REPUTATION",
                title=page.title or f"{prof.platform.title()} public profile",
                summary=(
                    f"Public {prof.platform} profile rendered via {page.provider}; backlink to {clean_dom} {'confirmed' if has_backlink else 'not observed'}."
                ),
                url=prof.url,
                source_type=f"social_profile_{prof.platform}",
                excerpt=" | ".join(excerpt_parts)[:600] or page.text[:500],
                verification_status="VERIFIED" if has_backlink else "PARTIALLY_VERIFIED",
                confidence=0.88 if has_backlink else 0.65,
                related_score_factor="social_presence",
                is_primary_source=True,
                provider=page.provider,
            )
            evidence_ids.append(str(ev_prof.id))
            if has_backlink:
                prof.links_to_official_domain = True
                prof.verified = True
                prof.ownership_status = "VERIFIED_OWNERSHIP"
                prof.outbound_from_official_site = False
            prof.evidence_id = str(ev_prof.id)

    # 5. For login-walled/restricted profiles that had no search snippet yet, try 1 public search snippet query
    #    to capture indexed About / follower / post excerpts without bypassing login walls.
    if restricted_platforms:
        clauses = [_PLATFORM_SITE_FILTERS[p] for p in dict.fromkeys(restricted_platforms) if p in _PLATFORM_SITE_FILTERS]
        if clauses:
            enrich_q = f'"{company_name}"{country_hint} ({" OR ".join(clauses[:4])})'
            if budget is None or budget.acquire_search(enrich_q, agent="A3_REPUTATION"):
                try:
                    enrich_hits = search_web_public(db, enrich_q, job_id=job_id, max_results=5)
                    for hit in enrich_hits:
                        if not _matches_target_entity(hit, company_name, domain):
                            continue
                        m = normalize_platform_url(hit.url)
                        if not m:
                            continue
                        for prof in profiles_out:
                            if prof.platform == m.platform and not prof.about_summary and hit.snippet:
                                prof.about_summary = hit.snippet[:300]
                                d = _extract_profile_details(hit.title, "", hit.snippet, hit.published_at)
                                prof.follower_signal = prof.follower_signal or d["follower_signal"]
                                prof.employee_signal = prof.employee_signal or d["employee_signal"]
                                prof.latest_post = prof.latest_post or d["latest_post"]
                except SearchUnavailable:
                    pass

    db.flush()

    missing_info: list[str] = []
    if not any(p.links_to_official_domain for p in profiles_out):
        missing_info.append("Official website-verified social profile backlink")
    if not mentions_out:
        missing_info.append("Independent public customer reviews or press coverage")

    if inconsistent_profiles:
        rep_ver_status = "CONFLICTING"
    elif any(p.links_to_official_domain for p in profiles_out):
        rep_ver_status = "VERIFIED"
    elif profiles_out or mentions_out:
        rep_ver_status = "PARTIALLY_VERIFIED"
    else:
        rep_ver_status = "UNVERIFIED"

    search_outcome = (
        "UNAVAILABLE" if not search_available
        else "BUDGET_SKIPPED" if search_budget_exhausted and completed_searches == 0
        else "COMPLETED"
    )
    reviews_summary = (
        f"Discovered {len(profiles_out)} social profile(s) and {len(mentions_out)} classified public mention(s); "
        "missing profiles or negative customer feedback alone do not establish fraud."
        if (profiles_out or mentions_out)
        else "Limited public social or review footprint discovered; absence of profiles or reviews does not imply fraud."
    )
    limitations = [
        "Restricted or login-walled social platform pages were not bypassed and no login credentials were used.",
        "Customer reviews, unverified complaints/allegations, and confirmed regulatory findings are kept distinct; negative opinions alone do not establish misconduct.",
    ]
    if profile_fetch_blocked:
        limitations.append("One or more social profile pages were login-walled, disallowed by robots.txt, or restricted; kept as link-only.")
    if not search_available:
        limitations.append("One or more public searches were unavailable. Coverage and absence of results could not be established.")
        if not profiles_out and not mentions_out:
            reviews_summary = "Public social or review searches could not be completed."
    elif search_budget_exhausted:
        limitations.append("One or more public searches were skipped because the per-job search budget was reached.")
        if not profiles_out and not mentions_out and completed_searches == 0:
            reviews_summary = "Public social or review searches were skipped due to job search budget limits."

    return (
        ReputationReport(
            profiles=profiles_out,
            mentions=mentions_out,
            public_reviews_summary=reviews_summary,
            search_available=search_available,
            search_outcome=search_outcome,  # type: ignore[arg-type]
            search_budget_exhausted=search_budget_exhausted,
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
