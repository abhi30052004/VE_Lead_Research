"""AutoRepair Batch 1 regression tests: Wikidata discovery, website selection, canonical consolidation.

All providers are stubbed; no network or database access. Fixtures use generic public facts
(no production code path is specific to any company).
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.services.orchestrator import entity_resolver as er
from app.services.providers import knowledge
from app.services.providers.crawl import CrawledPage
from app.services.providers.registry import RegistryLookupResult
from app.services.providers.search import SearchUnavailable


class _Stub:
    def __init__(self) -> None:
        self.added: list[object] = []

    def add(self, obj: object) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        self.added.append(obj)

    def flush(self) -> None:
        pass

    def scalar(self, *_a, **_k):
        return None

    def scalars(self, *_a, **_k):
        return SimpleNamespace(all=lambda: [])


def _claim(value):
    return [{"mainsnak": {"datavalue": {"value": value}}}]


def _wd_entity(name, *, site, country_qid=None, kind="Q4830453", lei=None, cik=None, official=None, aliases=()):
    claims = {"P31": _claim({"id": kind}), "P856": _claim(site), "P452": _claim({"id": "Q880371"})}
    if country_qid:
        claims["P17"] = _claim({"id": country_qid})
    if lei:
        claims["P1278"] = _claim(lei)
    if cik:
        claims["P5531"] = _claim(cik)
    if official:
        claims["P1448"] = _claim({"text": official, "language": "en"})
    return {"labels": {"en": {"value": name}}, "aliases": {"en": [{"value": a} for a in aliases]},
            "descriptions": {"en": {"value": "technology company"}}, "claims": claims, "sitelinks": {}}


def _knowledge(name, *, qid="Q100", sites=("https://www.acme.example",), country_iso=("US",), lei=(), cik=(), legal=(), aliases=()):
    return {"qid": qid, "name": name, "aliases": list(aliases), "legal_names": list(legal), "description": "company",
            "websites": list(sites), "lei": list(lei), "cik": list(cik), "country_iso": list(country_iso),
            "country": [], "industry": [], "instance_of": ["Q4830453"], "wikipedia_title": None,
            "eligible": True, "rank": 5.0, "reasons": [], "source_url": f"https://www.wikidata.org/wiki/{qid}"}


def _page(url, title, text, *, json_ld=None):
    return CrawledPage(url=url, final_url=url, status_code=200, title=title, text=text, json_ld_org=json_ld or {})


def _reg(**kw) -> RegistryLookupResult:
    base = dict(registry_name="SEC_EDGAR", country="US", coverage_status="COVERED", match_found=False)
    base.update(kw)
    return RegistryLookupResult(**base)


def _resolve(monkeypatch, *, name, country="US", website=None, email="", discovery=None, pages=None, registry=None, search=None):
    fetched: list[str] = []

    def fake_fetch(_db, url, **_kw):
        fetched.append(url)
        for key, page in (pages or {}).items():
            if key in url:
                return page
        return None

    monkeypatch.setattr(er, "discover_company", discovery or (lambda *_a, **_k: {"selected": None, "candidates": []}))
    monkeypatch.setattr(er, "fetch_page", fake_fetch)
    monkeypatch.setattr(er, "lookup_company_registry", lambda *_a, **_k: registry or _reg())
    monkeypatch.setattr(er, "search_web_public", search or (lambda *_a, **_k: (_ for _ in ()).throw(SearchUnavailable("disabled"))))
    res = er.resolve_company_entity(_Stub(), company_id=uuid.uuid4(), job_id=uuid.uuid4(), company_name=name,
                                    website=website, business_email=email, country=country)
    return res, fetched


# ---------------------------------------------------------------- Fix 2: Wikidata discovery

def test_wikidata_same_name_different_countries_selects_requested_jurisdiction(monkeypatch):
    entities = {"Q1": _wd_entity("Apex Digital Labs", site="https://apexdigital.example", country_qid="Q30"),
                "Q2": _wd_entity("Apex Digital Labs", site="https://apexdigital.co.uk", country_qid="Q145")}
    responses = iter([{"search": [{"id": "Q1"}, {"id": "Q2"}]}, {"entities": entities}])
    monkeypatch.setattr(knowledge, "public_json", lambda *a, **k: next(responses))
    result = knowledge.discover_company(None, "Apex Digital Labs Ltd", country="United Kingdom")
    assert result["selected"]["qid"] == "Q2"
    rejected = next(c for c in result["candidates"] if c["qid"] == "Q1")
    assert not rejected["eligible"]
    assert any("Jurisdiction conflict" in r for r in rejected["reasons"])


def test_wikidata_without_country_withholds_same_name_companies(monkeypatch):
    entities = {"Q1": _wd_entity("Apex Digital Labs", site="https://apexdigital.example", country_qid="Q30"),
                "Q2": _wd_entity("Apex Digital Labs", site="https://apexdigital.co.uk", country_qid="Q145")}
    responses = iter([{"search": [{"id": "Q1"}, {"id": "Q2"}]}, {"entities": entities}])
    monkeypatch.setattr(knowledge, "public_json", lambda *a, **k: next(responses))
    result = knowledge.discover_company(None, "Apex Digital Labs", country="WORLDWIDE")
    assert result["selected"] is None
    assert all("selection withheld" in " ".join(c["reasons"]) for c in result["candidates"])


def test_wikidata_accepts_legitimate_name_variations_but_not_fuzzy(monkeypatch):
    entities = {"Q1": _wd_entity("Smith & Nephew", site="https://smith-nephew.example", country_qid="Q145", official="Smith & Nephew plc"),
                "Q2": _wd_entity("Smith Nephews Holdings", site="https://snh.example", country_qid="Q145")}
    responses = iter([{"search": [{"id": "Q1"}, {"id": "Q2"}]}, {"entities": entities}])
    monkeypatch.setattr(knowledge, "public_json", lambda *a, **k: next(responses))
    result = knowledge.discover_company(None, "The Smith and Nephew PLC", country="GB")
    assert result["selected"]["qid"] == "Q1"
    assert result["selected"]["legal_names"] == ["Smith & Nephew plc"]
    assert not next(c for c in result["candidates"] if c["qid"] == "Q2")["eligible"]


def test_wikidata_identifier_conflict_rejects_and_match_outranks(monkeypatch):
    entities = {"Q1": _wd_entity("Globex", site="https://globex.example", country_qid="Q30", cik="0000111111"),
                "Q2": _wd_entity("Globex", site="https://globex-corp.example", country_qid="Q30", cik="0000222222")}
    responses = iter([{"search": [{"id": "Q1"}, {"id": "Q2"}]}, {"entities": entities}])
    monkeypatch.setattr(knowledge, "public_json", lambda *a, **k: next(responses))
    result = knowledge.discover_company(None, "Globex", country="US", identifiers={"cik": "222222"})
    assert result["selected"]["qid"] == "Q2"
    assert "Identifier conflict with known LEI/CIK" in next(c for c in result["candidates"] if c["qid"] == "Q1")["reasons"]


# ---------------------------------------------------------------- Fix 3: website selection

def test_first_website_candidate_invalid_second_valid(monkeypatch):
    k = _knowledge("Acme Widgets", sites=("https://acme-widgets-legacy.example", "https://acme-widgets.example"))
    res, fetched = _resolve(
        monkeypatch, name="Acme Widgets",
        discovery=lambda *_a, **_k: {"selected": k, "candidates": [k]},
        pages={"acme-widgets.example": _page("https://acme-widgets.example", "Acme Widgets", "Acme Widgets makes widgets.")},
    )
    assert fetched[0].startswith("https://acme-widgets-legacy.example")
    first, second = res.website_validations[0], res.website_validations[1]
    assert not first.accepted and "unreachable" in first.reason.lower()
    assert second.accepted and "wikidata_p856" in second.ownership_signals
    assert res.canonical_entity.official_domain == "acme-widgets.example"
    assert res.status == "RESOLVED"


def test_name_on_page_alone_is_not_ownership_evidence(monkeypatch):
    res, _ = _resolve(
        monkeypatch, name="Brightleaf Analytics", website="https://brightleaf-analytics.example",
        pages={"brightleaf-analytics.example": _page("https://brightleaf-analytics.example", "Brightleaf Analytics", "Welcome to Brightleaf Analytics.")},
    )
    v = res.website_validations[0]
    assert v.name_present and not v.accepted
    assert v.ownership_signals == ["lead_asserted"]
    assert res.canonical_entity.official_domain is None
    assert res.status == "UNRESOLVED" and res.allow_auto_low_risk is False


def test_self_published_ownership_markers_validate_supplied_site(monkeypatch):
    page = _page("https://brightleaf-analytics.example", "Brightleaf Analytics", "Data services. © 2025 Brightleaf Analytics Ltd. All rights reserved.",
                 json_ld={"name": "Brightleaf Analytics Ltd", "url": "https://brightleaf-analytics.example"})
    res, _ = _resolve(monkeypatch, name="Brightleaf Analytics", website="https://brightleaf-analytics.example",
                      pages={"brightleaf-analytics.example": page})
    assert {"jsonld_organization", "copyright_notice"} <= set(res.website_validations[0].ownership_signals)
    assert res.canonical_entity.official_domain_validated
    # One family (website) is not independent corroboration.
    assert res.status == "UNRESOLVED"


def test_validation_budget_bounds_fetches(monkeypatch):
    from app.core.config import get_settings
    monkeypatch.setattr(get_settings(), "entity_max_website_validations", 1)
    k = _knowledge("Acme Widgets", sites=("https://acme-widgets-legacy.example", "https://acme-widgets.example"))
    res, fetched = _resolve(monkeypatch, name="Acme Widgets", discovery=lambda *_a, **_k: {"selected": k, "candidates": [k]})
    assert len(fetched) == 1
    assert "budget exhausted" in res.website_validations[1].reason


# ---------------------------------------------------------------- Fix 4: canonical consolidation

def _microsoft_like(monkeypatch, *, country="US", registry=None):
    """Public facts shaped like a large US issuer; production code has no company-specific logic."""
    entities = {
        "Q2283": _wd_entity("Microsoft", site="https://www.microsoft.com", country_qid="Q30", cik="0000789019",
                            official="Microsoft Corporation", aliases=("MSFT",)),
        "Q1406": _wd_entity("Microsoft Windows", site="https://www.microsoft.com/windows", kind="Q9135"),
    }
    responses = iter([{"search": [{"id": "Q2283"}, {"id": "Q1406"}]}, {"entities": entities}])
    monkeypatch.setattr(knowledge, "public_json", lambda *a, **k: next(responses))
    discovery = knowledge.discover_company
    page = _page("https://www.microsoft.com/en-us", "Microsoft – AI, Cloud, Productivity, Computing, Gaming & Apps",
                 "Explore Microsoft products and services. © Microsoft 2026")
    return _resolve(monkeypatch, name="Microsoft", country=country, discovery=discovery,
                    pages={"microsoft.com": page}, registry=registry)


def test_microsoft_like_discovery_resolves_via_evidence(monkeypatch):
    sec = _reg(match_found=True, legal_name="MICROSOFT CORP", registration_number="0000789019",
               source_url="https://www.sec.gov/cgi-bin/browse-edgar?CIK=0000789019", lookup_outcome="MATCHED")
    res, _ = _microsoft_like(monkeypatch, registry=sec)
    c = res.canonical_entity
    assert res.status == "RESOLVED" and res.allow_auto_low_risk
    assert c.official_domain == "microsoft.com" and c.official_domain_validated
    assert c.wikidata_qid == "Q2283"
    assert c.sec_cik == "789019" and c.identifiers["SEC_CIK"] == "789019"
    assert c.legal_name == "MICROSOFT CORP" and c.jurisdiction == "US"
    assert len(c.corroborating_sources) == 3 and not c.contradictions
    assert res.resolved_entity.registered_domain == "microsoft.com"


def test_microsoft_like_resolves_without_registry_when_sec_unavailable(monkeypatch):
    res, _ = _microsoft_like(monkeypatch, country="WORLDWIDE")
    assert res.status == "RESOLVED"
    assert res.canonical_entity.legal_name == "Microsoft Corporation"  # Wikidata official name, not registry-verified
    assert res.canonical_entity.registration_identifier is None


def test_multiple_identifier_schemes_same_entity_do_not_conflict(monkeypatch):
    lei = "213800ABCDEFGHIJKL12"
    k = _knowledge("Northbridge Cloud", sites=("https://northbridge.example",), country_iso=("GB",), lei=(lei,))
    ch = _reg(registry_name="COMPANIES_HOUSE_UK", country="GB", match_found=True, legal_name="Northbridge Cloud Limited",
              registration_number="09876543", lei=lei, source_url="https://find-and-update.company-information.service.gov.uk/company/09876543")
    res, _ = _resolve(monkeypatch, name="Northbridge Cloud Ltd", country="GB", registry=ch,
                      discovery=lambda *_a, **_k: {"selected": k, "candidates": [k]},
                      pages={"northbridge.example": _page("https://northbridge.example", "Northbridge Cloud", "Northbridge Cloud hosting.")})
    c = res.canonical_entity
    assert res.status == "RESOLVED" and not c.contradictions
    assert c.identifiers["LEI"] == lei and c.identifiers["COMPANIES_HOUSE_UK"] == "09876543" and c.identifiers["WIKIDATA_QID"] == "Q100"
    assert any("LEI matches" in s for s in c.corroborating_sources)


def test_same_scheme_identifier_conflict_is_ambiguous(monkeypatch):
    k = _knowledge("Northbridge Cloud", sites=("https://northbridge.example",), country_iso=("GB",), lei=("213800ABCDEFGHIJKL12",))
    ch = _reg(registry_name="COMPANIES_HOUSE_UK", country="GB", match_found=True, legal_name="Northbridge Cloud Limited",
              registration_number="09876543", lei="5493000ZZZZZZZZZZZ99")
    res, _ = _resolve(monkeypatch, name="Northbridge Cloud", country="GB", registry=ch,
                      discovery=lambda *_a, **_k: {"selected": k, "candidates": [k]},
                      pages={"northbridge.example": _page("https://northbridge.example", "Northbridge Cloud", "Northbridge Cloud hosting.")})
    assert res.status == "AMBIGUOUS" and res.allow_auto_low_risk is False
    assert any("LEI differs" in r for r in res.canonical_entity.contradictions)


def test_parent_and_subsidiary_are_not_merged(monkeypatch):
    parent = _wd_entity("Contoso", site="https://contoso.example", country_qid="Q30")
    responses = iter([{"search": [{"id": "Q9"}]}, {"entities": {"Q9": parent}}])
    monkeypatch.setattr(knowledge, "public_json", lambda *a, **k: next(responses))
    ch = _reg(registry_name="COMPANIES_HOUSE_UK", country="GB", match_found=True, legal_name="CONTOSO UK LIMITED",
              registration_number="04567890", match_reasoning="Exact name match")
    res, _ = _resolve(monkeypatch, name="Contoso UK Ltd", country="GB", registry=ch, discovery=knowledge.discover_company)
    c = res.canonical_entity
    assert c.wikidata_qid is None  # parent knowledge-base entity rejected
    assert c.legal_name == "CONTOSO UK LIMITED" and c.official_domain is None
    assert res.status == "UNRESOLVED"

    holding = _reg(registry_name="COMPANIES_HOUSE_UK", country="GB", match_found=True, legal_name="Contoso Holdings Plc",
                   registration_number="01112223", match_reasoning="Parent company of Contoso operating entities")
    res2, _ = _resolve(monkeypatch, name="Contoso", country="GB", registry=holding)
    assert res2.canonical_entity.legal_name is None
    assert any("not merged" in n for n in res2.canonical_entity.merge_notes)


def test_registry_match_alone_leaves_identity_unresolved(monkeypatch):
    ch = _reg(registry_name="COMPANIES_HOUSE_UK", country="GB", match_found=True, legal_name="Quillfeather Studios Ltd",
              registration_number="11223344", lookup_outcome="MATCHED")
    res, _ = _resolve(monkeypatch, name="Quillfeather Studios", country="GB", registry=ch)
    assert res.canonical_entity.legal_name == "Quillfeather Studios Ltd"
    assert res.status == "UNRESOLVED"
    assert res.allow_auto_low_risk is False
    assert res.resolved_entity is None


def test_rejected_website_validations_are_persisted(monkeypatch):
    stub = _Stub()
    monkeypatch.setattr(er, "discover_company", lambda *_a, **_k: {"selected": None, "candidates": []})
    monkeypatch.setattr(er, "fetch_page", lambda *_a, **_k: None)
    monkeypatch.setattr(er, "lookup_company_registry", lambda *_a, **_k: _reg())
    er.resolve_company_entity(stub, company_id=uuid.uuid4(), job_id=uuid.uuid4(), company_name="Brightleaf",
                              website="https://brightleaf.example", country="US", allow_external_discovery=True)
    rows = [r for r in stub.added if getattr(r, "source", "") == "website_validation"]
    assert rows and rows[0].resolution_status == "REJECTED" and rows[0].details["reason"]


# ---------------------------------------------------------------- Fix 5: graph state propagation

from app.schemas.research import (  # noqa: E402
    BusinessActivityReport,
    CanonicalEntity,
    EntityResolutionResult,
    LegalReport,
    ReputationReport,
    WebsiteReport,
)
from app.services.orchestrator import graph as graph_mod  # noqa: E402


def _er(status, **canon):
    return EntityResolutionResult(status=status, canonical_entity=CanonicalEntity(resolution_status=status, **canon))


def test_research_identity_only_from_resolved_entities():
    resolved = _er("RESOLVED", display_name="Microsoft", legal_name="MICROSOFT CORP", jurisdiction="US",
                   official_domain="microsoft.com", official_website="https://www.microsoft.com/en-us",
                   official_domain_validated=True, sec_cik="789019", identifiers={"SEC_CIK": "789019"})
    ident = graph_mod.build_research_identity(resolved)
    assert ident["legal_name"] == "MICROSOFT CORP" and ident["jurisdiction"] == "US"
    assert ident["official_website"] == "https://www.microsoft.com/en-us" and ident["identifiers"] == {"SEC_CIK": "789019"}
    assert graph_mod.build_research_identity(_er("UNRESOLVED", display_name="X", legal_name="X Ltd")) == {}
    assert graph_mod.build_research_identity(_er("AMBIGUOUS", display_name="X")) == {}


def test_unvalidated_domain_never_becomes_authoritative_input():
    ident = graph_mod.build_research_identity(_er("RESOLVED", display_name="Acme", official_domain="acme.example",
                                                  official_website="https://acme.example", official_domain_validated=False))
    assert ident["official_domain"] is None and ident["official_website"] is None


def test_investigator_inputs_use_validated_identity_and_preserve_user_input():
    state = {"company_name": "microsoft", "country": "WORLDWIDE"}
    assert graph_mod._search_name(state) == "microsoft" and graph_mod._research_country(state) == "WORLDWIDE"
    state["research_identity"] = {"display_name": "Microsoft", "legal_name": "MICROSOFT CORP", "jurisdiction": "US"}
    assert graph_mod._search_name(state) == "Microsoft"
    assert graph_mod._legal_name(state) == "MICROSOFT CORP"
    assert graph_mod._research_country(state) == "US"
    assert state["company_name"] == "microsoft"  # original input untouched


def test_privacy_filter_records_original_input():
    node = graph_mod._build_langgraph(attempt_no=1).get_graph().nodes["privacy_filter"].data
    out = node.invoke({"company_name": "Acme", "country": "GB", "supplied_website": "https://acme.example",
                       "lead_email": "ceo@acme.example"})
    assert out["privacy_scrubbed"] is True
    assert out["original_input"]["company_name"] == "Acme" and "lead_email" not in out["original_input"]


def test_entity_resolution_skips_external_discovery_without_privacy_filter(monkeypatch):
    calls = {}

    def fake_resolve(_db, **kw):
        calls.update(kw)
        return EntityResolutionResult(status="UNRESOLVED")

    class _DB:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def scalar(self, *_a, **_k):
            return None

        def expire_all(self):
            pass

        def add(self, *_a):
            pass

        def commit(self):
            pass

    monkeypatch.setattr(graph_mod, "resolve_company_entity", fake_resolve)
    monkeypatch.setattr(graph_mod, "SessionLocal", lambda: _DB())
    node = graph_mod._build_langgraph(attempt_no=1).get_graph().nodes["entity_resolution"].data
    node.invoke({"job_id": str(uuid.uuid4()), "company_id": str(uuid.uuid4()), "company_name": "Acme", "country": "GB"})
    assert calls["allow_external_discovery"] is False


def test_a7_uses_canonical_cik_instead_of_name_discovery(monkeypatch):
    from app.services.agents import a7_financial
    from app.services.orchestrator.budget_manager import SharedResearchBudget
    from app.services.providers.manager import provider_manager

    seen = {}

    def fake_facts(_db, cik, *_a):
        seen["cik"] = cik
        return {"provider_failure": "stubbed"}

    monkeypatch.setattr(a7_financial, "_fetch_sec_company_facts", fake_facts)
    monkeypatch.setattr(a7_financial, "search_web_public", lambda *_a, **_k: (_ for _ in ()).throw(SearchUnavailable("off")))
    monkeypatch.setattr(provider_manager, "get_cached", lambda *_a, **_k: None)
    monkeypatch.setattr(provider_manager, "put_cached", lambda *_a, **_k: None)
    monkeypatch.setattr(provider_manager, "finalize_reservation", lambda *_a, **_k: None)
    rep, *_ = a7_financial.run_a7_financial_investigator(
        _Stub(), company_id=uuid.uuid4(), job_id=uuid.uuid4(), company_name="MICROSOFT CORP", country="US",
        website_report=WebsiteReport(domain="microsoft.com"), legal_report=LegalReport(country="US", coverage_status="COVERED"),
        reputation_report=ReputationReport(), business_report=BusinessActivityReport(), budget=SharedResearchBudget(depth="quick"),
        canonical_entity={"sec_cik": "789019", "legal_name": "MICROSOFT CORP"},
    )
    assert seen["cik"] == "789019"
    assert any("provider failure" in lim.lower() for lim in rep.limitations)


def test_website_ranking_prefers_jurisdiction_and_generic_domains_over_foreign_cctlds(monkeypatch):
    sites = ("https://www.itesco.cz", "https://www.itesco.sk", "https://www.tesco.com", "https://www.tesco.ie", "https://www.tescoplc.com")
    k = _knowledge("Tesco", sites=sites, country_iso=("GB",))
    res, fetched = _resolve(monkeypatch, name="Tesco", country="GB",
                            discovery=lambda *_a, **_k: {"selected": k, "candidates": [k]},
                            pages={"tescoplc.com": _page("https://www.tescoplc.com", "Tesco PLC", "Tesco PLC corporate site.")})
    order = [v.registered_domain for v in res.website_validations]
    assert order[:2] == ["tesco.com", "tescoplc.com"]
    assert set(order[-2:]) == {"itesco.cz", "itesco.sk"}  # other countries' ccTLDs ranked last
    assert all("Not attempted" in v.reason for v in res.website_validations[2:])
    assert res.canonical_entity.official_domain == "tescoplc.com"  # first candidate unreachable, second validated
