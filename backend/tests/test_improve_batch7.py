"""Batch 7: optional country, intelligence sections, and the record of which sources were tried."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from bs4 import BeautifulSoup
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.models import Company, Evidence, ProviderUsageLog, ResearchJob
from app.schemas.leads import LeadCreate, LeadWebhookPayload
from app.schemas.reports import CompanyReport
from app.services.pipeline.fact_checker import run_final_fact_check
from app.services.pipeline.report_content import build_company_report
from app.services.pipeline.reports import render_markdown_report, render_pdf_report
from app.services.pipeline.source_activity import classify_failure, collect_source_activity, summarise_attempts
from app.services.providers.crawl import _extract_json_ld_org

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
HOME = "https://acme.com/"
CONTACT = "https://acme.com/contact"


def _log(provider, operation, *, success=True, error=None, cached=False, job_id=None, at=NOW):
    return ProviderUsageLog(id=uuid4(), provider=provider, operation=operation, month_key="2026-12", success=success,
                            error=error, cached=cached, job_id=job_id, units=0, created_at=at)


def _evidence(company_id, url, kind, title, excerpt="", provider="public_http", status="VERIFIED", published=None):
    return Evidence(id=uuid4(), company_id=company_id, title=title, url=url, source_type=kind, excerpt=excerpt, summary="",
                    confidence=0.8, retrieved_at=NOW, verification_status=status, provider=provider, published_at=published)


def _report(logs=(), *, website=None, reputation=None, search_available=True):
    company = Company(id=uuid4(), name="Acme Ltd", domain="acme.com", country="GB")
    job = ResearchJob(id=uuid4(), status="COMPLETED", created_at=NOW, started_at=NOW, completed_at=NOW)
    home = _evidence(company.id, HOME, "official_website", "Acme Ltd", "Acme builds Python software in Germany. Join our team.")
    contact = _evidence(company.id, CONTACT, "official_website", "Contact Acme", "Contact us")
    registry = _evidence(company.id, "https://example.gov/acme", "registry_companies_house", "Acme Ltd", "Acme Ltd 123", "companies_house")
    archive = _evidence(company.id, "https://web.archive.org/web/2001/http://acme.com/", "archive_wayback_commoncrawl",
                        "Historical archive check for acme.com", "The Wayback Machine holds copies from 2001.", status="PARTIALLY_VERIFIED")
    review = _evidence(company.id, "https://www.trustpilot.com/review/acme.com", "reputation_tavily", "Acme Ltd reviews",
                       "Acme Ltd customer reviews", "tavily", "PARTIALLY_VERIFIED", NOW - timedelta(days=30))
    employer = _evidence(company.id, "https://www.glassdoor.com/acme", "reputation_tavily", "Acme Ltd employee reviews",
                         "Acme Ltd staff reviews", "tavily", "PARTIALLY_VERIFIED")
    items = [home, contact, registry, archive, review, employer]
    job.partial_results = {
        "a1_website": {
            "reachable": True, "domain": "acme.com", "evidence_ids": [str(home.id), str(contact.id), str(archive.id)],
            "extracted_emails": ["info@acme.com", "jane.doe@acme.com", "info@agency.example"],
            "extracted_phones": ["+44 20 7946 0000", "2026 12 01 15"],
            "contact_sources": {"info@acme.com": CONTACT, "jane.doe@acme.com": CONTACT, "+44 20 7946 0000": CONTACT, "2026 12 01 15": HOME},
            "historical_summary": "The Wayback Machine holds copies from 2001.",
            "json_ld_org": {"source_url": HOME, "description": "We build software.", "foundingDate": "1999", "founders": ["Ada Byron"]},
            **(website or {}),
        },
        "a2_legal": {"country": "GB", "coverage_status": "COVERED", "match_found": True, "legal_name": "Acme Ltd",
                     "evidence_ids": [str(registry.id)], "match_confidence": 0.9,
                     "officers": [{"name": "Sam Active", "role": "director"}, {"name": "Former Person", "role": "director", "resigned_on": "2020-01-01"}]},
        "a3_reputation": {"search_available": search_available, "evidence_ids": [str(review.id), str(employer.id)], "mentions": [
            {"classification": "CUSTOMER_OPINION", "title": review.title, "source_url": review.url, "evidence_id": str(review.id)},
            {"classification": "CUSTOMER_OPINION", "title": employer.title, "source_url": employer.url, "evidence_id": str(employer.id)},
        ]} if reputation is None else {**reputation, "search_available": search_available},
        "a4_business": {"evidence_ids": [str(home.id)], "business_model": "B2B Services / Solutions",
                        "operating_regions": ["Germany", "IN"], "technology_and_ops_capabilities": ["Python", "Kubernetes"]},
    }
    report = build_company_report(
        company=company, job=job, scorecard=None, triage=None, evidence_items=items, conflicts=[], risk_flags=[],
        source_activity=summarise_attempts(list(logs), items),
    )
    return report, items, company


def _section(report, key):
    return next((s for s in report.intelligence_sections if s.key == key), None)


def _details(report, key):
    section = _section(report, key)
    return [f.detail for f in section.findings] if section else []


# --- optional country -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("model", [LeadCreate, LeadWebhookPayload])
@pytest.mark.parametrize("extra", [{}, {"country": None}, {"country": ""}, {"country": "  "}])
def test_missing_country_means_worldwide(model, extra):
    assert model(company_name="Acme", **extra).country == "WORLDWIDE"


@pytest.mark.parametrize("model", [LeadCreate, LeadWebhookPayload])
def test_supplied_country_is_kept_and_still_validated(model):
    assert model(company_name="Acme", country="GB").country == "GB"
    with pytest.raises(ValueError):
        model(company_name="Acme", country="G")


# --- intelligence sections --------------------------------------------------------------------------------------------

def test_every_intelligence_finding_cites_a_source_and_survives_the_fact_check():
    report, items, company = _report()
    findings = [f for s in report.intelligence_sections for f in s.findings]
    assert findings and all(f.references for f in findings)
    outcome = run_final_fact_check(report, evidence_items=items, company_id=str(company.id))
    assert not [issue for issue in outcome.issues if any(f"[{s.key}]" in issue for s in report.intelligence_sections)]


def test_contacts_exclude_named_people_other_domains_and_number_noise():
    report, _, _ = _report()
    assert _details(report, "contacts") == ["info@acme.com", "+44 20 7946 0000"]
    assert "jane.doe" not in report.model_dump_json() and "agency.example" not in report.model_dump_json()


def test_contact_cites_the_page_it_was_read_from():
    report, _, _ = _report()
    source = {s.reference: s for s in report.sources}[_section(report, "contacts").findings[0].references[0]]
    assert source.url == CONTACT


def test_leadership_lists_current_officers_only():
    report, _, _ = _report()
    names = [f.label for f in _section(report, "leadership").findings]
    assert names == ["Sam Active", "Ada Byron"]


def test_reviews_are_split_by_audience_and_not_repeated():
    report, _, _ = _report()
    assert len(_details(report, "customer_reputation")) == 1 and "trustpilot.com, 2026-11-01" in _details(report, "customer_reputation")[0]
    assert len(_details(report, "employee_reputation")) == 1 and "glassdoor.com" in _details(report, "employee_reputation")[0]
    core = next(s for s in report.sections if s.key == "reputation")
    assert not [f for f in core.findings if f.label == "Public mention"]


def test_only_terms_present_on_the_website_are_reported():
    report, _, _ = _report()
    assert _details(report, "technology") == ["Python"]
    assert "Germany" in _details(report, "business_model") and not any("IN" in d.split(", ") for d in _details(report, "business_model"))


def test_archive_check_is_attributed_to_the_company():
    report, _, _ = _report()
    assert _details(report, "history") == ["The Wayback Machine holds copies from 2001."]


def test_missing_sections_say_why_instead_of_appearing_empty():
    report, _, _ = _report(reputation={}, search_available=False)
    reasons = {item.key: item.reason for item in report.unavailable_sections}
    assert reasons["news"] == "Public search was unavailable for this run."
    assert not set(reasons) & {s.key for s in report.intelligence_sections}


def test_reports_saved_before_this_change_still_load():
    report, _, _ = _report()
    old = report.model_dump(mode="json")
    for key in ("intelligence_sections", "unavailable_sections", "source_activity", "source_summary"):
        old.pop(key)
    for source in old["sources"]:
        for key in ("category", "collection_method", "published_at"):
            source.pop(key)
    assert CompanyReport.model_validate(old).source_summary is None


def test_founders_and_staff_come_from_structured_data():
    html = ('<script type="application/ld+json">{"@type":"Organization","name":"Acme","founder":[{"@type":"Person","name":"Ada Byron"},'
            '{"@type":"Person"}],"numberOfEmployees":{"minValue":50,"maxValue":200}}</script>')
    org = _extract_json_ld_org(BeautifulSoup(html, "html.parser"))
    assert org["founders"] == ["Ada Byron"] and org["numberOfEmployees"] == "50-200"


# --- sources tried ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("error", "status"),
    [
        ("HTTP 403 access blocked", "RESTRICTED"), ("Disallowed by target robots.txt", "RESTRICTED"),
        ("Client error '429 Too Many Requests'", "QUOTA_EXCEEDED"), ("HTTP 404 page not found", "NOT_FOUND"),
        ("ReadTimeout", "FAILED"), (None, "FAILED"),
        ("Server error '500' for url 'https://api.example/403?key=SECRET'", "FAILED"),
    ],
)
def test_failures_are_classified_without_leaking_the_raw_error(error, status):
    got, reason = classify_failure(error)
    assert got == status and "SECRET" not in reason and "http" not in reason


def test_attempts_are_grouped_and_llm_calls_are_not_sources():
    ev = _evidence(uuid4(), "https://x.example", "registry_gleif", "x", provider="gleif")
    rows = {r.source: r for r in summarise_attempts([
        _log("http_crawler", "crawl"), _log("http_crawler", "crawl", success=False, error="HTTP 403 access blocked"),
        _log("gleif", "registry_lookup", cached=True), _log("wikidata", "entity_discovery"),
        _log("gdelt", "news", success=False, error="ReadTimeout"), _log("groq", "llm_structured"),
    ], [ev])}
    assert rows["Company website (direct fetch)"].status == "PARTIAL"
    assert (rows["GLEIF legal entity register"].status, rows["GLEIF legal entity register"].from_cache) == ("SUCCESS", 1)
    assert rows["Wikidata"].status == "NOT_FOUND"
    assert rows["GDELT news index"].status == "FAILED"
    assert len(rows) == 4


def test_activity_is_limited_to_this_run_and_shows_switched_off_sources(monkeypatch):
    for key, value in {"TAVILY_MONTHLY_LIMIT": "0", "ENABLE_DUCKDUCKGO_FALLBACK": "false", "COMPANIES_HOUSE_API_KEY": ""}.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    engine = create_engine("sqlite://")
    ProviderUsageLog.__table__.create(engine)
    job_id, kwargs = uuid4(), {"since": NOW, "evidence": [], "country": "GB"}
    with Session(engine) as db:
        db.add_all([_log("http_crawler", "crawl", job_id=job_id), _log("http_crawler", "crawl", job_id=uuid4()),
                    _log("http_crawler", "crawl", job_id=job_id, at=NOW - timedelta(days=1))])
        db.commit()
        live = {r.source: r.status for r in collect_source_activity(db, job_id=job_id, include_inactive=True, **kwargs)}
        later = collect_source_activity(db, job_id=job_id, include_inactive=False, **kwargs)
    get_settings.cache_clear()
    assert [(r.source, r.attempts) for r in later] == [("Company website (direct fetch)", 1)]
    assert live["Tavily search"] == live["DuckDuckGo search"] == "DISABLED"
    assert live["UK Companies House"] == "NOT_CONFIGURED"


def test_summary_counts_and_exports_match():
    report, _, _ = _report([_log("http_crawler", "crawl"), _log("gdelt", "news", success=False, error="ReadTimeout")])
    assert (report.source_summary.attempted, report.source_summary.successful, report.source_summary.failed) == (2, 1, 1)
    assert report.source_summary.verified_evidence == 3
    markdown = render_markdown_report(report)
    for text in ("## Research Sources & Evidence", "Sources attempted: 2", "## Leadership", "GDELT news index", "did not respond in time"):
        assert text in markdown
    assert render_pdf_report(report).startswith(b"%PDF-")
