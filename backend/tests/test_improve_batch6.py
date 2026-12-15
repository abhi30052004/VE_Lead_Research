"""Batch 6: third-party pages are never adopted as a company's official website."""
from __future__ import annotations

import pytest

from app.services.agents.a1_website import THIRD_PARTY_PROFILE_HOSTS, _is_official_candidate
from app.services.orchestrator.entity_resolver import _is_official_search_host


@pytest.mark.parametrize(
    "url",
    [
        "https://www.trustpilot.com/review/acme.com",
        "https://uk.trustpilot.com/review/acme.com",
        "https://www.bbb.org/us/ca/profile/acme",
        "https://www.g2.com/products/acme",
        "https://www.capterra.com/p/1/acme",
        "https://clutch.co/profile/acme",
        "https://www.goodfirms.co/company/acme",
    ],
)
def test_review_pages_are_not_official_websites(url):
    assert _is_official_candidate(url) is False


def test_both_website_checks_refuse_every_shared_host():
    for host in THIRD_PARTY_PROFILE_HOSTS:
        assert _is_official_candidate(f"https://www.{host}/acme") is False
        assert _is_official_search_host(f"https://www.{host}/acme") is False


def test_real_company_sites_are_still_accepted():
    for url in ("https://www.acme.com", "https://trustpilot-reviews.example.com", "https://netflix.com", "https://mybbb.org"):
        assert _is_official_candidate(url) is True
        assert _is_official_search_host(url) is True


def test_lead_supplied_government_site_is_not_refused_by_the_resolver():
    # Registries are refused as search guesses only.
    assert _is_official_candidate("https://www.leeds.gov.uk") is False
    assert _is_official_search_host("https://www.leeds.gov.uk") is True
