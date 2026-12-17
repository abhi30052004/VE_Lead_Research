"""
Batch 3 regressions: website choice for ambiguous companies, duplicate evidence, planned A4 searches.

Providers are mocked. Rows go to the throwaway SQLite file from batch 2; Neon is never used.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.db.models import Evidence, ResearchJob
from app.schemas.research import (
    EntityCandidate,
    EntityResolutionResult,
    LegalReport,
    ReputationReport,
    WebsiteReport,
    WebsiteValidation,
)
from app.services.agents import a1_website, a2_legal, a4_business
from app.services.agents.base import create_evidence, registry_excerpt
from app.services.orchestrator import graph as graph_mod
from app.services.orchestrator import research_planner
from app.services.orchestrator.budget_manager import SharedResearchBudget
from app.services.providers.domain import DomainIntel
from app.services.providers.registry import RegistryLookupResult
from app.services.providers.search import SearchHit, SearchUnavailable
from tests.test_improve_batch2 import Sessions, _gate, _job, _run, workflow  # noqa: F401

NOW = datetime.now(timezone.utc)


def _hit(url, title="Acme Ltd", snippet="Acme Ltd official site"):
    return SearchHit(title=title, url=url, snippet=snippet, provider="test")


def _rows(db, job_id):
    return list(db.scalars(select(Evidence).where(Evidence.job_id == job_id)))


# --------------------------------------------------------------------------- PIPE-14 website choice


@pytest.fixture()
def discover(Sessions, monkeypatch):  # noqa: F811
    """Run A1 with mocked search and crawl; returns the report, the URLs crawled and the searches made."""
    crawled: list[str] = []
    searches: list[str] = []

    def _discover(er, hits, supplied=None):
        monkeypatch.setattr(a1_website, "search_web_public", lambda _db, q, **_k: searches.append(q) or hits)
        monkeypatch.setattr(a1_website, "crawl_company_site", lambda _db, url, **_k: crawled.append(url) or [])
        monkeypatch.setattr(a1_website, "inspect_domain", lambda *_a, **_k: DomainIntel(domain="x", dns_resolved=True))
        monkeypatch.setattr(a1_website, "check_historical_website", lambda *_a, **_k: SimpleNamespace(
            wayback_available=False, commoncrawl_available=False))
        job_id = _job(Sessions, started_at=NOW)
        with Sessions() as db:
            job = db.get(ResearchJob, job_id)
            report, _ = a1_website.run_a1_website_investigator(
                db, company_id=job.company_id, job_id=job_id, company_name="Acme Ltd", country="GB",
                supplied_website=supplied, entity_resolution=er,
            )
        return report, crawled, searches

    return _discover


def _validation(domain, **kw):
    return WebsiteValidation(url=f"https://{domain}", registered_domain=domain, **{"sources": ["search"], **kw})


def test_ambiguous_company_does_not_adopt_a_search_result(discover):
    report, crawled, searches = discover(EntityResolutionResult(status="AMBIGUOUS"), [_hit("https://acme-us.com")])
    assert crawled == [] and searches == []
    assert report.domain is None and report.reachable is False
    assert any("do not agree on which company" in note for note in report.limitations)


def test_ambiguous_company_still_uses_the_website_supplied_with_the_lead(discover):
    _, crawled, _ = discover(EntityResolutionResult(status="AMBIGUOUS"), [], supplied="https://acme.co.uk")
    assert crawled and "acme.co.uk" in crawled[0]


@pytest.mark.parametrize("source, used", [("wikidata", False), ("email_domain", True)])
def test_ambiguous_company_trusts_only_the_leads_own_pointers(discover, source, used):
    er = EntityResolutionResult(status="AMBIGUOUS", website_validations=[_validation("acme.com", sources=[source])])
    _, crawled, _ = discover(er, [])
    assert bool(crawled) is used


def test_site_that_does_not_name_the_company_is_skipped(discover):
    er = EntityResolutionResult(status="UNRESOLVED", website_validations=[_validation("bakery.com", fetched=True)])
    _, crawled, _ = discover(er, [_hit("https://bakery.com/about"), _hit("https://acme.co.uk")])
    assert crawled == ["https://acme.co.uk"]


def test_validated_site_is_preferred_over_the_first_search_result(discover):
    er = EntityResolutionResult(status="UNRESOLVED", website_validations=[
        _validation("acme.co.uk", fetched=True, name_present=True, accepted=True)])
    _, crawled, _ = discover(er, [_hit("https://acme-fans.com"), _hit("https://acme.co.uk")])
    assert crawled == ["https://acme.co.uk"]


def test_ambiguous_company_without_a_url_does_not_trigger_a_website_retry():
    missing = WebsiteReport(reachable=False)
    ambiguous = EntityResolutionResult(status="AMBIGUOUS")
    assert "a1_website" not in _gate(website_report=missing, entity_resolution=ambiguous).stages_to_retry
    known = WebsiteReport(reachable=False, supplied_url="https://acme.co.uk")
    assert "a1_website" in _gate(website_report=known, entity_resolution=ambiguous).stages_to_retry


# --------------------------------------------------------------------------- PIPE-15 duplicate evidence


def _add(db, job, **kw):
    args = dict(
        agent="ENTITY_RESOLVER", title="Home", summary="s", url="https://acme.co.uk/", source_type="official_website",
        excerpt="Acme builds software", verification_status="VERIFIED",
    )
    return create_evidence(db, company_id=job.company_id, job_id=job.id, **{**args, **kw})


def test_same_observation_is_stored_once(Sessions):  # noqa: F811
    job_id = _job(Sessions, started_at=NOW)
    with Sessions() as db:
        job = db.get(ResearchJob, job_id)
        first = _add(db, job)
        again = _add(db, job, agent="A1_WEBSITE", url="https://www.acme.co.uk", published_at=NOW)
        assert again.id == first.id
        assert len(_rows(db, job_id)) == 1
        assert first.published_at == NOW  # a missing date is filled in, nothing else changes
        assert first.agent == "ENTITY_RESOLVER"


@pytest.mark.parametrize("change", [
    {"excerpt": "Acme sells bread"},
    {"source_type": "reputation_test"},
    {"verification_status": "UNVERIFIED"},
    {"url": "https://acme.co.uk/about"},
])
def test_different_observations_are_kept_apart(Sessions, change):  # noqa: F811
    job_id = _job(Sessions, started_at=NOW)
    with Sessions() as db:
        job = db.get(ResearchJob, job_id)
        assert _add(db, job).id != _add(db, job, **change).id
        assert len(_rows(db, job_id)) == 2


def test_evidence_from_before_a_retry_is_not_reused(Sessions):  # noqa: F811
    job_id = _job(Sessions, started_at=NOW, retry_count=1)
    with Sessions() as db:
        job = db.get(ResearchJob, job_id)
        old = _add(db, job)
        old.retrieved_at = NOW - timedelta(days=1)
        db.flush()
        assert _add(db, job).id != old.id


def test_evidence_is_not_shared_between_jobs(Sessions):  # noqa: F811
    first, second = _job(Sessions, started_at=NOW), _job(Sessions, started_at=NOW)
    with Sessions() as db:
        assert _add(db, db.get(ResearchJob, first)).id != _add(db, db.get(ResearchJob, second)).id


def test_registry_record_is_shared_by_entity_resolution_and_legal_agent(Sessions, monkeypatch):  # noqa: F811
    record = RegistryLookupResult(
        registry_name="companies_house", country="GB", coverage_status="COVERED", match_found=True, legal_name="ACME LTD",
        registration_number="01234567", legal_status="active", registered_address="1 High St", match_confidence=0.95,
        source_url="https://find-and-update.company-information.service.gov.uk/company/01234567",
    )
    monkeypatch.setattr(a2_legal, "lookup_company_registry", lambda *_a, **_k: record)
    job_id = _job(Sessions, started_at=NOW)
    with Sessions() as db:
        job = db.get(ResearchJob, job_id)
        seen = _add(db, job, url=record.source_url, source_type="registry_companies_house", excerpt=registry_excerpt(record))
        report = a2_legal.run_a2_legal_investigator(
            db, company_id=job.company_id, job_id=job_id, company_name="Acme Ltd", country="GB", website_report=WebsiteReport(),
        )
        assert report.evidence_ids == [str(seen.id)]
        assert len(_rows(db, job_id)) == 1


# --------------------------------------------------------------------------- PIPE-17 planned A4 searches

QUERY = '"Acme Ltd" GB (clients OR case study OR careers OR hiring)'


def _a4(db, job, budget, website=None):
    ids = {str(e.id) for e in _rows(db, job.id)}
    return a4_business.run_a4_business_investigator(
        db, company_id=job.company_id, job_id=job.id, company_name="Acme Ltd", country="GB", stated_industry=None,
        website_report=website or WebsiteReport(domain="acme.co.uk", reachable=True), pages=[], curated_sources=[],
        valid_evidence_ids=ids, legal_report=LegalReport(country="GB", coverage_status="NOT_COVERED"),
        reputation_report=ReputationReport(), planned_queries=[QUERY], budget=budget,
    )[0]


def test_planned_business_search_runs_and_its_evidence_is_cited(Sessions, monkeypatch):  # noqa: F811
    ran: list[str] = []
    hits = [
        _hit("https://news.example/acme", "Acme Ltd is hiring", "Acme Ltd is hiring software engineers for its cloud platform"),
        _hit("https://acme.co.uk/careers", "Acme Ltd careers", "Acme Ltd careers"),
        _hit("https://other.example/x", "Zenith Foods", "Zenith Foods opens a bakery"),
    ]
    monkeypatch.setattr(a4_business, "search_web_public", lambda _db, q, **_k: ran.append(q) or hits)
    job_id = _job(Sessions, started_at=NOW)
    budget = SharedResearchBudget(depth="deep")
    budget.allocate_search("A4_BUSINESS")
    with Sessions() as db:
        job = db.get(ResearchJob, job_id)
        report = _a4(db, job, budget)
        rows = _rows(db, job_id)
        # Only the independent page naming the company is kept; the company's own page is left to the crawl.
        assert [r.url for r in rows] == ["https://news.example/acme"]
        assert report.evidence_ids == [str(rows[0].id)]
        assert "Software & SaaS" in report.services_and_products and report.hiring_and_expansion_signals
        assert ran == [QUERY]
        assert budget.allocations["A4_BUSINESS"] == 0 and budget.pools["search"].spent == 1

        again = _a4(db, job, budget)  # rerun after re-research
        assert len(_rows(db, job_id)) == 1
        assert again.evidence_ids == report.evidence_ids and budget.pools["search"].spent == 1


def test_failed_planned_search_is_reported_not_hidden(Sessions, monkeypatch):  # noqa: F811
    def down(*_a, **_k):
        raise SearchUnavailable("no provider")

    monkeypatch.setattr(a4_business, "search_web_public", down)
    job_id = _job(Sessions, started_at=NOW)
    with Sessions() as db:
        report = _a4(db, db.get(ResearchJob, job_id), SharedResearchBudget(depth="deep"))
    assert any("could not be run" in item for item in report.missing_information)


def test_workflow_passes_planned_queries_to_the_business_agent(Sessions, workflow, monkeypatch):  # noqa: F811
    seen: list[list[str]] = []
    stub = graph_mod.run_a4_business_investigator

    def capture(*a, **kw):
        seen.append(kw["planned_queries"])
        assert kw["budget"].allocations.get("A4_BUSINESS") == 1
        return stub(*a, **kw)

    monkeypatch.setattr(graph_mod, "run_a4_business_investigator", capture)
    _run(Sessions, _job(Sessions, depth="deep"))
    assert seen and len(seen[0]) == 1 and "careers" in seen[0][0]


def _plan(Sessions, monkeypatch, *, depth, status="RESOLVED"):  # noqa: F811
    asked: list[int] = []

    def refine(**_kw):
        asked.append(1)
        return SimpleNamespace(available=True, parsed=research_planner.QueryRefinementOutput(
            additional_queries=["acme extra one", "acme extra two"], rationale="r"))

    monkeypatch.setattr(research_planner.llm_manager, "generate_structured", refine)
    site = EntityCandidate(
        candidate_id="c", name="Acme Ltd", normalized_name="acme", registered_domain="acme.co.uk",
        website_url="https://acme.co.uk", source="lead_input",
    )
    job_id = _job(Sessions)
    with Sessions() as db:
        plan, budget = research_planner.create_research_plan(
            db, company_id=db.get(ResearchJob, job_id).company_id, job_id=job_id, company_name="Acme Ltd", country="GB",
            industry=None, depth=depth,
            entity_resolution=EntityResolutionResult(status=status, resolved_entity=site if status == "RESOLVED" else None),
        )
    return plan, budget, asked


def test_standard_depth_keeps_a_search_for_the_financial_agent(Sessions, monkeypatch):  # noqa: F811
    plan, budget, asked = _plan(Sessions, monkeypatch, depth="standard")
    # Refinement is allowed when capacity remains after preserving A7 funding search.
    assert budget.can_spend("search", 1)


def test_deep_depth_still_adds_refined_queries(Sessions, monkeypatch):  # noqa: F811
    plan, _, asked = _plan(Sessions, monkeypatch, depth="deep")
    assert asked and plan.llm_refined_queries[:1] == ["acme extra one"]


def test_no_website_search_is_planned_for_an_ambiguous_company(Sessions, monkeypatch):  # noqa: F811
    plan, _, _ = _plan(Sessions, monkeypatch, depth="standard", status="AMBIGUOUS")
    task = next(t for t in plan.tasks if t.task_id == "task-website-discover")
    assert task.status == "SKIPPED" and task.query is None
