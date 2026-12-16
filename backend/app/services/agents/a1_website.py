from __future__ import annotations

from datetime import datetime, timezone
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import urlparse

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import WebsiteSnapshot
from app.schemas.research import EntityResolutionResult, JobBoard, WebsiteReport, WebsiteDetail
from app.services.agents.base import create_evidence
from app.services.pipeline.curator import analyze_website_authenticity
from app.services.pipeline.normalization import (
    extract_domain,
    fuzzy_name_similarity,
    normalize_domain_psl,
    normalize_website_url,
)
from app.services.providers import archived_homepage
from app.services.providers.archive import check_historical_website
from app.services.providers.crawl import CrawledPage, crawl_company_site
from app.services.providers.domain import (
    DomainIntel,
    get_cached_rdap_bootstrap,
    inspect_domain,
    inspect_domain_network,
    persist_domain_intel,
)
from app.services.providers.job_boards import BOARD_NAMES, belongs_to_company, describe_job_board, fetch_job_board, format_counts
from app.services.providers.manager import provider_manager
from app.services.providers.page_technology import group_technologies
from app.services.providers.search import SearchUnavailable, search_web_public

_DEFAULT_INSPECT_DOMAIN = inspect_domain


def _parse_iso_dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None

# Social, review and directory sites: never a company's own website, whoever supplied the URL.
THIRD_PARTY_PROFILE_HOSTS = frozenset({
    "linkedin.com",
    "facebook.com",
    "twitter.com",
    "x.com",
    "instagram.com",
    "youtube.com",
    "wikipedia.org",
    "crunchbase.com",
    "bloomberg.com",
    "glassdoor.com",
    "yelp.com",
    "bbb.org",
    "trustpilot.com",
})

# Also refused when the URL is only a search guess. A lead may legitimately supply one of these (e.g. a council on gov.uk).
_NON_OFFICIAL_HOSTS = THIRD_PARTY_PROFILE_HOSTS | {
    "g2.com",
    "capterra.com",
    "clutch.co",
    "goodfirms.co",
    "gleif.org",
    "sec.gov",
    "companieshouse.gov.uk",
    "gov.uk",
    "abr.business.gov.au",
    "orgbook.gov.bc.ca",
    "opencorporates.com",
    "dnb.com",
    "zoominfo.com",
    "apollo.io",
    "pitchbook.com",
    "tracxn.com",
    "zaubacorp.com",
    "tofler.in",
}


