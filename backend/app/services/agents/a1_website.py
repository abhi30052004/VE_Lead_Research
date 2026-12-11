from __future__ import annotations

import uuid
from urllib.parse import urlparse

from sqlalchemy.orm import Session

from app.db.models import WebsiteSnapshot
from app.schemas.research import WebsiteReport
from app.services.agents.base import create_evidence
from app.services.pipeline.curator import analyze_website_authenticity
from app.services.pipeline.normalization import extract_domain, normalize_website_url
from app.services.providers.crawl import CrawledPage, crawl_company_site
from app.services.providers.domain import DomainIntel, inspect_domain
from app.services.providers.search import search_web_public

_NON_OFFICIAL_HOSTS = {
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
}


def _is_official_candidate(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower().removeprefix("www.")
    return bool(host) and not any(host == d or host.endswith(f".{d}") for d in _NON_OFFICIAL_HOSTS)


def run_a1_website_investigator(
    db: Session,
    *,
    company_id: uuid.UUID,
    job_id: uuid.UUID,
    company_name: str,
    country: str,
    supplied_website: str | None,
) -> tuple[WebsiteReport, list[CrawledPage]]:
    """A1 Website Investigator: discover/verify website, DNS/TLS/RDAP, crawl pages, check authenticity."""
    evidence_ids: list[str] = []
    limitations: list[str] = []
    discovered_url: str | None = None

    target_url = normalize_website_url(supplied_website)
    if not target_url:
        hits = search_web_public(db, f'"{company_name}" {country} official website', job_id=job_id, max_results=5)
        for hit in hits:
            if _is_official_candidate(hit.url):
                discovered_url = hit.url
                target_url = hit.url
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
            limitations.append("No website was supplied and public search did not surface a clear official domain.")
            return WebsiteReport(supplied_url=supplied_website, limitations=limitations, evidence_ids=evidence_ids), []

    domain = extract_domain(target_url)
    domain_intel: DomainIntel | None = inspect_domain(db, domain, job_id=job_id) if domain else None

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
            url=f"https://rdap.org/domain/{domain}",
            source_type="rdap_dns_tls",
            excerpt=f"Registrar: {domain_intel.registrar or 'unknown'}; Created: {domain_intel.rdap_created_at or 'unknown'}",
            verification_status="VERIFIED" if domain_intel.dns_resolved else "UNVERIFIED",
            confidence=0.92 if domain_intel.dns_resolved else 0.7,
            related_score_factor="domain_authenticity",
            is_primary_source=True,
        )
        evidence_ids.append(str(ev_dom.id))

    pages = crawl_company_site(db, target_url, job_id=job_id)
    auth = analyze_website_authenticity(pages, domain_intel)

    all_emails: list[str] = []
    all_phones: list[str] = []
    social_links: dict[str, str] = {}
    extracted_names: list[str] = []

    for page in pages:
        successful = 200 <= page.status_code < 300 and bool(page.text.strip())
        if successful and page.title:
            extracted_names.append(page.title.split("|")[0].split("-")[0].strip())
        if successful:
            all_emails.extend(page.emails)
            all_phones.extend(page.phones)
            social_links.update(page.social_links)
        ev = create_evidence(
            db,
            company_id=company_id,
            job_id=job_id,
            agent="A1_WEBSITE",
            title=page.title or f"Crawled page {page.url}",
            summary=f"HTTP {page.status_code} via {page.provider}; extracted {len(page.text)} chars.",
            url=page.final_url or page.url,
            source_type="official_website",
            excerpt=page.text[:600],
            verification_status="VERIFIED" if successful else "UNVERIFIED",
            confidence=0.9 if successful else 0.4,
            related_score_factor="website_content",
            is_primary_source=True,
        )
        evidence_ids.append(str(ev.id))

    available_pages = [page for page in pages if 200 <= page.status_code < 300 and page.text.strip()]
    reachable = bool(available_pages)
    first_page = pages[0] if pages else None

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
                    "emails": sorted(set(all_emails)),
                    "phones": sorted(set(all_phones)),
                    "social_links": social_links,
                },
                authenticity_flags=auth["authenticity_flags"],
                content_hash=first_page.content_hash if first_page else "",
            )
        )
        db.flush()
    if first_page and first_page.status_code in (401, 403, 429):
        limitations.append(f"Public website access was restricted (HTTP {first_page.status_code}).")
    elif not reachable:
        limitations.append(f"Target website {target_url} was unreachable or blocked crawling.")

    report = WebsiteReport(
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
        extracted_company_names=[n for n in dict.fromkeys(extracted_names) if n][:5],
        extracted_phones=sorted(set(all_phones))[:5],
        extracted_emails=sorted(set(all_emails))[:5],
        social_links=social_links,
        authenticity_flags=auth["authenticity_flags"],
        is_parked=auth["is_parked"],
        has_placeholder_text=auth["has_placeholder_text"],
        duplicate_template_signals=auth["duplicate_template_signals"],
        summary=(
            f"Website {domain or target_url} reachable={reachable}, pages={len(pages)}, "
            f"TLS={domain_intel.tls_valid if domain_intel else None}, age_days={domain_intel.domain_age_days if domain_intel else None}."
        ),
        evidence_ids=evidence_ids,
        limitations=limitations,
    )
    return report, available_pages
