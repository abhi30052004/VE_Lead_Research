from __future__ import annotations

import uuid
from types import SimpleNamespace

import httpx
import pytest

from app.core.config import get_settings
from app.schemas.research import (
    BusinessActivityReport,
    EntityCandidate,
    EntityResolutionResult,
    ReputationReport,
)
from app.services.agents.a1_website import run_a1_website_investigator
from app.services.agents.a2_legal import run_a2_legal_investigator
from app.services.pipeline.cross_verifier import run_cross_verification
from app.services.providers import registry as reg_mod
from app.services.providers.crawl import CrawledPage
from app.services.providers.domain import DomainIntel
from app.services.providers.manager import provider_manager
from app.services.providers.registry import (
    ADAPTER_REGISTRY,
    RegistryAdapter,
    get_jurisdiction_adapters,
    lookup_company_registry,
)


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


def test_a1_identity_comparison_and_failure_classifications(monkeypatch: pytest.MonkeyPatch) -> None:
    provider_manager.reset_runtime_guards()
    monkeypatch.setattr(provider_manager, "get_cached", lambda *_a, **_kw: None)
    monkeypatch.setattr(provider_manager, "put_cached", lambda *_a, **_kw: None)
    monkeypatch.setattr(provider_manager, "finalize_reservation", lambda *_a, **_kw: None)

    er = EntityResolutionResult(
        status="RESOLVED",
        allow_auto_low_risk=True,
        confidence=0.9,
        resolved_entity=EntityCandidate(
            candidate_id="cand-1",
            name="Northbridge Systems Ltd",
            normalized_name="northbridge systems",
            domain="northbridge.example",
            registered_domain="northbridge.example",
            website_url="https://northbridge.example",
            country="GB",
            source="official_website",
        ),
    )

    # 1. Website brand & domain mismatch against resolved entity -> MISMATCH / CONFLICTING
    monkeypatch.setattr(
        "app.services.agents.a1_website.inspect_domain_network",
        lambda d, *_a, **_kw: (DomainIntel(domain=d, dns_resolved=True, tls_valid=True, domain_age_days=800, rdap_created_at="2023-01-01"), 10),
    )
    monkeypatch.setattr(
        "app.services.agents.a1_website.crawl_company_site",
        lambda *_a, **_kw: [
            CrawledPage(
                url="https://northbridge.example",
                final_url="https://completely-different-brand.example/",
                status_code=200,
                title="Completely Different Retail Shop",
                text="Completely Different Retail Shop online consumer marketplace.",
                sections_detected=["about", "contact"],
                page_status="ACCESSIBLE",
            )
        ],
    )
    rep_mismatch, _ = run_a1_website_investigator(
        _StubSession(),
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Northbridge Systems Ltd",
        country="GB",
        supplied_website="https://northbridge.example",
        entity_resolution=er,
    )
    assert rep_mismatch.identity_alignment == "MISMATCH"
    assert rep_mismatch.verification_status == "CONFLICTING"
    assert "website_identity_mismatch" in rep_mismatch.authenticity_flags

    # 2. Technical failure (DNS exists, TLS fails / empty response) vs Confirmed negative (NXDOMAIN)
    monkeypatch.setattr(
        "app.services.agents.a1_website.inspect_domain_network",
        lambda d, *_a, **_kw: (DomainIntel(domain=d, dns_resolved=True, tls_valid=False), 10),
    )
    monkeypatch.setattr("app.services.agents.a1_website.crawl_company_site", lambda *_a, **_kw: [])
    rep_tech, _ = run_a1_website_investigator(
        _StubSession(),
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Northbridge Systems Ltd",
        country="GB",
        supplied_website="https://northbridge.example",
    )
    assert rep_tech.failure_classification == "TECHNICAL_FAILURE"
    assert rep_tech.missing_information

    monkeypatch.setattr(
        "app.services.agents.a1_website.inspect_domain_network",
        lambda d, *_a, **_kw: (DomainIntel(domain=d, dns_resolved=False, tls_valid=None), 10),
    )
    rep_neg, _ = run_a1_website_investigator(
        _StubSession(),
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Ghost Co",
        country="US",
        supplied_website="https://ghostco-nxdomain.example",
    )
    assert rep_neg.failure_classification == "CONFIRMED_NEGATIVE"

    # 3. Template wording does not allege plagiarism
    monkeypatch.setattr(
        "app.services.agents.a1_website.inspect_domain_network",
        lambda d, *_a, **_kw: (DomainIntel(domain=d, dns_resolved=True, tls_valid=True, domain_age_days=500), 10),
    )
    monkeypatch.setattr(
        "app.services.agents.a1_website.crawl_company_site",
        lambda *_a, **_kw: [
            CrawledPage(
                url="https://northbridge.example",
                final_url="https://northbridge.example/",
                status_code=200,
                title="Northbridge Systems Ltd",
                text="We are a leading provider of innovative solutions. Passionate team of experts dedicated to excellence. All rights reserved. Powered by WordPress theme.",
                page_status="ACCESSIBLE",
            )
        ],
    )
    rep_tpl, _ = run_a1_website_investigator(
        _StubSession(),
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Northbridge Systems Ltd",
        country="GB",
        supplied_website="https://northbridge.example",
        entity_resolution=er,
    )
    assert "generic_template_boilerplate" in rep_tpl.authenticity_flags
    assert "plagiar" not in " ".join(rep_tpl.duplicate_template_signals).lower()


