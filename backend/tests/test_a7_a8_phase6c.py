from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest

from app.core.config import get_settings
from app.db.models import Company, Evidence, ResearchJob, Scorecard, TriageDecision
from app.schemas.reports import CompanyReport
from app.schemas.research import (
    BusinessActivityReport,
    FinancialReport,
    LegalReport,
    ReputationReport,
    WebsiteReport,
)
from app.services.agents.a7_financial import run_a7_financial_investigator
from app.services.agents.a8_regulatory import run_a8_regulatory_investigator
from app.services.orchestrator.budget_manager import SharedResearchBudget
from app.services.orchestrator.graph import _build_langgraph
from app.services.pipeline import report_content
from app.services.providers.manager import PROVIDER_REGISTRY, provider_manager
from app.services.providers.search import SearchHit, SearchUnavailable


class _StubSession:
    """In-memory SQLAlchemy Session stand-in for offline unit tests (no local DB/SQLite)."""

    def __init__(self) -> None:
        self.added: list[object] = []

    def add(self, obj: object) -> None:
        if getattr(obj, "id", None) is None:
            setattr(obj, "id", uuid.uuid4())
        self.added.append(obj)

    def flush(self) -> None:
        pass

    def scalar(self, *_args, **_kwargs) -> None:
        return None

    def scalars(self, *_args, **_kwargs) -> SimpleNamespace:
        return SimpleNamespace(all=lambda: [])


def test_a7_unavailable_financial_data_and_labeled_size_estimate(monkeypatch: pytest.MonkeyPatch) -> None:
    provider_manager.reset_runtime_guards()
    stub = _StubSession()
    monkeypatch.setattr(provider_manager, "get_cached", lambda *_a, **_kw: None)
    monkeypatch.setattr(provider_manager, "put_cached", lambda *_a, **_kw: None)
    monkeypatch.setattr(provider_manager, "finalize_reservation", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        "app.services.agents.a7_financial.search_web_public",
        lambda *_a, **_kw: (_ for _ in ()).throw(SearchUnavailable("Search disabled")),
    )

    rep, prov, _model, _tok = run_a7_financial_investigator(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Private Boutique Labs LLC",
        country="US",
        website_report=WebsiteReport(domain="privateboutique.example", reachable=True, domain_age_days=800),
        legal_report=LegalReport(country="US", coverage_status="COVERED", match_found=False),
        reputation_report=ReputationReport(employee_presence_signals=["45 employees (public snippet)"]),
        business_report=BusinessActivityReport(hiring_and_expansion_signals=["Careers page active"]),
        budget=SharedResearchBudget(depth="quick"),
    )
    assert prov == "disabled"
    assert rep.disclosure_status == "NOT_AVAILABLE"
    assert rep.reported_revenue is None
    assert rep.reported_employee_count is None  # Never fabricates exact employee count from snippet
    assert rep.estimated_company_size_range is not None
    assert rep.estimated_company_size_range.startswith("Estimate:")
    assert rep.business_maturity == "Developing"
    assert rep.missing_information


def test_a7_sec_edgar_companyfacts_extraction_and_llm_numeric_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    provider_manager.reset_runtime_guards()
    stub = _StubSession()
    monkeypatch.setattr(provider_manager, "get_cached", lambda *_a, **_kw: None)
    monkeypatch.setattr(provider_manager, "put_cached", lambda *_a, **_kw: None)
    monkeypatch.setattr(provider_manager, "finalize_reservation", lambda *_a, **_kw: None)
    monkeypatch.setattr("app.services.agents.a7_financial.search_web_public", lambda *_a, **_kw: [])

    monkeypatch.setenv("SEC_EDGAR_USER_AGENT", "Test Research contact@unit-test.invalid")
    get_settings.cache_clear()
    monkeypatch.setattr(provider_manager, "reserve_quota", lambda *a, **k: object())
    orig_client = httpx.Client

    def _sec_facts_transport(request: httpx.Request) -> httpx.Response:
        if "data.sec.gov/api/xbrl/companyfacts" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "entityName": "Northbridge Public Corp",
                    "cik": 1234567,
                    "facts": {
                        "us-gaap": {
                            "Revenues": {
                                "units": {
                                    "USD": [
                                        {"val": 125000000, "start": "2024-01-01", "fy": 2024, "fp": "FY", "form": "10-K", "end": "2024-12-31"}
                                    ]
                                }
                            }
                        },
                        "dei": {
                            "EntityNumberOfEmployees": {
                                "units": {"pure": [{"val": 420, "end": "2024-12-31"}]}
                            }
                        },
                    },
                },
                request=request,
            )
        return httpx.Response(404, request=request)

    monkeypatch.setattr(
        "app.services.agents.a7_financial.httpx.Client",
        lambda *a, **kw: orig_client(transport=httpx.MockTransport(_sec_facts_transport)),
    )
    # Mock LLM trying to inflate revenue/headcount -> deterministic lock keeps audited SEC numbers!
    monkeypatch.setattr(
        "app.services.agents.a7_financial.llm_manager.generate_structured",
        lambda **kw: SimpleNamespace(
            available=True,
            provider="ollama",
            model="llama3.2:3b",
            tokens_used=90,
            parsed=FinancialReport(
                disclosure_status="AVAILABLE",
                reported_revenue=999999999.0,
                reported_employee_count=9999,
                business_maturity="Public / SEC-Reporting",
                evidence_ids=kw["context_payload"]["available_evidence_ids"],
            ),
        ),
    )

    rep, prov, _model, _tok = run_a7_financial_investigator(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Northbridge Public Corp",
        country="US",
        website_report=WebsiteReport(domain="northbridge.example", reachable=True, domain_age_days=2000),
        legal_report=LegalReport(
            country="US",
            coverage_status="COVERED",
            registry_used="sec_edgar",
            match_found=True,
            registration_number="CIK-0001234567",
            legal_name="Northbridge Public Corp",
        ),
        reputation_report=ReputationReport(),
        business_report=BusinessActivityReport(),
        budget=SharedResearchBudget(depth="standard"),
    )
    assert prov == "ollama"
    assert rep.disclosure_status == "AVAILABLE"
    assert rep.reported_revenue == 125000000.0
    assert rep.currency == "USD"
    assert rep.reported_employee_count == 420
    assert rep.reporting_period == "2024-12-31"
    assert rep.business_maturity == "Public / SEC-Reporting"
    assert rep.evidence_ids


