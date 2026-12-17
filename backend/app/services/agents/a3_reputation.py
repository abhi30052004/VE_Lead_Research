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
_DOMAIN_IN_TEXT_RE = re.compile(r"\b([a-z0-9][a-z0-9\-]{1,62}\.(?:co\.uk|com\.au|com|io|co|net|org|ai|dev|ca|in|example))(?![\w.-])", re.I)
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
    if domain:
        stem = domain.lower().removeprefix("www.").split(".", 1)[0]
        if len(stem) >= 4 and (
            re.search(rf"(?<![\w]){re.escape(stem)}(?![\w])", blob)
            or stem in re.sub(r"\s+", "", blob)
        ):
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
    "x": "site:x.com OR site:twitter.com",
    "instagram": "site:instagram.com",
    "youtube": "site:youtube.com",
    "linkedin": "site:linkedin.com",
    "facebook": "site:facebook.com",
}
_REVIEW_PLATFORM_FILTERS: dict[str, str] = {
    "glassdoor": "site:glassdoor.com",
    "trustpilot": "site:trustpilot.com/review",
    "g2": "site:g2.com/products",
}
_DISCOVERY_PLATFORMS: tuple[str, ...] = ("x", "instagram", "youtube", "linkedin", "facebook")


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
    potential_leads: list[str] = []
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

    # 2. Public search for missing enabled platforms (one targeted query per platform;
    #    core social platforms get budget priority before general reviews/contacts).
    search_name = normalize_company_name(company_name) or company_name
    domain_stem = domain.lower().removeprefix("www.").split(".", 1)[0] if domain else ""
    if len(domain_stem) >= 4 and search_name.startswith(domain_stem):
        search_name = domain_stem
    country_clean = country.strip()
    country_hint = (
        ""
        if country_clean.upper() in ("WORLDWIDE", "GLOBAL", "") or country_clean.lower() in search_name.lower()
        else f" {country_clean}"
    )
    social_hits: list[SearchHit] = []
    found_platforms = {p.platform for p in profiles_out}
    core_social = ("linkedin", "x", "instagram", "youtube", "facebook")
    ordered_platforms = [*core_social, *(p for p in _DISCOVERY_PLATFORMS if p not in core_social)]
    missing_platforms = [p for p in ordered_platforms if p not in found_platforms and p in _PLATFORM_SITE_FILTERS]
    platform_outcomes: dict[str, str] = {platform: "FOUND" for platform in found_platforms}
    for platform in missing_platforms:
        social_query = f"{search_name}{country_hint} ({_PLATFORM_SITE_FILTERS[platform]})"
        if budget is not None and not budget.acquire_search(social_query, agent="A3_REPUTATION"):
            search_budget_exhausted = True
            platform_outcomes[platform] = "BUDGET_SKIPPED"
            continue
        try:
            batch_hits = search_web_public(db, social_query, job_id=job_id, max_results=5)
            completed_searches += 1
            platform_outcomes[platform] = "NOT_FOUND"
            for hit in batch_hits:
                m = normalize_platform_url(hit.url)
                if m and m.platform == platform:
                    social_hits.append(hit)
                elif platform == "instagram" and "instagram.com/" in hit.url.lower():
                    hm = re.search(r"@([a-zA-Z0-9._]{3,30})", f"{hit.title} {hit.snippet}")
                    if hm and _matches_target_entity(hit, company_name, domain):
                        social_hits.append(SearchHit(
                            title=hit.title,
                            url=f"https://www.instagram.com/{hm.group(1)}",
                            snippet=hit.snippet,
                            provider=hit.provider,
                            published_at=hit.published_at,
                        ))
                elif platform == "youtube" and "youtube.com/" in hit.url.lower() and _matches_target_entity(hit, company_name, domain):
                    platform_outcomes["youtube"] = "FOUND"
                    if hit.url not in seen_urls and hit.url not in reused_urls:
                        seen_urls.add(hit.url)
                        ev_yt = create_evidence(
                            db,
                            company_id=company_id,
                            job_id=job_id,
                            agent="A3_REPUTATION",
                            title=hit.title or "YouTube video mention",
                            summary="Public YouTube result matching company.",
                            url=hit.url,
                            source_type=f"social_search_{hit.provider}",
                            excerpt=hit.snippet,
                            verification_status="PARTIALLY_VERIFIED",
                            confidence=0.6,
                            related_score_factor="social_presence",
                            is_primary_source=False,
                            published_at=_parse_iso_dt(hit.published_at),
                        )
                        evidence_ids.append(str(ev_yt.id))
        except SearchBudgetExceeded:
            search_budget_exhausted = True
            platform_outcomes[platform] = "BUDGET_SKIPPED"
        except SearchUnavailable:
            search_available = False
            platform_outcomes[platform] = "SEARCH_FAILED"

    # Combine review platforms (Glassdoor, Trustpilot, G2) into one search to conserve quota.
    review_targets = [rp for rp in _REVIEW_PLATFORM_FILTERS if rp not in found_platforms]
    if review_targets:
        review_query = f"{search_name}{country_hint} ({' OR '.join(_REVIEW_PLATFORM_FILTERS[rp] for rp in review_targets)})"
        if budget is not None and not budget.acquire_search(review_query, agent="A3_REPUTATION"):
            search_budget_exhausted = True
            for rp in review_targets:
                platform_outcomes[rp] = "BUDGET_SKIPPED"
        else:
            try:
                rev_hits = search_web_public(db, review_query, job_id=job_id, max_results=6)
                completed_searches += 1
                for rp in review_targets:
                    platform_outcomes[rp] = "NOT_FOUND"
                social_hits.extend(
                    hit for hit in rev_hits
                    if (m := normalize_platform_url(hit.url)) and m.platform in _REVIEW_PLATFORM_FILTERS
                )
            except SearchBudgetExceeded:
                search_budget_exhausted = True
                for rp in review_targets:
                    platform_outcomes[rp] = "BUDGET_SKIPPED"
            except SearchUnavailable:
                search_available = False
                for rp in review_targets:
                    platform_outcomes[rp] = "SEARCH_FAILED"

    social_hits = [hit for hit in social_hits if not is_third_party_homepage(hit.url, domain)]
    for hit in social_hits:
        match = normalize_platform_url(hit.url)
        if not match or (match.category != "social" and match.platform not in ("glassdoor", "trustpilot", "g2", "crunchbase")):
            continue
        canonical_url = match.canonical_url
        # Keep personal profiles (e.g. LinkedIn /in/...) under potential_leads, never as company accounts.
        if match.platform == "linkedin" and "/in/" in canonical_url:
            if _matches_target_entity(hit, company_name, domain):
                seen_urls.add(canonical_url)
                lead_label = f"{hit.title or match.handle or 'Personal profile'} — {canonical_url}"
                if lead_label not in potential_leads:
                    potential_leads.append(lead_label)
            continue
        normalized_title = normalize_company_name(hit.title)
        normalized_company = normalize_company_name(company_name)
        domain_stem = domain.lower().removeprefix("www.").split(".", 1)[0] if domain else ""
        domain_match = bool(domain and domain.lower() in f"{hit.title} {hit.snippet}".lower())
        collapsed_blob = re.sub(r"\s+", "", f"{normalized_title} {canonical_url}".lower())
        stem_match = bool(len(domain_stem) >= 4 and (domain_stem in collapsed_blob or domain_stem in re.sub(r"\s+", "", hit.snippet.lower())))
        if normalized_company not in normalized_title and not domain_match and not stem_match:
            continue
        if canonical_url in seen_urls or canonical_url in reused_urls or hit.url in seen_urls or hit.url in reused_urls:
            continue
        platform = match.platform

        conflict_dom = _detect_conflicting_domain(hit, domain)
        norm_name = normalize_company_name(company_name)
        name_in_blob = bool(norm_name and re.search(rf"(?<![\w]){re.escape(norm_name)}(?![\w])", f"{hit.title} {hit.snippet}".lower()))
        if conflict_dom and name_in_blob:
            seen_urls.add(canonical_url)
            platform_outcomes[platform] = "FOUND"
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
        platform_outcomes[platform] = "FOUND"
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
        existing_evs.append(ev)
        handle = _extract_handle(canonical_url, platform)
        if match.category == "review":
            mentions_out.append(
                ReputationMention(
                    classification="CUSTOMER_OPINION",
                    title=hit.title or f"{platform.title()} review",
                    source_url=canonical_url,
                    source_name=(urlparse(canonical_url).hostname or "").lower().removeprefix("www."),
                    published_at=hit.published_at,
                    excerpt=enforce_legal_safe_language(hit.snippet[:400]),
                    evidence_id=str(ev.id),
                )
            )
        if match.category == "social":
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

    for profile in profiles_out:
        if profile.ownership_status != "INCONSISTENT":
            platform_outcomes[profile.platform] = "FOUND"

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

    # Collect each section independently; search evidence survives direct access failures.
    from app.services.agents.social_enrichment import enrich_profiles
    collected_ids, collected_hits, enrichment_budget_exhausted, enrichment_search_available = enrich_profiles(
        profiles_out, db=db, company_id=company_id, job_id=job_id, company_name=company_name,
        domain=domain, budget=budget, fetch=fetch_page, search=search_web_public,
        evidence=create_evidence, manager=provider_manager, details=_extract_profile_details,
        matches_entity=_matches_target_entity, seed_evidence=existing_evs,
    )
    evidence_ids.extend(collected_ids)
    social_hits.extend(collected_hits)

    # Drop any extracted social/LinkedIn links that returned 404/unavailable when opened.
    dead_profiles = [p for p in profiles_out if p.fetch_status == "NOT_FOUND"]
    if dead_profiles:
        dead_urls = {p.url for p in dead_profiles}
        dead_ev_ids = {p.evidence_id for p in dead_profiles if p.evidence_id}
        profiles_out = [p for p in profiles_out if p.url not in dead_urls]
        evidence_ids = [eid for eid in evidence_ids if eid not in dead_ev_ids]
        for pending in list(db.new):
            if isinstance(pending, SocialProfile) and pending.job_id == job_id and pending.url in dead_urls:
                db.expunge(pending)
            elif isinstance(pending, Evidence) and pending.job_id == job_id and (str(pending.id) in dead_ev_ids or pending.url in dead_urls):
                db.expunge(pending)
        live_platforms = {p.platform for p in profiles_out if p.ownership_status != "INCONSISTENT"}
        for dp in dead_profiles:
            if dp.platform not in live_platforms:
                platform_outcomes[dp.platform] = "NOT_FOUND"

    for profile in profiles_out:
        if profile.employee_signal:
            signal = f"{profile.employee_signal} ({profile.platform})"
            if signal not in employee_signals:
                employee_signals.append(signal)
    search_budget_exhausted = search_budget_exhausted or enrichment_budget_exhausted
    search_available = search_available and enrichment_search_available
    profile_fetch_blocked = any(s.direct_status in ("RESTRICTED", "LOGIN_WALL") for p in profiles_out for s in p.sections)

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
        limitations.append("Some social sections could not be read directly. Available indexed excerpts are recorded separately with their sources.")
    if not search_available:
        limitations.append("One or more public searches were unavailable. Coverage and absence of results could not be established.")
        if not profiles_out and not mentions_out:
            reviews_summary = "Public social or review searches could not be completed."
    elif search_budget_exhausted:
        limitations.append("One or more public searches were skipped because the per-job search budget was reached.")
        if not profiles_out and not mentions_out and completed_searches == 0:
            reviews_summary = "Public social or review searches were skipped due to job search budget limits."

    for prof in profiles_out:
        if prof.fetch_status in ("RESTRICTED", "LOGIN_WALL") and not prof.about_summary and not prof.outbound_from_official_site:
            platform_outcomes[prof.platform] = "RESTRICTED"
        elif prof.platform not in platform_outcomes:
            platform_outcomes[prof.platform] = "FOUND"

    return (
        ReputationReport(
            platform_outcomes=platform_outcomes,  # type: ignore[arg-type]
            profiles=profiles_out,
            mentions=mentions_out,
            public_reviews_summary=reviews_summary,
            search_available=search_available,
            search_outcome=search_outcome,  # type: ignore[arg-type]
            search_budget_exhausted=search_budget_exhausted,
            complaints_or_news=complaints_or_news[:8],
            employee_presence_signals=employee_signals,
            inconsistent_profiles=inconsistent_profiles,
            potential_leads=potential_leads[:8],
            verification_status=rep_ver_status,  # type: ignore[arg-type]
            missing_information=missing_info,
            evidence_ids=evidence_ids,
            limitations=limitations,
        ),
        social_hits + rep_hits,
    )