def test_registry_adapter_interface_and_jurisdiction_routing() -> None:
    assert all(isinstance(adapter, RegistryAdapter) for adapter in ADAPTER_REGISTRY.values())
    cov_gb, ad_gb = get_jurisdiction_adapters("United Kingdom")
    assert cov_gb == "COVERED" and [a.adapter_name for a in ad_gb] == ["companies_house", "gleif"]

    cov_au, ad_au = get_jurisdiction_adapters("Australia")
    assert cov_au == "COVERED" and [a.adapter_name for a in ad_au] == ["abr_au", "gleif"]

    cov_ca, ad_ca = get_jurisdiction_adapters("Canada")
    assert cov_ca == "COVERED" and [a.adapter_name for a in ad_ca] == ["ca_orgbook", "gleif"]

    cov_in, ad_in = get_jurisdiction_adapters("India")
    assert cov_in == "NOT_COVERED" and [a.adapter_name for a in ad_in] == ["mca_india", "gleif"]


def test_a2_ambiguous_matches_and_weak_matching_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    provider_manager.reset_runtime_guards()
    stub = _StubSession()
    monkeypatch.setattr(provider_manager, "get_cached", lambda *_a, **_kw: None)
    monkeypatch.setattr(provider_manager, "put_cached", lambda *_a, **_kw: None)
    monkeypatch.setattr(provider_manager, "finalize_reservation", lambda *_a, **_kw: None)
    monkeypatch.setenv("COMPANIES_HOUSE_API_KEY", "ch-test-key")
    get_settings.cache_clear()

    # Two distinct UK companies sharing identical normalized name -> AMBIGUOUS_MATCH (unmerged, not accepted)
    def _ambiguous_ch(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "items": [
                    {"company_number": "11111111", "title": "NORTHSTAR ANALYTICS LTD", "company_status": "active", "address_snippet": "London"},
                    {"company_number": "22222222", "title": "NORTHSTAR ANALYTICS LIMITED", "company_status": "dissolved", "address_snippet": "Manchester"},
                ]
            },
            request=request,
        )

    orig_client = httpx.Client
    monkeypatch.setattr(
        reg_mod.httpx,
        "Client",
        lambda *a, **kw: orig_client(transport=httpx.MockTransport(_ambiguous_ch)),
    )
    a2_rep = run_a2_legal_investigator(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Northstar Analytics Ltd",
        country="GB",
        website_report=run_a2_website_stub("northstar.example"),
    )
    assert a2_rep.match_found is False
    assert a2_rep.lookup_outcome == "AMBIGUOUS_MATCH"
    assert a2_rep.verification_status == "CONFLICTING"
    assert len(a2_rep.candidate_matches) == 2

    # Loose partial similarity below threshold must NOT match (rejected)
    assert reg_mod._is_strong_name_match("Apex Global Ltd", "Apex Logistics Services Ltd") is False
    assert reg_mod._is_strong_name_match("Apex Global Ltd", "Apex Global Limited") is True
    monkeypatch.setenv("COMPANIES_HOUSE_API_KEY", "")
    get_settings.cache_clear()


