from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.schemas.research import (
    BusinessActivityReport,
    LegalReport,
    ReputationReport,
    WebsiteReport,
)
from app.services.agents.a3_reputation import run_a3_reputation_investigator
from app.services.agents.a4_business import run_a4_business_investigator
from app.services.pipeline.cross_verifier import run_cross_verification
from app.services.pipeline.curator import CuratedSource
from app.services.providers.crawl import CrawledPage
from app.services.providers.search import SearchHit, SearchUnavailable


class _StubResult:
    def __init__(self, rows: list[object]) -> None:
        self._rows = rows

    def all(self) -> list[object]:
        return list(self._rows)


class _StubSession:
    """In-memory SQLAlchemy Session stand-in for offline unit tests (no local DB/SQLite)."""

    def __init__(self, evidence_rows: list[object] | None = None) -> None:
        self.added: list[object] = []
        self.evidence_rows = evidence_rows or []

    def add(self, obj: object) -> None:
        if getattr(obj, "id", None) is None:
            setattr(obj, "id", uuid.uuid4())
        self.added.append(obj)

    def flush(self) -> None:
        pass

    def scalar(self, *_args, **_kwargs) -> None:
        return None

    def scalars(self, *_args, **_kwargs) -> _StubResult:
        return _StubResult(self.evidence_rows)


def test_a3_ownership_misleading_profiles_unrelated_filter_and_mention_classification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stub = _StubSession()
    w_rep = WebsiteReport(
        supplied_url="https://northbridge.example",
        final_url="https://northbridge.example/",
        domain="northbridge.example",
        reachable=True,
        http_status=200,
        social_links={"linkedin": "https://www.linkedin.com/company/northbridge-systems"},
        json_ld_org={"sameAs": ["https://github.com/northbridge-systems"]},
    )

    def _mock_search(_db, query: str, **_kw):
        if "facebook.com" in query:
            return [
                # Misleading profile claiming same company name but linking to another domain
                SearchHit(
                    title="Northbridge Systems - Facebook",
                    url="https://www.facebook.com/northbridge-impostor",
                    snippet="Northbridge Systems official page. Visit clone-portal.example for offers.",
                    provider="searxng",
                ),
                # Unrelated different company on X
                SearchHit(
                    title="Random Bakery (@randombakery) / X",
                    url="https://x.com/randombakery",
                    snippet="Fresh bread daily in Ohio.",
                    provider="searxng",
                ),
            ]
        return [
            # Customer review with published_at
            SearchHit(
                title="Northbridge Systems Reviews | Trustpilot",
                url="https://www.trustpilot.com/review/northbridge.example",
                snippet="3.2 stars - mixed customer opinion on response times for northbridge.example.",
                provider="searxng",
                published_at="2025-02-01T12:00:00Z",
            ),
            # Unverified allegation
            SearchHit(
                title="Forum complaint alleges billing scam at unrelated company",
                url="https://forum.example/thread-1",
                snippet="Complaints about OtherCo Ltd billing fraud.",
                provider="searxng",
            ),
            # Confirmed regulatory notice on .gov host
            SearchHit(
                title="FTC Warning Notice regarding Northbridge Systems",
                url="https://www.ftc.gov/enforcement/cases/northbridge-systems",
                snippet="Formal regulatory warning order issued to Northbridge Systems (northbridge.example).",
                provider="searxng",
                published_at="2024-11-20",
            ),
        ]

    monkeypatch.setattr("app.services.agents.a3_reputation.search_web_public", _mock_search)
    rep, _hits = run_a3_reputation_investigator(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Northbridge Systems",
        country="US",
        website_report=w_rep,
    )

    # Outbound links from site + JSON-LD are recorded without claiming platform backlinks
    outbound_urls = {p.url for p in rep.profiles if p.outbound_from_official_site}
    assert "https://www.linkedin.com/company/northbridge-systems" in outbound_urls
    assert "https://github.com/northbridge-systems" in outbound_urls
    assert not any(p.links_to_official_domain for p in rep.profiles if p.outbound_from_official_site)

    # Misleading profile flagged in inconsistent_profiles & surfaced to CrossVerifier
    assert len(rep.inconsistent_profiles) == 1
    assert "clone-portal.example" in rep.inconsistent_profiles[0]
    assert rep.verification_status == "CONFLICTING"

    # Unrelated bakery / OtherCo filtered out completely
    all_urls = {p.url for p in rep.profiles} | {m.source_url for m in rep.mentions}
    assert "https://x.com/randombakery" not in all_urls
    assert "https://forum.example/thread-1" not in all_urls

    # Mentions classified cleanly with dates & valid evidence IDs
    by_cls = {m.classification: m for m in rep.mentions}
    assert "CUSTOMER_OPINION" in by_cls and by_cls["CUSTOMER_OPINION"].published_at == "2025-02-01T12:00:00Z"
    assert "CONFIRMED_REGULATORY_FINDING" in by_cls and by_cls["CONFIRMED_REGULATORY_FINDING"].published_at == "2024-11-20"
    assert all(m.evidence_id in rep.evidence_ids for m in rep.mentions)

    # Misleading profile triggers cross-verifier conflict
    conflicts = run_cross_verification(
        lead_company_name="Northbridge Systems",
        lead_website="https://northbridge.example",
        lead_email="ops@northbridge.example",
        lead_country="US",
        lead_industry="Software",
        website_report=w_rep,
        legal_report=LegalReport(country="US", coverage_status="COVERED"),
        reputation_report=rep,
    )
    assert any(c.field == "social_profiles" for c in conflicts)