def _is_official_candidate(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower().removeprefix("www.")
    return bool(host) and not any(host == d or host.endswith(f".{d}") for d in _NON_OFFICIAL_HOSTS)


# Independent pointers to a company's own site (not search guesses).
_POINTER_SOURCES = {"wikidata", "lead_input", "email_domain"}
_LEAD_SOURCES = {"lead_input", "email_domain"}


def _is_ambiguous(entity_resolution: EntityResolutionResult | None) -> bool:
    return bool(entity_resolution and entity_resolution.status == "AMBIGUOUS")


def _validated_domains(entity_resolution: EntityResolutionResult | None) -> tuple[set[str], set[str]]:
    """Domains entity resolution accepted, and domains it opened and found not to name the company."""
    validations = entity_resolution.website_validations if entity_resolution else []
    accepted = {v.registered_domain for v in validations if v.accepted and v.registered_domain}
    rejected = {
        v.registered_domain for v in validations
        if v.fetched and not v.accepted and not v.name_present and v.registered_domain
    }
    return accepted, rejected - accepted


def _unfetched_pointer_site(entity_resolution: EntityResolutionResult | None) -> str | None:
    """Highest-ranked knowledge-base/lead website that entity resolution could not fetch (e.g. bot-blocked 403).

    A candidate that was fetched and then failed ownership checks is never reused here. When the identity is
    ambiguous, a knowledge-base site may belong to a same-name company, so only the lead's own pointers count.
    """
    if not entity_resolution:
        return None
    allowed = _LEAD_SOURCES if _is_ambiguous(entity_resolution) else _POINTER_SOURCES
    for v in entity_resolution.website_validations:  # already in rank order
        if v.fetched or not (set(v.sources) & allowed):
            continue
        url = normalize_website_url(v.url)
        if url:
            return url
    return None


def _homepage_url(url: str) -> str:
    """Map a search hit on a non-www subdomain (info., careers., blog.) to its registered domain's homepage."""
    psl = normalize_domain_psl(url)
    reg = (psl.get("registered_domain") or "").lower()
    host = (psl.get("host") or "").lower()
    if reg and host and host not in (reg, f"www.{reg}"):
        return f"https://{reg}"
    return url


def _compare_website_with_identity(
    *,
    company_name: str,
    final_url: str | None,
    extracted_names: list[str],
    entity_resolution: EntityResolutionResult | None,
) -> tuple[str, str, bool]:
    """Compare crawled website domain/names against resolved company identity."""
    target_name = (
        entity_resolution.resolved_entity.name
        if entity_resolution and entity_resolution.resolved_entity
        else company_name
    )
    expected_domain = (
        entity_resolution.resolved_entity.registered_domain
        if entity_resolution and entity_resolution.resolved_entity
        else None
    )
    final_reg = (normalize_domain_psl(final_url).get("registered_domain") if final_url else None) or None

    if not extracted_names and not final_reg:
        return "UNVERIFIED", "No crawled website identity signals available to compare against entity resolution.", False

    best_sim = max((fuzzy_name_similarity(target_name, cand) for cand in extracted_names), default=0.0)
    domain_matches = bool(expected_domain and final_reg and expected_domain == final_reg)
    domain_conflict = bool(expected_domain and final_reg and expected_domain != final_reg)

    if domain_conflict or (extracted_names and best_sim < 0.35 and not domain_matches):
        return (
            "MISMATCH",
            f"Website signals (domain={final_reg or 'unknown'}, names={extracted_names[:2]}) diverge from target '{target_name}' (expected domain={expected_domain or 'unspecified'}).",
            True,
        )
    if (domain_matches or not expected_domain) and best_sim >= 0.7:
        return (
            "ALIGNED",
            f"Website identity matches resolved entity '{target_name}' (name similarity={best_sim:.2f}).",
            False,
        )
    return (
        "PARTIAL",
        f"Website partially aligns with '{target_name}' (similarity={best_sim:.2f}, domain_match={domain_matches}).",
        False,
    )


def run_a1_website_investigator(
    db: Session,
    *,
    company_id: uuid.UUID,
    job_id: uuid.UUID,
    company_name: str,
    country: str,
    supplied_website: str | None,
    max_pages: int | None = None,
    entity_resolution: EntityResolutionResult | None = None,
    budget=None,
) -> tuple[WebsiteReport, list[CrawledPage]]:
    """A1 Website Investigator: discover/verify website, DNS/TLS/RDAP, crawl pages, check authenticity."""
    evidence_ids: list[str] = []
    limitations: list[str] = []
    missing_information: list[str] = []
    discovered_url: str | None = None

    target_url = normalize_website_url(supplied_website)
    if not target_url and entity_resolution and entity_resolution.resolved_entity and entity_resolution.resolved_entity.website_url:
        resolved_site = normalize_website_url(entity_resolution.resolved_entity.website_url)
        if resolved_site:
            discovered_url = resolved_site
            target_url = resolved_site

    if not target_url:
        pointer_site = _unfetched_pointer_site(entity_resolution)
        if pointer_site:
            # Prefer the knowledge base's own website over a fresh search guess; it stays unvalidated.
            discovered_url = pointer_site
            target_url = pointer_site
            limitations.append(
                f"Using website {pointer_site} from the lead or knowledge base; it could not be fetched during entity resolution "
                "(blocked or unreachable), so ownership is not validated."
            )

    if not target_url:
        country_hint = "" if country.strip().upper() in ("WORLDWIDE", "GLOBAL", "") else f" {country.strip()}"
        hits = []
        if _is_ambiguous(entity_resolution):
            limitations.append(
                "Public sources do not agree on which company this is, so no website was chosen from search results. "
                "Supply the company's website or registration number to continue."
            )
        else:
            try:
                hits = search_web_public(db, f'"{company_name}"{country_hint} official website', job_id=job_id, max_results=5)
            except SearchUnavailable:
                limitations.append("Public search unavailable; official website remains unknown.")
        accepted, rejected = _validated_domains(entity_resolution)
        hits = sorted(hits, key=lambda h: normalize_domain_psl(h.url).get("registered_domain") not in accepted)
        for hit in hits:
            if _is_official_candidate(hit.url) and normalize_domain_psl(hit.url).get("registered_domain") not in rejected:
                discovered_url = _homepage_url(hit.url)
                target_url = discovered_url
                ev = create_evidence(
                    db,
                    company_id=company_id,
                    job_id=job_id,
                    agent="A1_WEBSITE",
                    title=f"Discovered website candidate: {hit.title}",
                    summary=f"No website supplied; public search surfaced candidate {hit.url}.",
                    url=hit.url,
                    source_type=f"search_{hit.provider}",
                    excerpt=hit.snippet,
                    verification_status="PARTIALLY_VERIFIED",
                    confidence=0.72,
                    related_score_factor="website_discovery",
                    is_primary_source=False,
                )
                evidence_ids.append(str(ev.id))
                break
        if not target_url:
            if not _is_ambiguous(entity_resolution):
                limitations.append("No website was supplied and public search did not surface a clear official domain.")
            return (
                WebsiteReport(
                    supplied_url=supplied_website,
                    failure_classification="UNKNOWN",
                    verification_status="UNVERIFIED",
                    identity_alignment="UNVERIFIED",
                    missing_information=["Official company website URL"],
                    limitations=limitations,
                    evidence_ids=evidence_ids,
                ),
                [],
            )

    if budget is not None:
        allowed_pages = min(max_pages or get_settings().max_pages_per_job, budget.pools["pages"].initial_remaining)
        if allowed_pages <= 0 or not budget.spend("pages", allowed_pages):
            return WebsiteReport(supplied_url=supplied_website, failure_classification="UNKNOWN", limitations=["Page budget exhausted"]), []
        max_pages = allowed_pages
    domain = extract_domain(target_url)
    domain_intel: DomainIntel | None = None
    pages: list[CrawledPage] = []

    if domain and inspect_domain is _DEFAULT_INSPECT_DOMAIN:
        clean_dom = domain.strip().lower().removeprefix("www.")
        cached_dom = provider_manager.get_cached(db, "rdap_dns_tls", clean_dom)
        if cached_dom is not None:
            provider_manager.finalize_reservation(
                db, None, provider="rdap_dns_tls", operation="domain_check", job_id=job_id, success=True, cached=True
            )
            domain_intel = DomainIntel(**cached_dom)
            pages = crawl_company_site(db, target_url, job_id=job_id, max_pages=max_pages)
        else:
            settings = get_settings()
            bootstrap = get_cached_rdap_bootstrap(db)
            with ThreadPoolExecutor(max_workers=1) as dom_pool:
                dom_fut = dom_pool.submit(
                    inspect_domain_network,
                    clean_dom,
                    settings.provider_timeout_seconds,
                    bootstrap,
                )
                pages = crawl_company_site(db, target_url, job_id=job_id, max_pages=max_pages)
                raw_intel, dom_lat = dom_fut.result()
            domain_intel = persist_domain_intel(db, clean_dom, raw_intel, dom_lat, job_id=job_id)
    else:
        domain_intel = inspect_domain(db, domain, job_id=job_id) if domain else None
        pages = crawl_company_site(db, target_url, job_id=job_id, max_pages=max_pages)

    if domain_intel:
        ev_dom = create_evidence(
            db,
            company_id=company_id,
            job_id=job_id,
            agent="A1_WEBSITE",
            title=f"Domain DNS/TLS/RDAP check for {domain}",
            summary=(
                f"DNS resolved={domain_intel.dns_resolved}, TLS valid={domain_intel.tls_valid}, "
                f"RDAP age_days={domain_intel.domain_age_days}."
            ),
            url=f"https://rdap.org/domain/{normalize_domain_psl(domain).get('registered_domain') or domain}",
            source_type="rdap_dns_tls",
            excerpt=f"Registrar: {domain_intel.registrar or 'unknown'}; Created: {domain_intel.rdap_created_at or 'unknown'}",
            verification_status="VERIFIED" if domain_intel.dns_resolved else "UNVERIFIED",
            confidence=0.92 if domain_intel.dns_resolved else 0.7,
            related_score_factor="domain_authenticity",
            is_primary_source=True,
        )
        evidence_ids.append(str(ev_dom.id))

    auth = analyze_website_authenticity(pages, domain_intel)

    all_emails: list[str] = []
    all_phones: list[str] = []
    all_addresses: list[str] = []
    sections_detected: set[str] = set()
    social_links: dict[str, str] = {}
    contact_sources: dict[str, str] = {}
    extracted_names: list[str] = []
    merged_json_ld: dict[str, Any] = {}
    collected_details: list[WebsiteDetail] = []
    page_outcomes = []

    for page in pages:
        successful = 200 <= page.status_code < 300 and bool(page.text.strip()) and getattr(page, "page_status", "ACCESSIBLE") == "ACCESSIBLE"
        page_outcomes.append({"url": page.final_url or page.url, "status": page.page_status,
                              "reason": page.error_detail or ("" if successful else f"HTTP {page.status_code}")})
        page_jld = getattr(page, "json_ld_org", None) or {}
        if page_jld and not merged_json_ld:
            merged_json_ld = {**page_jld, "source_url": page.final_url or page.url}
        if successful and page.title:
            extracted_names.append(page.title.split("|")[0].split("-")[0].strip())
        if successful and (page_jld.get("legalName") or page_jld.get("name")):
            extracted_names.append(str(page_jld.get("legalName") or page_jld.get("name")))
        if successful:
            all_emails.extend(page.emails)
            all_phones.extend(page.phones)
            all_addresses.extend(getattr(page, "addresses", []) or [])
            for contact in [*page.emails, *page.phones, *(getattr(page, "addresses", []) or [])]:
                contact_sources.setdefault(contact, page.final_url or page.url)
            sections_detected.update(getattr(page, "sections_detected", []) or [])
            social_links.update(page.social_links)
        if not successful:
            continue  # Access failures are outcomes, not factual company evidence.
        ev = create_evidence(
            db,
            company_id=company_id,
            job_id=job_id,
            agent="A1_WEBSITE",
            title=page.title or f"Crawled page {page.url}",
            summary=f"HTTP {page.status_code} ({getattr(page, 'page_status', 'ACCESSIBLE')}) via {page.provider}; extracted {len(page.text)} chars.",
            url=page.final_url or page.url,
            source_type="official_website",
            excerpt=page.text[:1100],
            verification_status="VERIFIED" if successful else "UNVERIFIED",
            confidence=0.9 if successful else 0.4,
            related_score_factor="website_content",
            is_primary_source=True,
            published_at=_parse_iso_dt(getattr(page, "published_at", None)),
            provider=page.provider,
        )
        evidence_ids.append(str(ev.id))
        for detail in getattr(page, "collected_details", []):
            detail_ev = create_evidence(db, company_id=company_id, job_id=job_id, agent="A1_WEBSITE",
                title=detail["label"], summary=detail["text"], excerpt=detail["text"], url=page.final_url or page.url,
                source_type="official_website", verification_status="PARTIALLY_VERIFIED", confidence=0.75,
                is_primary_source=True, provider=page.provider)
            evidence_ids.append(str(detail_ev.id))
            collected_details.append(WebsiteDetail(**detail, url=page.final_url or page.url, evidence_id=str(detail_ev.id)))

    if domain and any(outcome["status"] in ("BLOCKED", "ROBOTS_DISALLOWED", "INACCESSIBLE", "JS_REQUIRED") for outcome in page_outcomes):
        from app.services.agents.website_enrichment import indexed_website_details
        recovered, recovery_reason = indexed_website_details(db, domain=domain, company_id=company_id, job_id=job_id, budget=budget)
        collected_details.extend(recovered)
        evidence_ids.extend(item.evidence_id for item in recovered)
        if recovery_reason:
            limitations.append(recovery_reason)

    available_pages = [
        page for page in pages
        if 200 <= page.status_code < 300 and page.text.strip() and getattr(page, "page_status", "ACCESSIBLE") not in ("BLOCKED", "JS_REQUIRED")
    ]
    reachable = bool(available_pages)
    first_page = pages[0] if pages else None
    is_js_only = bool(first_page and getattr(first_page, "is_js_only", False) and not reachable)

    historical_summary: str | None = None
    earlier_homepage: str | None = None
    settings = get_settings()
    if domain and settings.enable_historical_checks:
        hist = check_historical_website(db, domain, job_id=job_id)
        if hist.wayback_available or hist.commoncrawl_available:
            parts = []
            if hist.wayback_available:
                first, last = (str(stamp or "")[:4] for stamp in (hist.wayback_earliest_timestamp, hist.wayback_latest_timestamp))
                span = f" from {first}" + (f" to {last}" if last and last != first else "") if first else ""
                parts.append(f"The Wayback Machine holds copies{span}.")
            if hist.commoncrawl_available:
                parts.append(f"Common Crawl holds {hist.commoncrawl_sample_count} sampled page(s) (collection {hist.commoncrawl_collection or 'unknown'}).")
            historical_summary = " ".join(parts)
            ev_hist = create_evidence(
                db,
                company_id=company_id,
                job_id=job_id,
                agent="A1_WEBSITE",
                title=f"Historical archive check for {domain}",
                summary=historical_summary,
                url=hist.wayback_snapshot_url or f"https://web.archive.org/web/*/{domain}",
                source_type="archive_wayback_commoncrawl",
                excerpt=historical_summary,
                verification_status="PARTIALLY_VERIFIED",
                confidence=0.72,
                related_score_factor="domain_authenticity",
                is_primary_source=False,
            )
            evidence_ids.append(str(ev_hist.id))
            old_copy = archived_homepage.read_archived_homepage(db, domain, company_name, job_id=job_id) if hist.wayback_available else None
            if old_copy:
                homepage = next((page for page in available_pages if urlparse(page.final_url).path in ("", "/")), None)
                earlier_homepage = archived_homepage.describe_archived_homepage(old_copy, homepage.title if homepage else "")
                ev_old = create_evidence(
                    db,
                    company_id=company_id,
                    job_id=job_id,
                    agent="A1_WEBSITE",
                    title=f"Homepage of {domain} saved on {old_copy.copied_at}",
                    summary=earlier_homepage,
                    url=old_copy.url,
                    source_type=archived_homepage.SOURCE_TYPE,
                    excerpt=earlier_homepage,
                    verification_status="PARTIALLY_VERIFIED",
                    confidence=0.7,
                    related_score_factor="website_history",
                    is_primary_source=False,
                    provider="wayback",
                )
                evidence_ids.append(str(ev_old.id))
        else:
            historical_summary = "No historical archive records located or archive check unavailable."

    if pages:
        db.add(
            WebsiteSnapshot(
                company_id=company_id,
                job_id=job_id,
                url=target_url,
                final_url=first_page.final_url if first_page else None,
                http_status=first_page.status_code if first_page else None,
                tls_valid=domain_intel.tls_valid if domain_intel else None,
                dns_resolved=domain_intel.dns_resolved if domain_intel else None,
                domain_age_days=domain_intel.domain_age_days if domain_intel else None,
                rdap_data=domain_intel.rdap_raw if domain_intel else {},
                metadata_json={
                    "pages_crawled": [p.final_url for p in pages],
                    "sections_detected": sorted(sections_detected),
                    "emails": sorted(set(all_emails)),
                    "phones": sorted(set(all_phones)),
                    "addresses": sorted(set(all_addresses)),
                    "social_links": social_links,
                    "json_ld_org": merged_json_ld,
                    "access_status": getattr(first_page, "page_status", "ACCESSIBLE") if first_page else "INACCESSIBLE",
                },
                authenticity_flags=auth["authenticity_flags"],
                content_hash=first_page.content_hash if first_page else "",
            )
        )
        db.flush()

    access_status = "ACCESSIBLE" if reachable else (getattr(first_page, "page_status", "INACCESSIBLE") if first_page else "INACCESSIBLE")
    failure_classification = "VERIFIED_POSITIVE"
    if first_page and getattr(first_page, "page_status", "") == "ROBOTS_DISALLOWED":
        access_status = "ROBOTS_DISALLOWED"
        failure_classification = "ACCESS_RESTRICTED"
        limitations.append("Website crawling was skipped because robots.txt disallows automated access.")
    elif first_page and (first_page.status_code in (401, 403, 429) or getattr(first_page, "page_status", "") == "BLOCKED"):
        access_status = "BLOCKED"
        failure_classification = "ACCESS_RESTRICTED"
        limitations.append(f"Public website access was blocked by site security or rate limits (HTTP {first_page.status_code or 'challenge'}).")
    elif first_page and first_page.status_code in (404, 410):
        access_status = "NOT_FOUND"
        failure_classification = "CONFIRMED_NEGATIVE" if not (domain_intel and domain_intel.dns_resolved) else "TECHNICAL_FAILURE"
        limitations.append(f"Target path returned HTTP {first_page.status_code} (page unavailable), though domain DNS resolved={domain_intel.dns_resolved if domain_intel else 'unknown'}.")
    elif is_js_only:
        access_status = "JS_REQUIRED"
        failure_classification = "TECHNICAL_FAILURE"
        limitations.append("Target homepage returned a client-side JavaScript shell with minimal static content.")
    elif auth["is_parked"]:
        failure_classification = "CONFIRMED_NEGATIVE"
        limitations.append("Domain resolved to a parked or domain-for-sale page without operating business content.")
    elif not reachable:
        if domain_intel and not domain_intel.dns_resolved:
            failure_classification = "CONFIRMED_NEGATIVE"
            limitations.append(f"Target domain {domain or target_url} did not resolve via public DNS (website not found).")
        else:
            failure_classification = "TECHNICAL_FAILURE"
            limitations.append(f"Target website {target_url} was temporarily unavailable or failed to return readable content.")

    unique_names = [n for n in dict.fromkeys(extracted_names) if n][:5]
    id_alignment, id_notes, id_mismatch = _compare_website_with_identity(
        company_name=company_name,
        final_url=first_page.final_url if first_page else target_url,
        extracted_names=unique_names,
        entity_resolution=entity_resolution,
    )
    auth_flags = list(auth["authenticity_flags"])
    if id_mismatch and "website_identity_mismatch" not in auth_flags:
        auth_flags.append("website_identity_mismatch")

    job_board: JobBoard | None = None
    linked_boards = list(dict.fromkeys(link for page in available_pages for link in getattr(page, "job_boards", [])))
    own_boards = [link for link in linked_boards if belongs_to_company(link.partition(":")[2], company_name, domain)]
    if own_boards and not id_mismatch and not auth["is_parked"]:
        job_board = fetch_job_board(db, own_boards[0], job_id=job_id)
        if job_board:
            parts = [describe_job_board(job_board), f"Departments: {format_counts(job_board.departments)}." if job_board.departments else "",
                     f"Newest: {'; '.join(job_board.newest_titles)}." if job_board.newest_titles else "",
                     f"Skills named: {format_counts(job_board.skills)}." if job_board.skills else ""]
            ev_jobs = create_evidence(
                db,
                company_id=company_id,
                job_id=job_id,
                agent="A1_WEBSITE",
                title=f"Open vacancies for {domain} on {BOARD_NAMES[job_board.provider]}",
                summary=parts[0],
                url=job_board.url,
                source_type=f"job_board_{job_board.provider}",
                excerpt=" ".join(part for part in parts if part),
                verification_status="PARTIALLY_VERIFIED",
                confidence=0.85,
                related_score_factor="hiring",
                is_primary_source=False,
                provider=job_board.provider,
            )
            job_board.evidence_id = str(ev_jobs.id)
            evidence_ids.append(job_board.evidence_id)
        else:
            limitations.append("The website links to a public job board, but its vacancies could not be read.")
    elif linked_boards and not own_boards:
        limitations.append("The website links to a job board whose name does not match this company, so its vacancies were not counted.")

    technologies: dict[str, CrawledPage] = {}  # name -> first page it was found on
    if not id_mismatch and not auth["is_parked"]:
        for page in available_pages:
            for name in getattr(page, "technologies", []):
                technologies.setdefault(name, page)
    technology_evidence_id: str | None = None
    if technologies:
        source_page = next(iter(technologies.values()))
        places = [f"{name} (on {urlparse(page.final_url).path or '/'})" for name, page in technologies.items()]
        ev_code = create_evidence(
            db,
            company_id=company_id,
            job_id=job_id,
            agent="A1_WEBSITE",
            title=f"Technologies in the page code of {domain}",
            summary="; ".join(f"{group}: {', '.join(names)}" for group, names in group_technologies(list(technologies)).items()),
            url=f"{source_page.final_url.partition('#')[0]}#page-code",  # its own source entry, not merged with the page text
            source_type="website_code",
            excerpt=f"Found in page code: {'; '.join(places)}.",
            verification_status="PARTIALLY_VERIFIED",
            confidence=0.8,
            related_score_factor="technology",
            is_primary_source=False,
            provider=source_page.provider,
        )
        technology_evidence_id = str(ev_code.id)
        evidence_ids.append(technology_evidence_id)

    if not domain_intel or domain_intel.rdap_created_at is None:
        missing_information.append("RDAP domain registration date unavailable")
    if not all_emails and not all_phones:
        missing_information.append("Public website email/phone contact unavailable")
    if not all_addresses:
        missing_information.append("Registered or office address not extracted from website")
    for expected_sec in ("about", "services", "contact", "team", "portfolio"):
        if expected_sec not in sections_detected:
            missing_information.append(f"'{expected_sec}' section page not covered")

    if id_mismatch:
        w_ver_status = "CONFLICTING"
    elif reachable and id_alignment in ("ALIGNED", "PARTIAL"):
        w_ver_status = "VERIFIED" if id_alignment == "ALIGNED" else "PARTIALLY_VERIFIED"
    elif failure_classification == "ACCESS_RESTRICTED" and domain_intel and domain_intel.dns_resolved:
        w_ver_status = "PARTIALLY_VERIFIED"
    else:
        w_ver_status = "UNVERIFIED"

    report = WebsiteReport(
        collected_details=collected_details,
        page_outcomes=page_outcomes,
        supplied_url=supplied_website,
        discovered_url=discovered_url,
        final_url=first_page.final_url if first_page else None,
        domain=domain,
        reachable=reachable,
        http_status=first_page.status_code if first_page else None,
        dns_resolved=domain_intel.dns_resolved if domain_intel else False,
        tls_valid=domain_intel.tls_valid if domain_intel else None,
        domain_age_days=domain_intel.domain_age_days if domain_intel else None,
        rdap_created_at=domain_intel.rdap_created_at if domain_intel else None,
        pages_crawled=[p.final_url for p in available_pages],
        sections_detected=sorted(sections_detected),
        extracted_company_names=unique_names,
        extracted_addresses=sorted(set(all_addresses))[:5],
        extracted_phones=sorted(set(all_phones))[:5],
        extracted_emails=sorted(set(all_emails))[:5],
        contact_sources=contact_sources,
        social_links=social_links,
        authenticity_flags=sorted(set(auth_flags)),
        is_parked=auth["is_parked"],
        has_placeholder_text=auth["has_placeholder_text"],
        duplicate_template_signals=auth["duplicate_template_signals"],
        access_status=access_status,
        failure_classification=failure_classification,
        verification_status=w_ver_status,  # type: ignore[arg-type]
        identity_alignment=id_alignment,  # type: ignore[arg-type]
        identity_comparison_notes=id_notes,
        is_js_only=is_js_only,
        json_ld_org=merged_json_ld,
        historical_summary=historical_summary,
        earlier_homepage=earlier_homepage,
        job_board=job_board,
        page_technologies=list(technologies),
        page_technology_evidence_id=technology_evidence_id,
        summary=(
            f"Website {domain or target_url} status={access_status} ({failure_classification}), reachable={reachable}, "
            f"identity={id_alignment}, pages={len(pages)}, sections={','.join(sorted(sections_detected)) or 'none'}, "
            f"TLS={domain_intel.tls_valid if domain_intel else None}, age_days={domain_intel.domain_age_days if domain_intel else None}."
        ),
        evidence_ids=evidence_ids,
        missing_information=missing_information,
        limitations=limitations,
    )
    return report, available_pages