def test_a2_inactive_company_warnings_and_new_country_adapters(monkeypatch: pytest.MonkeyPatch) -> None:
    provider_manager.reset_runtime_guards()
    monkeypatch.setattr(provider_manager, "get_cached", lambda *_a, **_kw: None)
    monkeypatch.setattr(provider_manager, "put_cached", lambda *_a, **_kw: None)
    monkeypatch.setattr(provider_manager, "finalize_reservation", lambda *_a, **_kw: None)

    # 1. Australia ABR inactive/cancelled ABN detected cleanly
    monkeypatch.setenv("ABR_GUID", "demo-abr-guid")
    get_settings.cache_clear()

    def _abr_inactive(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text='callback({"Names":[{"Abn":"51824753556","Name":"SYDNEY CLOUD PTY LTD","AbnStatus":"Cancelled","State":"NSW","Postcode":"2000"}]})',
            request=request,
        )

    orig_client = httpx.Client
    monkeypatch.setattr(reg_mod.httpx, "Client", lambda *a, **kw: orig_client(transport=httpx.MockTransport(_abr_inactive)))
    au_rep = run_a2_legal_investigator(
        _StubSession(),
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Sydney Cloud Pty Ltd",
        country="AU",
        website_report=run_a2_website_stub("sydneycloud.example"),
    )
    assert au_rep.match_found is True
    assert au_rep.registry_used == "abr_au"
    assert au_rep.company_active is False
    assert au_rep.verification_status == "PARTIALLY_VERIFIED"
    assert any("cancelled" in w.lower() for w in au_rep.official_warnings)
    monkeypatch.setenv("ABR_GUID", "")
    get_settings.cache_clear()

    # 2. Canada OrgBook active match without needing API key
    def _ca_active(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "source_id": "BC1234567",
                        "inactive": False,
                        "names": [{"text": "Pacific Timber Tech Inc."}],
                    }
                ]
            },
            request=request,
        )

    monkeypatch.setattr(reg_mod.httpx, "Client", lambda *a, **kw: orig_client(transport=httpx.MockTransport(_ca_active)))
    ca_rep = run_a2_legal_investigator(
        _StubSession(),
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Pacific Timber Tech Inc",
        country="CA",
        website_report=run_a2_website_stub("pacifictimber.example"),
    )
    assert ca_rep.match_found is True
    assert ca_rep.registry_used == "ca_orgbook"
    assert ca_rep.company_active is True
    assert ca_rep.verification_status == "VERIFIED"