def test_a8_gdelt_stale_news_same_name_filter_and_regulatory_classification(monkeypatch: pytest.MonkeyPatch) -> None:
    provider_manager.reset_runtime_guards()
    assert "gdelt" in PROVIDER_REGISTRY
    stub = _StubSession()
    monkeypatch.setattr(provider_manager, "get_cached", lambda *_a, **_kw: None)
    monkeypatch.setattr(provider_manager, "put_cached", lambda *_a, **_kw: None)
    monkeypatch.setattr(provider_manager, "reserve_quota", lambda *_a, **_kw: {"id": "r1"})
    monkeypatch.setattr(provider_manager, "finalize_reservation", lambda *_a, **_kw: None)

    orig_client = httpx.Client

    def _gdelt_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "articles": [
                    # 1. Stale news from 2019 about our UK company
                    {
                        "url": "https://reuters.com/article/silverline-uk-launch",
                        "title": "Silverline Cloud expands UK engineering hub in London",
                        "domain": "reuters.com",
                        "seendate": "20190315T100000Z",
                        "sourcecountry": "GB",
                    },
                    # 2. Same-name unrelated company in Australia -> must be filtered out!
                    {
                        "url": "https://ausnews.example/silverline-sydney-fine",
                        "title": "Silverline Cloud fined by regulator in Sydney, Australia",
                        "domain": "ausnews.example",
                        "seendate": "20261201T090000Z",
                        "sourcecountry": "AU",
                    },
                ]
            },
            request=request,
        )

    monkeypatch.setattr(
        "app.services.agents.a8_regulatory.httpx.Client",
        lambda *a, **kw: orig_client(transport=httpx.MockTransport(_gdelt_handler)),
    )

    def _mock_reg_search(_db, _q, **_kw):
        return [
            # Unsupported allegation from blog/forum -> ALLEGATION (not FINAL_DECISION)
            SearchHit(
                title="Silverline Cloud customer lawsuit complaint in London",
                url="https://blog.example/silverline-complaint",
                snippet="Blog post describes an unverified customer complaint against Silverline Cloud (silverline.example).",
                provider="tavily",
                published_at="2026-11-01",
            ),
            # Resolved matter -> RESOLVED_MATTER
            SearchHit(
                title="Silverline Cloud settled prior commercial dispute",
                url="https://news.example/silverline-settled",
                snippet="Silverline Cloud (silverline.example) resolved and settled the 2024 dispute.",
                provider="tavily",
                published_at="2026-10-15",
            ),
            # Official FCA warning notice -> FINAL_DECISION with OFFICIAL_REGULATOR authority
            SearchHit(
                title="FCA Warning List: Unauthorised firm Silverline Cloud",
                url="https://www.fca.org.uk/consumers/warning-list-unauthorised-firms/silverline",
                snippet="FCA warning list notice for Silverline Cloud operating via silverline.example in London.",
                provider="fca",
                published_at="2026-12-10",
            ),
        ]

    monkeypatch.setattr("app.services.agents.a8_regulatory.search_web_public", _mock_reg_search)
    monkeypatch.setattr("app.services.agents.a8_regulatory.fetch_page", lambda *a, **k: SimpleNamespace(
        status_code=200, page_status="ACCESSIBLE", title="FCA warning Silverline Cloud", text="FCA warning list: Silverline Cloud is an unauthorised firm in the UK.", final_url="https://www.fca.org.uk/news/warnings/silverline-cloud"))
    rep, prov, _m, _t = run_a8_regulatory_investigator(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Silverline Cloud",
        country="GB",
        website_report=WebsiteReport(domain="silverline.example", reachable=True),
        legal_report=LegalReport(country="GB", coverage_status="COVERED"),
        budget=SharedResearchBudget(depth="standard"),
    )
    assert prov == "disabled"
    assert rep.gdelt_available is True
    # Australian same-name namesake excluded completely
    assert all("ausnews.example" not in it.source_url for it in rep.items)
    # Stale 2019 article marked is_stale=True
    stale_items = [it for it in rep.items if "reuters.com" in it.source_name]
    assert len(stale_items) == 1 and stale_items[0].is_stale is True
    # Allegations, resolved matters, and official FCA warning cleanly separated
    assert any("complaint" in a.lower() for a in rep.unresolved_allegations)
    assert any("settled" in r.lower() for r in rep.resolved_matters)
    assert any("fca warning" in m.lower() for m in rep.material_regulatory_actions)
    assert any(it.source_authority == "OFFICIAL_REGULATOR" and it.category == "FINAL_DECISION" for it in rep.items)
    assert "does not prove legitimacy" in rep.absence_caveat.lower()


