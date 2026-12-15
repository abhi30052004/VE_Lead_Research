"""Batch 9: each row in Research Sources & Evidence names its method and links to the exact evidence it produced."""
from __future__ import annotations

from app.schemas.reports import CompanyReport
from app.services.pipeline.reports import render_markdown_report
from app.services.pipeline.source_activity import classify_failure, link_sources, summarise_attempts
from app.services.providers.crawl import CrawledPage, _failure_text
from tests.test_improve_batch7 import _log, _report

MISSING = {"success": False, "error": "HTTP 404 page not found"}


def _rows(report):
    return {row.key: row for row in report.source_activity}


def test_rows_link_to_the_exact_evidence_they_produced():
    report, _, _ = _report([_log("http_crawler", "crawl"), _log("companies_house", "registry_lookup"), _log("gdelt", "news", success=False, error="ReadTimeout")])
    rows, urls = _rows(report), {source.reference: source.url for source in report.sources}
    assert {urls[ref] for ref in rows["website"].references} == {"https://acme.com/", "https://acme.com/contact"}
    assert [urls[ref] for ref in rows["companies_house"].references] == ["https://example.gov/acme"]
    assert rows["gdelt"].references == [] and rows["gdelt"].status == "FAILED"


def test_linked_platforms_get_their_own_row_and_are_never_called_successful():
    report, _, _ = _report([_log("tavily", "search")])
    rows = _rows(report)
    assert (rows["trustpilot"].status, rows["glassdoor"].status) == ("LINK_ONLY", "LINK_ONLY")
    assert "not read automatically" in rows["glassdoor"].reason
    assert len(rows["glassdoor"].references) == 1
    assert set(rows["tavily"].references) == {*rows["trustpilot"].references, *rows["glassdoor"].references}


def test_platform_rows_are_not_invented_when_nothing_was_recorded():
    report, _, _ = _report()
    assert report.source_activity == [] and report.source_summary is None


def test_crawlers_are_one_source_and_list_their_methods():
    row, = summarise_attempts([_log("http_crawler", "crawl"), _log("crawl4ai", "crawl")], [])
    assert (row.source, row.method, row.attempts) == ("Official website", "HTML extraction + Crawl4AI", 2)


def test_missing_guessed_pages_do_not_make_the_website_partial():
    row, = summarise_attempts([_log("http_crawler", "crawl"), _log("http_crawler", "crawl", **MISSING)], [])
    assert (row.status, row.reason, row.succeeded, row.attempts) == ("SUCCESS", None, 1, 2)
    only_missing, = summarise_attempts([_log("http_crawler", "crawl", **MISSING)], [])
    assert only_missing.status == "NOT_FOUND"


def test_linking_twice_gives_the_same_references_and_exports_show_the_rows():
    report, _, _ = _report([_log("http_crawler", "crawl")])
    recorded = [row for row in report.source_activity if row.attempts]
    assert link_sources(recorded, report.sources) == report.source_activity
    assert "| Glassdoor | Reputation | Link only |" in render_markdown_report(report)
    assert CompanyReport.model_validate_json(report.model_dump_json()).source_activity == report.source_activity


def test_blocked_website_is_reported_as_restricted_not_failed():
    page = CrawledPage(url="https://acme.com", final_url="https://acme.com", status_code=403, title="", text="Access denied", page_status="BLOCKED")
    assert classify_failure(_failure_text(page))[0] == "RESTRICTED"
    page.status_code = 500
    page.page_status = "INACCESSIBLE"
    assert classify_failure(_failure_text(page))[0] == "FAILED"
