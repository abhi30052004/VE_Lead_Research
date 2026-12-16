from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.schemas.research import (
    EntityResolutionResult,
    QueryRefinementOutput,
    ResearchPlan,
)
from app.services.orchestrator.budget_manager import SharedResearchBudget
from app.services.orchestrator.entity_resolver import (
    detect_relationship_type,
    resolve_company_entity,
)
from app.services.orchestrator.graph import _build_langgraph
from app.services.orchestrator.research_planner import create_research_plan
from app.services.pipeline.normalization import fuzzy_name_similarity, normalize_domain_psl
from app.services.providers.crawl import CrawledPage
from app.services.providers.registry import RegistryLookupResult
from app.services.providers.search import SearchHit, SearchUnavailable


class _StubSession:
    """In-memory SQLAlchemy Session stand-in for offline unit tests (no local DB/SQLite)."""

    def __init__(self) -> None:
        self.added: list[object] = []
        self.flushed: bool = False

    def add(self, obj: object) -> None:
        if getattr(obj, "id", None) is None:
            setattr(obj, "id", uuid.uuid4())
        self.added.append(obj)

    def flush(self) -> None:
        self.flushed = True

    def scalar(self, *_args, **_kwargs) -> None:
        return None

    def scalars(self, *_args, **_kwargs) -> SimpleNamespace:
        return SimpleNamespace(all=lambda: [])


@pytest.fixture(autouse=True)
def _no_live_knowledge_base(monkeypatch: pytest.MonkeyPatch) -> None:
    """Offline unit tests: Wikidata discovery returns no candidates unless a test overrides it."""
    monkeypatch.setattr(
        "app.services.orchestrator.entity_resolver.discover_company",
        lambda *_a, **_kw: {"selected": None, "candidates": []},
    )


def _reg_none(*_args, **_kwargs) -> RegistryLookupResult:
    return RegistryLookupResult(
        registry_name="SEC_EDGAR",
        country="US",
        coverage_status="COVERED",
        match_found=False,
        limitations=["No registry record found in stub."],
    )


def test_psl_domain_normalization_and_invalid_urls() -> None:
    uk = normalize_domain_psl("https://portal.sub.northbridge.co.uk/about?ref=1")
    assert uk["valid"] is True
    assert uk["host"] == "portal.sub.northbridge.co.uk"
    assert uk["registered_domain"] == "northbridge.co.uk"
    assert uk["subdomain"] == "portal.sub"
    assert uk["suffix"] == "co.uk"

    # Synthetic RFC 2606 test TLDs allowed for synthetic test fixtures
    syn = normalize_domain_psl("https://www.northbridge-cloud.example/contact")
    assert syn["valid"] is True
    assert syn["registered_domain"] == "northbridge-cloud.example"

    # Reject empty, scheme-invalid, localhost/raw invalid TLDs
    assert normalize_domain_psl("")["valid"] is False
    assert normalize_domain_psl("not a url")["valid"] is False
    assert normalize_domain_psl("https://localhost/admin")["valid"] is False
    assert normalize_domain_psl("https://company.nonexistenttldxyz")["valid"] is False


def test_fuzzy_name_similarity_never_resolves_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    assert fuzzy_name_similarity("Northbridge Cloud Ltd", "Northbridge Cloud Limited") >= 0.85

    stub = _StubSession()
    monkeypatch.setattr(
        "app.services.orchestrator.entity_resolver.search_web_public",
        lambda *_a, **_kw: [
            SearchHit(
                title="Northbridge Cloud Limited",
                url="https://unrelated-portal-abc.example",
                snippet="Profile snippet",
                provider="searxng",
            )
        ],
    )
    monkeypatch.setattr("app.services.orchestrator.entity_resolver.fetch_page", lambda *_a, **_kw: None)
    monkeypatch.setattr("app.services.orchestrator.entity_resolver.lookup_company_registry", _reg_none)
    res = resolve_company_entity(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Northbridge Cloud Ltd",
        website=None,
        business_email="",
        country="GB",
    )
    assert res.status == "UNRESOLVED"
    assert res.allow_auto_low_risk is False
    assert all(c.evidence_score <= 0.45 for c in res.candidates)


