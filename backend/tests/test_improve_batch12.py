"""Batch 12: a third-party homepage is dropped before claims, risk and scores, not only when the report is built."""
from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.schemas.research import BusinessActivityReport, LegalReport, OpportunityReport, RiskReport, WebsiteReport
from app.services.agents import a3_reputation, a4_business, a7_financial, a8_regulatory
from app.services.orchestrator import quality_gate
from app.services.pipeline.curator import collect_and_curate_job_evidence, is_third_party_homepage
from app.services.pipeline.scoring import compute_deterministic_scores
from app.services.providers.search import SearchHit
from tests.test_a3_a4_phase6b import _StubSession
from tests.test_improve_batch7 import _evidence

NAME, DOMAIN = "Acme Ltd", "acme.com"
HOMEPAGES = [
    SearchHit(title="Acme Ltd reviews and complaints", url="https://www.glassdoor.com/", snippet="Acme Ltd acme.com raised funding", provider="tavily"),
    SearchHit(title="Acme Ltd | LinkedIn", url="https://www.linkedin.com/", snippet="Acme Ltd acme.com 500 employees", provider="tavily"),
    SearchHit(title="Acme Ltd warning", url="https://www.fca.org.uk/", snippet="Acme Ltd acme.com enforcement warning", provider="tavily"),
]
REVIEW = SearchHit(title="Acme Ltd reviews", url="https://www.trustpilot.com/review/acme.com", snippet="Acme Ltd acme.com customer reviews", provider="tavily")


def _website(**over):
    return WebsiteReport(**{"domain": DOMAIN, "reachable": True, "http_status": 200, **over})


def _reputation(monkeypatch, hits, website=None):
    monkeypatch.setattr(a3_reputation, "search_web_public", lambda *_a, **_k: list(hits))
    db = _StubSession()
    report, returned = a3_reputation.run_a3_reputation_investigator(
        db, company_id=uuid4(), job_id=uuid4(), company_name=NAME, country="GB", website_report=website or _website())
    return report, returned, [row for row in db.added if hasattr(row, "source_type")]


def _scores(reputation, rows):
    draft = compute_deterministic_scores(
        lead_email="", website_report=_website(), legal_report=LegalReport(country="GB", coverage_status="NOT_COVERED"),
        reputation_report=reputation, business_report=BusinessActivityReport(), risk_report=RiskReport(),
        opportunity_report=OpportunityReport(), conflicts=[], total_evidence_count=len(rows), evidence_items=rows)
    return (draft.identity_confidence, draft.credibility, draft.risk, draft.opportunity, draft.research_coverage)


@pytest.mark.parametrize(("url", "own", "expected"), [
    ("https://www.acme.com/", "acme.com", False), ("https://uk.acme.com/", "www.acme.com", False),
    ("https://notacme.com/", "acme.com", True), ("https://www.glassdoor.com/", None, True),
    ("https://www.glassdoor.com/acme", "acme.com", False),
])
def test_only_homepages_outside_the_companys_own_site_are_third_party(url, own, expected):
    assert is_third_party_homepage(url, own) is expected


def test_homepages_do_not_change_any_score(monkeypatch):
    plain, _, plain_rows = _reputation(monkeypatch, [REVIEW])
    mixed, returned, mixed_rows = _reputation(monkeypatch, [*HOMEPAGES, REVIEW])
    assert [row.url for row in mixed_rows] == [row.url for row in plain_rows] == [REVIEW.url]
    assert {hit.url for hit in returned} == {REVIEW.url}  # these feed the curator, which would open them
    assert not mixed.profiles and not mixed.complaints_or_news and not mixed.employee_presence_signals
    assert _scores(mixed, mixed_rows) == _scores(plain, plain_rows)


def test_a_bare_platform_link_on_the_website_is_not_a_profile_but_the_exact_one_is(monkeypatch):
    site = _website(social_links={"facebook": "https://www.facebook.com/", "linkedin": "https://www.linkedin.com/company/acme"},
                    json_ld_org={"sameAs": ["https://www.facebook.com/acme"]})
    report, _, _ = _reputation(monkeypatch, [], site)
    assert {profile.url for profile in report.profiles} == {"https://www.linkedin.com/company/acme", "https://www.facebook.com/acme"}


@pytest.mark.parametrize("stage", ["a4", "a7", "a8", "follow_up"])
def test_every_other_search_stage_drops_homepages(monkeypatch, stage):
    module = {"a4": a4_business, "a7": a7_financial, "a8": a8_regulatory, "follow_up": quality_gate}[stage]
    exact = SearchHit(title="Acme Ltd raised funding", url="https://news.example/acme-raises", snippet="Acme Ltd acme.com raised funding", provider="tavily")
    saved = []
    monkeypatch.setattr(module, "search_web_public", lambda *_a, **_k: [*HOMEPAGES, exact])
    monkeypatch.setattr(module, "create_evidence", lambda _db, **kw: saved.append(kw["url"]) or SimpleNamespace(id=uuid4(), **kw))
    ids = {"company_id": uuid4(), "job_id": uuid4()}
    legal, db = LegalReport(country="GB", coverage_status="NOT_COVERED"), _StubSession()
    db.commit = lambda: None
    if stage == "a4":
        budget = SimpleNamespace(acquire_search=lambda *_a, **_k: True)
        a4_business._run_planned_searches(db, **ids, company_name=NAME, official_domain=DOMAIN, queries=["q"], budget=budget, known_urls=set())
    elif stage == "a7":
        a7_financial.run_a7_financial_investigator(db, **ids, company_name=NAME, country="GB", website_report=_website(), legal_report=legal,
                                                   reputation_report=a3_reputation.ReputationReport(), business_report=BusinessActivityReport())
    elif stage == "a8":
        article = {"url": "https://www.reuters.com/", "title": "Acme Ltd acme.com news", "domain": "reuters.com"}
        monkeypatch.setattr(a8_regulatory, "_query_gdelt_doc", lambda *_a, **_k: ([article], True))
        a8_regulatory.run_a8_regulatory_investigator(db, **ids, company_name=NAME, country="GB", website_report=_website(), legal_report=legal)
    else:
        gate = SimpleNamespace(stages_to_retry=[], reformulated_queries=["q"], missing_critical_claims=[])
        quality_gate.run_targeted_re_research(db, **ids, company_name=NAME, country="GB", supplied_website=None, website_report=_website(),
                                              quality_gate=gate, re_research_round=0, tried_queries=set(), depth="standard",
                                              legal_report=legal, reputation_report=a3_reputation.ReputationReport())
    assert saved == [exact.url]


def test_rejected_website_candidates_do_not_support_claims_but_registry_matches_do():
    candidate = _evidence(uuid4(), "https://acme-other.example/", "search_tavily", NAME, NAME)
    registry = _evidence(uuid4(), "https://orgbook.gov.bc.ca/", "registry_ca_orgbook", NAME, f"Legal name: {NAME}")
    own = _evidence(uuid4(), "https://acme.com/", "search_tavily", NAME, "Acme Ltd official site")
    bundle = collect_and_curate_job_evidence(company_name=NAME, official_domain=DOMAIN, evidence_rows=[candidate, registry, own])
    assert bundle.excluded_irrelevant_ids == [str(candidate.id)]
    assert candidate.entity_relevance_score == 0.0