def test_a8_absence_of_warnings_does_not_confirm_legitimacy(monkeypatch: pytest.MonkeyPatch) -> None:
    provider_manager.reset_runtime_guards()
    stub = _StubSession()
    monkeypatch.setenv("ENABLE_GDELT_NEWS", "false")
    monkeypatch.setenv("ENABLE_GOOGLE_NEWS", "false")
    get_settings.cache_clear()
    monkeypatch.setattr("app.services.agents.a8_regulatory.search_web_public", lambda *_a, **_kw: [])
    rep, _, _, _ = run_a8_regulatory_investigator(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Quiet NewCo LLC",
        country="US",
        website_report=WebsiteReport(domain="quietnewco.example"),
        legal_report=LegalReport(country="US", coverage_status="COVERED"),
    )
    assert rep.items == []
    assert rep.verification_status == "UNVERIFIED"
    assert "does not prove legitimacy" in rep.absence_caveat.lower()
    monkeypatch.setenv("ENABLE_GDELT_NEWS", "true")
    get_settings.cache_clear()


def test_langgraph_includes_a7_a8_and_report_builder_surfaces_phase6c() -> None:
    compiled = _build_langgraph(attempt_no=1)
    edges = {(e.source, e.target) for e in compiled.get_graph().edges}
    assert ("a4_business", "a7_a8") in edges
    assert ("a7_a8", "cross_verifier") in edges

    now = datetime.now(timezone.utc)
    company = Company(id=uuid.uuid4(), name="Northbridge Corp", domain="northbridge.example", country="US")
    job = ResearchJob(id=uuid.uuid4(), status="COMPLETED", created_at=now, completed_at=now)
    sec_ev = Evidence(
        id=uuid.uuid4(),
        title="SEC EDGAR Filing FY2024",
        url="https://www.sec.gov/edgar/browse/?CIK=1234567",
        source_type="financial_sec_edgar",
        excerpt="Northbridge Corp revenue USD 125,000,000",
        confidence=0.92,
        retrieved_at=now,
        verification_status="VERIFIED",
    )
    fca_ev = Evidence(
        id=uuid.uuid4(),
        title="FCA Warning Notice",
        url="https://www.fca.org.uk/consumers/warning-list-unauthorised-firms/northbridge",
        source_type="regulatory_official",
        excerpt="Warning notice referencing Northbridge Corp northbridge.example",
        confidence=0.88,
        retrieved_at=now,
        verification_status="VERIFIED",
    )
    job.partial_results = {
        "a1_website": {"reachable": True, "evidence_ids": []},
        "a2_legal": {"country": "US", "coverage_status": "COVERED"},
        "a7_financial": {
            "disclosure_status": "AVAILABLE",
            "revenue_display": "USD 125,000,000",
            "reporting_period": "FY2024",
            "business_maturity": "Public / SEC-Reporting",
            "evidence_ids": [str(sec_ev.id)],
        },
        "a8_regulatory": {
            "items": [],
            "material_regulatory_actions": ["FCA Warning Notice referencing Northbridge Corp"],
            "evidence_ids": [str(fca_ev.id)],
        },
    }
    report = report_content.build_company_report(
        company=company,
        job=job,
        scorecard=Scorecard(identity_confidence=80, credibility=75, risk=40, opportunity=55, research_coverage=80, missing_information=[]),
        triage=TriageDecision(tier="MEDIUM", action="REVIEW", insufficient_data=False, is_override=False, rule_fired="R3"),
        evidence_items=[sec_ev, fca_ev],
        conflicts=[],
        risk_flags=[],
    )
    assert isinstance(report, CompanyReport)
    assert report.financial_intelligence is not None
    assert report.financial_intelligence["revenue_display"] == "USD 125,000,000"
    assert report.regulatory_news_intelligence is not None
    assert report.regulatory_news_intelligence["material_regulatory_actions"]