def test_a3_missing_profiles_and_negative_feedback_do_not_infer_fraud(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = _StubSession()
    monkeypatch.setattr(
        "app.services.agents.a3_reputation.search_web_public",
        lambda *_a, **_kw: (_ for _ in ()).throw(SearchUnavailable("Search unavailable")),
    )
    rep, _ = run_a3_reputation_investigator(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Quiet Consulting LLC",
        country="US",
        website_report=WebsiteReport(domain="quiet.example", social_links={}),
    )
    assert rep.search_available is False
    assert rep.profiles == []
    assert rep.verification_status == "UNVERIFIED"
    assert "does not imply fraud" in rep.public_reviews_summary.lower() or "do not establish" in " ".join(rep.limitations).lower()


def test_a4_deterministic_extraction_corroboration_and_llm_grounding_guards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ev_site_id = uuid.uuid4()
    ev_reg_id = uuid.uuid4()
    fake_ev_rows = [
        SimpleNamespace(
            id=ev_site_id,
            title="Silverline Cloud Overview & Careers",
            url="https://silverline.example/",
            source_type="official_website",
            excerpt=(
                "Silverline Cloud provides enterprise SaaS automation, AWS Kubernetes DevOps, "
                "and 24/7 customer support in the United Kingdom and Germany. "
                "Trusted by Meridian Bank. Join our team on careers."
            ),
            verification_status="VERIFIED",
            confidence=0.9,
            is_primary_source=True,
        ),
        SimpleNamespace(
            id=ev_reg_id,
            title="Companies House Registration",
            url="https://find-and-update.company-information.service.gov.uk/company/09876543",
            source_type="registry_companies_house",
            excerpt="Legal name: Silverline Cloud Ltd | Status: active | Address: London, United Kingdom",
            verification_status="VERIFIED",
            confidence=0.9,
            is_primary_source=True,
        ),
    ]
    stub = _StubSession(evidence_rows=fake_ev_rows)
    w_rep = WebsiteReport(
        domain="silverline.example",
        reachable=True,
        tls_valid=True,
        domain_age_days=900,
        sections_detected=["about", "services", "careers"],
        extracted_addresses=["10 Fleet St, London, United Kingdom"],
        evidence_ids=[str(ev_site_id)],
    )
    l_rep = LegalReport(
        country="GB",
        coverage_status="COVERED",
        registry_used="companies_house",
        match_found=True,
        legal_name="Silverline Cloud Ltd",
        legal_status="active",
        registered_address="10 Fleet St, London, United Kingdom",
        evidence_ids=[str(ev_reg_id)],
    )
    pages = [
        CrawledPage(
            url="https://silverline.example/",
            final_url="https://silverline.example/",
            status_code=200,
            title="Silverline Cloud",
            text="Enterprise SaaS automation and AWS Kubernetes DevOps",
            sections_detected=["services", "careers"],
        )
    ]
    curated = [
        CuratedSource(
            category="official_site",
            title="Silverline Cloud",
            url="https://silverline.example/",
            normalized_url="https://silverline.example/",
            snippet="Enterprise SaaS automation",
            source_type="official_website",
            is_primary_source=True,
            relevance_score=0.95,
            content_hash="abc",
        )
    ]

    # 1. Deterministic fallback when LLM disabled/unavailable
    monkeypatch.setattr(
        "app.services.agents.a4_business.llm_manager.generate_structured",
        lambda **_kw: SimpleNamespace(available=False, parsed=None, provider="disabled", model="deterministic", tokens_used=0),
    )
    det_rep, prov, _model, _tok = run_a4_business_investigator(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Silverline Cloud Ltd",
        country="GB",
        stated_industry="Software & SaaS",
        website_report=w_rep,
        pages=pages,
        curated_sources=curated,
        valid_evidence_ids={str(ev_site_id), str(ev_reg_id)},
        legal_report=l_rep,
        reputation_report=ReputationReport(),
    )
    assert prov == "disabled"
    assert det_rep.industry == "Software & SaaS"
    assert det_rep.matches_stated_identity is True
    assert "AWS" in det_rep.technology_and_ops_capabilities
    assert "Kubernetes" in det_rep.technology_and_ops_capabilities
    assert "Meridian Bank" in det_rep.identifiable_clients_or_projects
    assert det_rep.hiring_and_expansion_signals
    assert det_rep.self_reported_claims
    assert any("companies_house" in f for f in det_rep.corroborated_facts)
    assert set(det_rep.evidence_ids) == {str(ev_site_id), str(ev_reg_id)}

    # 2. LLM output returning fabricated evidence_id ONLY -> rejected, deterministic fallback returned
    monkeypatch.setattr(
        "app.services.agents.a4_business.llm_manager.generate_structured",
        lambda **_kw: SimpleNamespace(
            available=True,
            provider="ollama",
            model="llama3.2:3b",
            tokens_used=120,
            parsed=BusinessActivityReport(
                industry="Software & SaaS",
                identifiable_clients_or_projects=["Imaginary Fake Client Corp"],
                evidence_ids=["00000000-0000-0000-0000-999999999999"],
            ),
        ),
    )
    rejected_rep, prov2, _m2, _t2 = run_a4_business_investigator(
        stub,
        company_name="Silverline Cloud Ltd",
        country="GB",
        stated_industry="Software & SaaS",
        website_report=w_rep,
        pages=pages,
        curated_sources=curated,
        valid_evidence_ids={str(ev_site_id), str(ev_reg_id)},
        legal_report=l_rep,
    )
    assert prov2 == "disabled"
    assert "Imaginary Fake Client Corp" not in rejected_rep.identifiable_clients_or_projects

    # 3. LLM output with valid evidence_id strips ungrounded hallucinated clients & technologies
    monkeypatch.setattr(
        "app.services.agents.a4_business.llm_manager.generate_structured",
        lambda **_kw: SimpleNamespace(
            available=True,
            provider="ollama",
            model="llama3.2:3b",
            tokens_used=150,
            parsed=BusinessActivityReport(
                industry="Software & SaaS",
                business_model="B2B Enterprise SaaS",
                services_and_products=["Cloud Automation Platform"],
                identifiable_clients_or_projects=["Meridian Bank", "Hallucinated Fortune500 Co"],
                technology_and_ops_capabilities=["AWS", "ImaginaryQuantumDB"],
                evidence_ids=[str(ev_site_id), str(ev_reg_id)],
            ),
        ),
    )
    grounded_rep, prov3, _m3, _t3 = run_a4_business_investigator(
        stub,
        company_name="Silverline Cloud Ltd",
        country="GB",
        stated_industry="Software & SaaS",
        website_report=w_rep,
        pages=pages,
        curated_sources=curated,
        valid_evidence_ids={str(ev_site_id), str(ev_reg_id)},
        legal_report=l_rep,
    )
    assert prov3 == "ollama"
    assert "Meridian Bank" in grounded_rep.identifiable_clients_or_projects
    assert "Hallucinated Fortune500 Co" not in grounded_rep.identifiable_clients_or_projects
    assert "AWS" in grounded_rep.technology_and_ops_capabilities
    assert "ImaginaryQuantumDB" not in grounded_rep.technology_and_ops_capabilities
    assert grounded_rep.corroborated_facts
