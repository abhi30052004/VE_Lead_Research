"""Batch 11: homepages are not evidence, missing record links are stated, and only real attempts are counted."""
from __future__ import annotations

from uuid import uuid4

import pytest

from app.db.models import Company
from app.services.pipeline.curator import is_generic_url
from app.services.pipeline.report_content import _source_list, _update_stored_sources
from app.services.pipeline.reports import render_markdown_report, render_pdf_report
from tests.test_improve_batch7 import _evidence, _log, _report

MCA = "https://www.mca.gov.in/content/mca/global/en/mca/master-data/MDS.html"


@pytest.mark.parametrize("url", [
    "https://www.glassdoor.com", "https://www.glassdoor.com/", "https://www.glassdoor.com/index.htm", "https://x.com/?utm_source=a",
    "https://www.trustpilot.com/en-gb", "https://orgbook.gov.bc.ca/", MCA,
])
def test_homepages_and_shared_pages_are_generic(url):
    assert is_generic_url(url)


@pytest.mark.parametrize("url", [
    "https://www.glassdoor.com/acme", "https://search.gleif.org/#/record/5493001KJTIIGC8Y1R12", "https://x.com/hp",
    "https://abr.business.gov.au/ABN/View?abn=1", "https://example.com/?id=7", "https://rdap.org/domain/acme.com",
])
def test_exact_records_are_not_generic(url):
    assert not is_generic_url(url)


def _sources(items, *, domain="acme.com", registry_ids=()):
    company = Company(id=uuid4(), name="Acme Ltd", domain=domain, country="IN")
    return _source_list(company, items, set(), set(registry_ids))


def test_third_party_homepage_is_rejected_but_the_companys_own_is_kept():
    own = _evidence(uuid4(), "https://acme.com/", "official_website", "Acme Ltd")
    other = _evidence(uuid4(), "https://www.glassdoor.com/", "reputation_tavily", "Acme Ltd reviews", "Acme Ltd")
    sources, index, excluded = _sources([own, other])
    assert [source.url for source in sources] == ["https://acme.com/"] and sources[0].direct_link
    assert str(other.id) not in index and excluded == 1
    assert len(_sources([own], domain=None)[0]) == 1


def test_registry_match_without_its_own_page_keeps_the_record_number_and_is_not_linked():
    record = _evidence(uuid4(), MCA, "registry_mca_india", "Acme Ltd", "Legal name: Acme Ltd | Record ID: U123 | Status: Active", "mca_india")
    source, = _sources([record], registry_ids=[str(record.id)])[0]
    assert (source.direct_link, source.record_id, source.status) == (False, "U123", "VERIFIED")
    assert _sources([record])[0] == []

    report, _, _ = _report()
    report.sources[0] = source.model_copy(update={"reference": report.sources[0].reference})
    markdown = render_markdown_report(report)
    assert "No direct record link · Record U123" in markdown and "mca.gov.in" not in markdown
    assert "2026-12-01 00:00 UTC" in markdown
    assert render_pdf_report(report).startswith(b"%PDF-")


def test_reports_saved_earlier_get_the_same_link_rules_and_totals():
    report, _, _ = _report([_log("tavily", "search")])
    findings = [section.model_copy(deep=True) for section in report.sections]
    for row in report.source_activity:
        if row.key == "glassdoor":
            row.status = "RESTRICTED"
    employer = next(source for source in report.sources if "glassdoor" in source.url)
    employer.url = "https://www.glassdoor.com/"
    _update_stored_sources(report)
    assert not employer.direct_link
    assert all(source.direct_link for source in report.sources if source is not employer)
    assert {row.status for row in report.source_activity if not row.attempts} == {"LINK_ONLY"}
    assert (report.source_summary.attempted, report.source_summary.restricted) == (1, 0)
    assert report.sections == findings