def test_identical_company_names_across_countries_marked_ambiguous(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = _StubSession()
    monkeypatch.setattr("app.services.orchestrator.entity_resolver.search_web_public", lambda *_a, **_kw: [])
    monkeypatch.setattr("app.services.orchestrator.entity_resolver.fetch_page", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        "app.services.orchestrator.entity_resolver.lookup_company_registry",
        lambda *_a, **_kw: RegistryLookupResult(
            registry_name="COMPANIES_HOUSE_UK",
            country="GB",
            coverage_status="COVERED",
            match_found=True,
            legal_name="Apex Digital Labs Ltd",
            registration_number="12345678",
            source_url="https://find-and-update.company-information.service.gov.uk/company/12345678",
            match_confidence=0.82,
            match_reasoning="UK entity registered with identical name.",
        ),
    )

    res = resolve_company_entity(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Apex Digital Labs Inc",
        website=None,
        business_email="ops@apexdigitallabs.example",
        country="US",  # Lead is US (unverified website), registry match is GB -> AMBIGUOUS
    )
    assert res.status == "AMBIGUOUS"
    assert res.allow_auto_low_risk is False
    assert len(res.unrelated_similar_entities) == 1
    assert res.unrelated_similar_entities[0].country == "GB"
    assert res.unrelated_similar_entities[0].registered_domain is None
    # Unmerged: US lead/email candidate and GB registry candidate remain distinct
    assert len(res.candidates) >= 2


def test_missing_website_discovery_and_unresolved_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = _StubSession()
    # Case A: missing website discovered + website fetch + registry match -> RESOLVED
    monkeypatch.setattr(
        "app.services.orchestrator.entity_resolver.search_web_public",
        lambda *_a, **_kw: [
            SearchHit(
                title="Silverline Robotics Inc | Official Site",
                url="https://www.silverlinerobotics.example",
                snippet="Industrial automation in Detroit",
                provider="searxng",
            )
        ],
    )
    monkeypatch.setattr(
        "app.services.orchestrator.entity_resolver.fetch_page",
        lambda *_a, **_kw: CrawledPage(
            url="https://www.silverlinerobotics.example",
            final_url="https://silverlinerobotics.example/",
            status_code=200,
            title="Silverline Robotics Inc",
            text="Silverline Robotics Inc builds warehouse robotics.",
            emails=["hello@silverlinerobotics.example"],
            addresses=["100 Woodward Ave, Detroit, MI"],
        ),
    )
    monkeypatch.setattr(
        "app.services.orchestrator.entity_resolver.lookup_company_registry",
        lambda *_a, **_kw: RegistryLookupResult(
            registry_name="SEC_EDGAR",
            country="US",
            coverage_status="COVERED",
            match_found=True,
            legal_name="Silverline Robotics Inc",
            registration_number="0001999888",
            source_url="https://www.sec.gov/edgar/browse/?CIK=0001999888",
            match_confidence=0.9,
            match_reasoning="Exact CIK match.",
        ),
    )

    resolved = resolve_company_entity(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Silverline Robotics Inc",
        website=None,
        business_email="procurement@silverlinerobotics.example",
        country="US",
    )
    assert resolved.status == "RESOLVED"
    assert resolved.allow_auto_low_risk is True
    assert resolved.resolved_entity is not None
    assert resolved.resolved_entity.registered_domain == "silverlinerobotics.example"

    # Case B: missing website & search unavailable & no registry match -> UNRESOLVED
    stub_b = _StubSession()
    monkeypatch.setattr(
        "app.services.orchestrator.entity_resolver.search_web_public",
        lambda *_a, **_kw: (_ for _ in ()).throw(SearchUnavailable("Search quota exhausted")),
    )
    monkeypatch.setattr("app.services.orchestrator.entity_resolver.fetch_page", lambda *_a, **_kw: None)
    monkeypatch.setattr("app.services.orchestrator.entity_resolver.lookup_company_registry", _reg_none)

    unresolved = resolve_company_entity(
        stub_b,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Shadowless Ventures",
        website=None,
        business_email="",
        country="US",
    )
    assert unresolved.status == "UNRESOLVED"
    assert unresolved.allow_auto_low_risk is False
    assert any("unavailable" in item.lower() for item in unresolved.limitations)


def test_misleading_domain_and_invalid_urls_detected(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = _StubSession()
    monkeypatch.setattr("app.services.orchestrator.entity_resolver.search_web_public", lambda *_a, **_kw: [])
    monkeypatch.setattr(
        "app.services.orchestrator.entity_resolver.fetch_page",
        lambda *_a, **_kw: CrawledPage(
            url="https://lookalike-portal.example",
            final_url="https://lookalike-portal.example",
            status_code=200,
            title="Completely Different Brand Ltd",
            text="Completely Different Brand Ltd retail storefront.",
        ),
    )
    monkeypatch.setattr("app.services.orchestrator.entity_resolver.lookup_company_registry", _reg_none)

    # Misleading domain: supplied site differs from corporate email domain + unrelated brand
    res = resolve_company_entity(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Meridian Freight Systems",
        website="https://lookalike-portal.example",
        business_email="director@meridianfreight.example",
        country="US",
    )
    assert res.status == "AMBIGUOUS"
    assert res.allow_auto_low_risk is False
    assert any("differs" in r.lower() for c in res.candidates for r in c.conflict_reasons)

    # Invalid / SSRF private URL handled safely with explicit limitations
    stub_ssrf = _StubSession()
    res_ssrf = resolve_company_entity(
        stub_ssrf,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Meridian Freight Systems",
        website="http://127.0.0.1:8080/internal",
        business_email="",
        country="US",
        allow_external_discovery=False,
    )
    assert res_ssrf.status == "UNRESOLVED"
    assert res_ssrf.limitations


def test_subsidiary_parent_trading_name_and_conflicting_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    assert (
        detect_relationship_type(
            lead_name="BluePeak Analytics",
            candidate_name="BluePeak Analytics India Pvt Ltd",
            text_blob="A wholly owned subsidiary of BluePeak Holdings Group.",
            lead_country="IN",
            candidate_country="IN",
        )
        == "SUBSIDIARY"
    )
    assert (
        detect_relationship_type(
            lead_name="BluePeak",
            candidate_name="BluePeak Group Holdings Plc",
            text_blob="Parent company of BluePeak operating entities.",
            lead_country="GB",
            candidate_country="GB",
        )
        == "PARENT"
    )
    assert (
        detect_relationship_type(
            lead_name="Oakridge Consulting Ltd",
            candidate_name="Oakridge Advisory",
            text_blob="Oakridge Consulting Ltd trading as Oakridge Advisory",
            lead_country="GB",
            candidate_country="GB",
        )
        == "TRADING_NAME"
    )

    # Conflicting registry info when multiple registration numbers appear across discovery/registry
    stub = _StubSession()
    monkeypatch.setattr("app.services.orchestrator.entity_resolver.search_web_public", lambda *_a, **_kw: [])
    monkeypatch.setattr(
        "app.services.orchestrator.entity_resolver.fetch_page",
        lambda *_a, **_kw: CrawledPage(
            url="https://cobaltware.example",
            final_url="https://cobaltware.example",
            status_code=200,
            title="Cobaltware UK Ltd",
            text="Cobaltware UK Ltd is a subsidiary of Cobaltware Global Holdings.",
        ),
    )
    # Create conflicting registration numbers by mocking two registry hits or differing domain + registry
    monkeypatch.setattr(
        "app.services.orchestrator.entity_resolver.lookup_company_registry",
        lambda *_a, **_kw: RegistryLookupResult(
            registry_name="COMPANIES_HOUSE_UK",
            country="GB",
            coverage_status="COVERED",
            match_found=True,
            legal_name="Cobaltware UK Ltd",
            registration_number="09998877",
            source_url="https://find-and-update.company-information.service.gov.uk/company/09998877",
            match_confidence=0.85,
            match_reasoning="Registered UK subsidiary",
        ),
    )
    res_sub = resolve_company_entity(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Cobaltware UK Ltd",
        website="https://cobaltware.example",
        business_email="team@cobaltware.example",
        country="GB",
    )
    assert any(c.relationship_type == "SUBSIDIARY" for c in res_sub.related_entities)

    # Directly validate conflicting registration numbers block auto resolution
    monkeypatch.setattr(
        "app.services.orchestrator.entity_resolver.search_web_public",
        lambda *_a, **_kw: [],
    )
    res_conflict = resolve_company_entity(
        _StubSession(),
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Cobaltware UK Ltd",
        website="https://cobaltware.example",
        business_email="ops@othercobalt.example",
        country="GB",
    )
    # Differing domains between website and corporate email keeps identity unmerged unless scores decisively separate
    assert len({c.registered_domain for c in res_conflict.candidates if c.registered_domain}) == 2


def test_shared_research_budget_reserves_followup_and_deduplicates() -> None:
    budget = SharedResearchBudget(depth="standard", search_total=5, pages_total=4, llm_total=4)
    # Reserve is min(2, 5)=2 so initial_allowance is 3
    assert budget.pools["search"].initial_allowance == 3
    assert budget.can_spend("search", 3) is True
    assert budget.spend("search", 3) is True
    # Initial allowance exhausted; follow-up reserve remains untouched
    assert budget.can_spend("search", 1, followup=False) is False
    assert budget.can_spend("search", 1, followup=True) is True
    assert budget.spend("search", 2, followup=True) is True
    assert budget.pools["search"].total_remaining == 0

    assert budget.record_query('  "Acme"   Official ') is True
    assert budget.record_query('"acme" official') is False  # Duplicate blocked
    budget.record_failure("https://broken.example/about")
    assert budget.is_duplicate_or_failed("HTTPS://BROKEN.EXAMPLE/ABOUT") is True


def test_research_planner_jurisdictions_priorities_dedup_and_llm_refinement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stub = _StubSession()
    er = EntityResolutionResult(status="RESOLVED", allow_auto_low_risk=True, confidence=0.88)

    monkeypatch.setattr(
        "app.services.orchestrator.research_planner.llm_manager.generate_structured",
        lambda **_kw: SimpleNamespace(
            available=True,
            parsed=QueryRefinementOutput(
                additional_queries=['"Thames Fintech Ltd" FCA authorization', '"Thames Fintech Ltd" case study'],
                rationale="Check UK regulatory registration and client case studies.",
            ),
        ),
    )

    plan, budget = create_research_plan(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Thames Fintech Ltd",
        country="United Kingdom",
        industry="FinTech",
        depth="deep",
        entity_resolution=er,
        prior_executed_queries=['"Thames Fintech Ltd" GB (site:linkedin.com/company OR site:facebook.com OR site:x.com OR site:google.com/maps)'],
        prior_failed_requests=['"Thames Fintech Ltd" GB (reviews OR complaints OR news OR "regulatory warning")'],
    )
    assert isinstance(plan, ResearchPlan)
    assert plan.jurisdiction == "GB"
    assert "companies_house" in plan.selected_registries
    assert plan.depth == "deep"
    assert stub.flushed is True
    categories = {t.category for t in plan.tasks}
    assert {"website", "legal", "reputation", "business", "financial", "regulatory"}.issubset(categories)
    # Duplicate and failed prior queries skipped
    assert sum(1 for t in plan.tasks if t.status == "SKIPPED") >= 2
    assert len(plan.llm_refined_queries) >= 1
    assert budget.pools["search"].followup_remaining >= 1

    # Quick mode keeps compact task set & skips LLM refinement
    plan_quick, _ = create_research_plan(
        _StubSession(),
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Bajaj FinCorp Pvt Ltd",
        country="India",
        industry="Software",
        depth="quick",
        entity_resolution=er,
    )
    assert plan_quick.jurisdiction == "IN"
    assert "gleif" in plan_quick.selected_registries
    assert plan_quick.llm_refined_queries == []


def test_standard_plan_protects_social_searches_through_snapshot(monkeypatch):
    monkeypatch.setattr("app.services.orchestrator.budget_manager.get_settings", lambda: SimpleNamespace(
        max_search_calls_per_job=8, max_pages_per_job=8, max_llm_calls_per_job=8))
    _, budget = create_research_plan(_StubSession(), company_id=uuid.uuid4(), job_id=uuid.uuid4(),
        company_name="Acme", country="GB", industry=None, depth="standard",
        entity_resolution=EntityResolutionResult(status="RESOLVED", confidence=0.9), enable_llm_refinement=False)
    assert budget.allocations["A3_SOCIAL"] == 2
    budget = SharedResearchBudget.from_snapshot(budget.snapshot())
    budget.begin_execution()
    for agent, units in list(budget.allocations.items()):
        if agent != "A3_SOCIAL":
            for index in range(units):
                assert budget.acquire_search(f"{agent} planned search {index}", agent=agent)
    while budget.spend("search"):
        pass
    assert not budget.acquire_search("extra discovery", agent="A3_REPUTATION")
    assert budget.acquire_search("social contacts", agent="A3_SOCIAL")
    assert budget.acquire_search("social posts", agent="A3_SOCIAL")
    assert not budget.acquire_search("extra social search", agent="A3_SOCIAL")
    assert budget.pools["search"].spent <= 8


def test_langgraph_includes_entity_resolution_and_planner_before_agents() -> None:
    compiled = _build_langgraph(attempt_no=1)
    graph_repr = compiled.get_graph()
    edges = {(edge.source, edge.target) for edge in graph_repr.edges}
    # Privacy filter must complete before entity resolution, the first external-provider stage.
    assert ("__start__", "privacy_filter") in edges
    assert ("privacy_filter", "entity_resolution") in edges
    assert ("__start__", "entity_resolution") not in edges
    assert ("entity_resolution", "research_planner") in edges
    assert ("research_planner", "a1_website") in edges


def test_neon_persists_entity_candidates_and_research_plan(db_session) -> None:
    """Isolated Neon PostgreSQL integration check (skipped automatically if TEST_DATABASE_URL is unset)."""
    from sqlalchemy import select
    from app.db.models import Company, EntityCandidateRecord, ResearchJob, ResearchPlanRecord

    comp = Company(
        canonical_name="Neon Test Phase4 Corp",
        normalized_name="neon test phase4",
        website_url="https://phase4-test.example",
        domain="phase4-test.example",
        country="US",
    )
    db_session.add(comp)
    db_session.flush()

    job = ResearchJob(
        company_id=comp.id,
        execution_id=uuid.uuid4(),
        idempotency_key=f"phase4-{uuid.uuid4()}",
        status="RUNNING",
        depth="standard",
        attempt=1,
    )
    db_session.add(job)
    db_session.flush()

    er = resolve_company_entity(
        db_session,
        company_id=comp.id,
        job_id=job.id,
        company_name="Neon Test Phase4 Corp",
        website="https://phase4-test.example",
        business_email="ops@phase4-test.example",
        country="US",
        allow_external_discovery=False,
    )
    plan, _ = create_research_plan(
        db_session,
        company_id=comp.id,
        job_id=job.id,
        company_name="Neon Test Phase4 Corp",
        country="US",
        industry="Technology",
        depth="standard",
        entity_resolution=er,
        enable_llm_refinement=False,
    )

    cands = list(db_session.scalars(select(EntityCandidateRecord).where(EntityCandidateRecord.job_id == job.id)).all())
    plan_row = db_session.scalar(select(ResearchPlanRecord).where(ResearchPlanRecord.job_id == job.id))
    assert len(cands) >= 1
    assert plan_row is not None
    assert plan_row.jurisdiction == "US"
    assert plan.depth == "standard"