def test_a2_unavailable_registry_india_no_bypass_and_sec_not_found_does_not_mean_unregistered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider_manager.reset_runtime_guards()
    stub = _StubSession()
    monkeypatch.setattr(provider_manager, "get_cached", lambda *_a, **_kw: None)
    monkeypatch.setattr(provider_manager, "put_cached", lambda *_a, **_kw: None)
    monkeypatch.setattr(provider_manager, "finalize_reservation", lambda *_a, **_kw: None)

    # 1. US: SEC EDGAR returns 503 (REGISTRY_UNAVAILABLE) + GLEIF returns NOT_FOUND -> outcome must be REGISTRY_UNAVAILABLE
    def _sec_down_gleif_empty(request: httpx.Request) -> httpx.Response:
        if "efts.sec.gov" in str(request.url):
            return httpx.Response(503, request=request)
        return httpx.Response(200, json={"data": []}, request=request)

    orig_client = httpx.Client
    monkeypatch.setattr(reg_mod.httpx, "Client", lambda *a, **kw: orig_client(transport=httpx.MockTransport(_sec_down_gleif_empty)))
    us_unavail = lookup_company_registry(stub, company_name="Private Tech LLC", country="US")
    assert us_unavail.match_found is False
    assert us_unavail.lookup_outcome == "REGISTRY_UNAVAILABLE"

    monkeypatch.setattr("app.services.providers.sec.discover_sec_entity", lambda *a, **k: {"outcome": "NOT_FOUND", "candidates": []})
    # 2. US: SEC EDGAR returns 200 empty + GLEIF empty -> NOT_FOUND, explicitly clarifies private US LLC may still be registered
    monkeypatch.setattr(
        reg_mod.httpx,
        "Client",
        lambda *a, **kw: orig_client(transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"hits": {"hits": []}, "data": []}, request=req))),
    )
    us_not_found = run_a2_legal_investigator(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Private Tech LLC",
        country="US",
        website_report=run_a2_website_stub("privatetech.example"),
    )
    assert us_not_found.match_found is False
    assert us_not_found.lookup_outcome == "NOT_FOUND"
    assert "does not prove" in us_not_found.match_reasoning.lower()

    # 3. India: without DATA_GOV_IN_API_KEY, never bypasses MCA interactive CAPTCHA & never requires GST/PAN/CIN
    monkeypatch.setenv("DATA_GOV_IN_API_KEY", "")
    get_settings.cache_clear()
    in_rep = run_a2_legal_investigator(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Bengaluru Software Pvt Ltd",
        country="IN",
        website_report=run_a2_website_stub("bsoft.example"),
    )
    assert in_rep.coverage_status == "NOT_COVERED"
    assert in_rep.lookup_outcome == "JURISDICTION_NOT_COVERED"
    assert any("mca" in lim.lower() and "interactive" in lim.lower() for lim in in_rep.limitations)


def test_a2_conflicting_identity_surfaces_cross_verifier_conflict(monkeypatch: pytest.MonkeyPatch) -> None:
    provider_manager.reset_runtime_guards()
    stub = _StubSession()
    monkeypatch.setattr(provider_manager, "get_cached", lambda *_a, **_kw: None)
    monkeypatch.setattr(provider_manager, "put_cached", lambda *_a, **_kw: None)
    monkeypatch.setattr(provider_manager, "finalize_reservation", lambda *_a, **_kw: None)

    # Simulate GLEIF returning an official LEI record for a name-aligned submission whose legal name differs materially from website/lead
    monkeypatch.setattr(
        reg_mod.ADAPTER_REGISTRY["sec_edgar"],
        "lookup",
        lambda *_a, **_kw: reg_mod.RegistryLookupResult(
            country="US",
            coverage_status="COVERED",
            registry_name="sec_edgar",
            match_found=True,
            lookup_outcome="MATCHED",
            company_active=True,
            registration_number="CIK-0001234567",
            legal_name="Completely Different Holdings Corporation",
            legal_status="SEC Reporting Entity",
            match_confidence=0.85,
            match_reasoning="Registry match",
            source_url="https://www.sec.gov/edgar/browse/?CIK=0001234567",
        ),
    )
    w_rep = run_a2_website_stub("acmeware.example")
    l_rep = run_a2_legal_investigator(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Acmeware Digital LLC",
        country="US",
        website_report=w_rep,
    )
    conflicts = run_cross_verification(
        lead_company_name="Acmeware Digital LLC",
        lead_website="https://acmeware.example",
        lead_email="team@acmeware.example",
        lead_country="US",
        lead_industry="Technology",
        website_report=w_rep,
        legal_report=l_rep,
        reputation_report=ReputationReport(),
        business_report=BusinessActivityReport(),
    )
    assert any(c.field == "company_name" and c.severity == "HIGH" for c in conflicts)


def run_a2_website_stub(domain: str):
    from app.schemas.research import WebsiteReport

    return WebsiteReport(
        supplied_url=f"https://{domain}",
        final_url=f"https://{domain}/",
        domain=domain,
        reachable=True,
        http_status=200,
        dns_resolved=True,
        tls_valid=True,
        evidence_ids=["ev-web-1"],
    )
