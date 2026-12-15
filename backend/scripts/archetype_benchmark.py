"""11-archetype pipeline benchmark with mocked providers and no database or network.

Measures pipeline logic only. It is not evidence of real-world research accuracy.
Run from backend/: python scripts/archetype_benchmark.py
Set BENCHMARK_BACKEND_DIR to measure another checkout with the same fixtures.
"""
from __future__ import annotations

import json
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

REPO_BACKEND = Path(os.environ.get("BENCHMARK_BACKEND_DIR") or Path(__file__).resolve().parents[1])
sys.path.insert(0, str(REPO_BACKEND))

os.environ["APP_ENV"] = "test"
os.environ["LLM_PROVIDER"] = "disabled"
os.environ["FREE_ONLY_MODE"] = "true"
os.environ["ALLOW_PAID_PROVIDERS"] = "false"
for _key in ("DATABASE_URL", "DIRECT_DATABASE_URL", "TEST_DATABASE_URL", "TEST_DIRECT_DATABASE_URL"):
    os.environ[_key] = ""

from app.db.models import Company, Conflict, Evidence, ResearchJob, Scorecard, TriageDecision
from app.schemas.research import (
    BusinessActivityReport,
    FinancialReport,
    LegalReport,
    OpportunityReport,
    RegulatoryNewsReport,
    ReputationReport,
    RiskReport,
    WebsiteReport,
)
from app.services.agents.a1_website import run_a1_website_investigator
from app.services.agents.a2_legal import run_a2_legal_investigator
from app.services.agents.a3_reputation import run_a3_reputation_investigator
from app.services.agents.a4_business import run_a4_business_investigator
from app.services.agents.a5_risk import run_a5_risk_investigator
from app.services.agents.a6_opportunity import run_a6_opportunity_investigator
from app.services.agents.a7_financial import run_a7_financial_investigator
from app.services.agents.a8_regulatory import run_a8_regulatory_investigator
from app.services.orchestrator import entity_resolver as er
from app.services.pipeline.claim_verifier import verify_and_extract_claims
from app.services.pipeline.cross_verifier import run_cross_verification
from app.services.pipeline.curator import collect_and_curate_job_evidence
from app.services.pipeline.fact_checker import run_final_fact_check
from app.services.pipeline.report_content import build_company_report
from app.services.pipeline.scoring import compute_deterministic_scores
from app.services.pipeline.triage import evaluate_triage
from app.services.providers.crawl import CrawledPage
from app.services.providers.domain import DomainIntel
from app.services.providers.registry import RegistryLookupResult
from app.services.providers.search import SearchHit, SearchUnavailable


class _StubResult:
    def __init__(self, items):
        self._items = items

    def all(self):
        return list(self._items)


class _StubSession:
    def __init__(self) -> None:
        self.added: list[object] = []

    def add(self, obj: object) -> None:
        if getattr(obj, "id", None) is None:
            setattr(obj, "id", uuid.uuid4())
        if isinstance(obj, Evidence) and getattr(obj, "retrieved_at", None) is None:
            obj.retrieved_at = datetime.now(timezone.utc)
        self.added.append(obj)

    def flush(self) -> None:
        pass

    def commit(self) -> None:
        pass

    def scalar(self, *_a, **_k):
        return None

    def scalars(self, *_a, **_k):
        evs = [o for o in self.added if isinstance(o, Evidence)]
        return _StubResult(evs)


def _page(url: str, title: str, text: str, *, status: int = 200, links: list[str] | None = None, social: dict | None = None, json_ld: dict | None = None):
    return CrawledPage(
        url=url,
        final_url=url,
        status_code=status,
        title=title,
        text=text,
        relevant_links=links or [],
        social_links=social or {},
        json_ld_org=json_ld or {},
        content_hash=f"hash-{abs(hash(url + text))}",
    )


def _reg(**kw) -> RegistryLookupResult:
    base = dict(registry_name="GLEIF", country="US", coverage_status="COVERED", match_found=False)
    base.update(kw)
    return RegistryLookupResult(**base)


ARCHETYPES = [
    {
        "id": "large_public_domain",
        "archetype": "Large public company (domain input)",
        "name": "Microsoft Corporation",
        "website": "https://www.microsoft.com",
        "email": "investor@microsoft.com",
        "country": "US",
        "expected_domain": "microsoft.com",
        "expected_legal": "MICROSOFT CORP",
        "expected_resolved": True,
        "wd": {"qid": "Q2283", "name": "Microsoft", "aliases": ["Microsoft Corporation"], "legal_names": ["Microsoft Corporation"], "websites": ["https://www.microsoft.com"], "country_iso": ["US"], "cik": ["0000789019"], "lei": ["INR2EJN1ERAN0W5ZP974"], "eligible": True, "rank": 9.0, "source_url": "https://www.wikidata.org/wiki/Q2283"},
        "reg": _reg(registry_name="SEC_EDGAR", country="US", coverage_status="COVERED", match_found=True, legal_name="MICROSOFT CORP", registration_number="0000789019", legal_status="Active", company_active=True, incorporation_date="1981-06-25", match_confidence=0.98, source_url="https://www.sec.gov/edgar/browse/?CIK=0000789019"),
        "domain_intel": DomainIntel(domain="microsoft.com", dns_resolved=True, tls_valid=True, domain_age_days=12000, rdap_server="rdap.verisign.com"),
        "pages": {
            "microsoft.com": _page("https://www.microsoft.com", "Microsoft - Official Home Page", "Microsoft Corporation develops cloud computing, Azure AI, productivity software, and enterprise engineering solutions. Copyright Microsoft Corporation 2026.", social={"linkedin": "https://www.linkedin.com/company/microsoft", "github": "https://github.com/microsoft"}, json_ld={"name": "Microsoft Corporation", "sameAs": ["https://www.linkedin.com/company/microsoft"]}),
        },
        "search_hits": [SearchHit(title="Microsoft Azure Cloud Services", url="https://azure.microsoft.com/en-us/", snippet="Microsoft Corporation cloud platform.", provider="duckduckgo")],
    },
    {
        "id": "private_company",
        "archetype": "Private company",
        "name": "Stripe, Inc.",
        "website": "https://stripe.com",
        "email": "sales@stripe.com",
        "country": "US",
        "expected_domain": "stripe.com",
        "expected_legal": "Stripe, Inc.",
        "expected_resolved": True,
        "wd": {"qid": "Q21020031", "name": "Stripe", "aliases": ["Stripe, Inc."], "legal_names": ["Stripe, Inc."], "websites": ["https://stripe.com"], "country_iso": ["US"], "eligible": True, "rank": 8.0, "source_url": "https://www.wikidata.org/wiki/Q21020031"},
        "reg": _reg(registry_name="GLEIF", country="US", coverage_status="COVERED", match_found=True, legal_name="Stripe, Inc.", registration_number="549300STRIPE00001", legal_status="Active", company_active=True, incorporation_date="2010-01-01", match_confidence=0.92, source_url="https://search.gleif.org/#/record/549300STRIPE00001"),
        "domain_intel": DomainIntel(domain="stripe.com", dns_resolved=True, tls_valid=True, domain_age_days=5500, rdap_server="rdap.verisign.com"),
        "pages": {
            "stripe.com": _page("https://stripe.com", "Stripe | Financial Infrastructure for the Internet", "Stripe, Inc. provides payments processing, billing, and API infrastructure for internet businesses. Copyright Stripe, Inc.", social={"github": "https://github.com/stripe", "linkedin": "https://www.linkedin.com/company/stripe"}, json_ld={"name": "Stripe, Inc."}),
        },
        "search_hits": [SearchHit(title="Stripe Careers", url="https://stripe.com/jobs", snippet="Stripe, Inc. engineering and product hiring.", provider="duckduckgo")],
    },
    {
        "id": "indian_name_only",
        "archetype": "Indian company (name-only input)",
        "name": "Tata Consultancy Services",
        "website": None,
        "email": "",
        "country": "IN",
        "expected_domain": "tcs.com",
        "expected_legal": "TATA CONSULTANCY SERVICES LIMITED",
        "expected_resolved": True,
        "wd": {"qid": "Q1749257", "name": "Tata Consultancy Services", "aliases": ["TCS"], "legal_names": ["Tata Consultancy Services Limited"], "websites": ["https://www.tcs.com"], "country_iso": ["IN"], "lei": ["335800TCSLEI000001"], "eligible": True, "rank": 9.0, "source_url": "https://www.wikidata.org/wiki/Q1749257"},
        "reg": _reg(registry_name="GLEIF", country="IN", coverage_status="COVERED", match_found=True, legal_name="TATA CONSULTANCY SERVICES LIMITED", registration_number="335800TCSLEI000001", legal_status="Active", company_active=True, incorporation_date="1995-01-19", match_confidence=0.95, source_url="https://search.gleif.org/#/record/335800TCSLEI000001"),
        "domain_intel": DomainIntel(domain="tcs.com", dns_resolved=True, tls_valid=True, domain_age_days=10000, rdap_server="rdap.verisign.com"),
        "pages": {
            "tcs.com": _page("https://www.tcs.com", "Tata Consultancy Services: IT Services & Consulting", "Tata Consultancy Services Limited delivers IT services, consulting, cloud transformation, and enterprise software worldwide. Copyright Tata Consultancy Services.", social={"linkedin": "https://www.linkedin.com/company/tata-consultancy-services"}, json_ld={"name": "Tata Consultancy Services"}),
        },
        "search_hits": [SearchHit(title="Tata Consultancy Services Official", url="https://www.tcs.com/", snippet="Tata Consultancy Services IT consulting.", provider="duckduckgo")],
    },
    {
        "id": "international_uk",
        "archetype": "International company (UK)",
        "name": "Tesco PLC",
        "website": "https://www.tescoplc.com",
        "email": "ir@tescoplc.com",
        "country": "GB",
        "expected_domain": "tescoplc.com",
        "expected_legal": "TESCO PLC",
        "expected_resolved": True,
        "wd": {"qid": "Q487494", "name": "Tesco", "aliases": ["Tesco PLC"], "legal_names": ["Tesco PLC"], "websites": ["https://www.tescoplc.com"], "country_iso": ["GB"], "lei": ["2138002P5RNKC5W2JZ46"], "eligible": True, "rank": 9.0, "source_url": "https://www.wikidata.org/wiki/Q487494"},
        "reg": _reg(registry_name="COMPANIES_HOUSE", country="GB", coverage_status="COVERED", match_found=True, legal_name="TESCO PLC", registration_number="00445790", legal_status="active", company_active=True, incorporation_date="1947-11-27", match_confidence=0.98, source_url="https://find-and-update.company-information.service.gov.uk/company/00445790"),
        "domain_intel": DomainIntel(domain="tescoplc.com", dns_resolved=True, tls_valid=True, domain_age_days=8000, rdap_server="rdap.verisign.com"),
        "pages": {
            "tescoplc.com": _page("https://www.tescoplc.com", "Tesco PLC - Official Corporate Website", "Tesco PLC is a multinational groceries and general merchandise retailer headquartered in Welwyn Garden City, UK. Copyright Tesco PLC.", social={"linkedin": "https://www.linkedin.com/company/tesco"}, json_ld={"name": "Tesco PLC"}),
        },
        "search_hits": [],
    },
    {
        "id": "small_business",
        "archetype": "Small business",
        "name": "BrightSpark Web Studio Ltd",
        "website": "https://brightsparkstudio.co.uk",
        "email": "hello@brightsparkstudio.co.uk",
        "country": "GB",
        "expected_domain": "brightsparkstudio.co.uk",
        "expected_legal": "BRIGHTSPARK WEB STUDIO LTD",
        "expected_resolved": True,
        "wd": None,
        "reg": _reg(registry_name="COMPANIES_HOUSE", country="GB", coverage_status="COVERED", match_found=True, legal_name="BRIGHTSPARK WEB STUDIO LTD", registration_number="12345678", legal_status="active", company_active=True, incorporation_date="2020-03-15", match_confidence=0.93, source_url="https://find-and-update.company-information.service.gov.uk/company/12345678"),
        "domain_intel": DomainIntel(domain="brightsparkstudio.co.uk", dns_resolved=True, tls_valid=True, domain_age_days=1600, rdap_server="rdap.nominet.uk"),
        "pages": {
            "brightsparkstudio.co.uk": _page("https://brightsparkstudio.co.uk", "BrightSpark Web Studio - Custom React & Web Development", "BrightSpark Web Studio Ltd builds custom web apps, Shopify stores, and digital marketing websites for UK SMEs. Copyright BrightSpark Web Studio Ltd.", json_ld={"name": "BrightSpark Web Studio Ltd"}),
        },
        "search_hits": [],
    },
    {
        "id": "similar_names_ambiguous",
        "archetype": "Companies with similar names",
        "name": "Apex Solutions",
        "website": None,
        "email": "",
        "country": "US",
        "expected_domain": None,
        "expected_legal": None,
        "expected_resolved": False,
        "wd": None,
        "reg": _reg(registry_name="GLEIF", country="US", coverage_status="COVERED", match_found=False, lookup_outcome="AMBIGUOUS_MATCH", match_reasoning="Multiple distinct entities named Apex Solutions exist across jurisdictions."),
        "domain_intel": DomainIntel(domain="", dns_resolved=False),
        "pages": {},
        "search_hits": [
            SearchHit(title="Apex Solutions Inc", url="https://apexsolutions-us.example.com/", snippet="Apex Solutions Inc IT staffing.", provider="duckduckgo"),
            SearchHit(title="Apex Solutions Group", url="https://apexsolutions-eu.example.org/", snippet="Apex Solutions Group consulting.", provider="duckduckgo"),
        ],
    },
    {
        "id": "limited_presence_restricted",
        "archetype": "Limited online presence (restricted)",
        "name": "Stealth Foundry Private Limited",
        "website": "https://stealthfoundry.in",
        "email": "founder@gmail.com",
        "country": "IN",
        "expected_domain": "stealthfoundry.in",
        "expected_legal": None,
        "expected_resolved": False,
        "wd": None,
        "reg": _reg(registry_name="MCA_INDIA", country="IN", coverage_status="NOT_COVERED", match_found=False, lookup_outcome="REGISTRY_UNAVAILABLE"),
        "domain_intel": DomainIntel(domain="stealthfoundry.in", dns_resolved=True, tls_valid=True, domain_age_days=240, rdap_server="rdap.registry.in"),
        "pages": {
            "stealthfoundry.in": CrawledPage(url="https://stealthfoundry.in", final_url="https://stealthfoundry.in", status_code=403, page_status="ACCESS_RESTRICTED", error_detail="HTTP 403 Forbidden", text="", title=""),
        },
        "search_hits": [],
    },
    {
        "id": "invalid_nonexistent",
        "archetype": "Invalid or nonexistent company",
        "name": "Nonexistent Fake Corp XYZ 999",
        "website": "https://nonexistent-xyz-999.invalid",
        "email": "",
        "country": "US",
        "expected_domain": None,
        "expected_legal": None,
        "expected_resolved": False,
        "wd": None,
        "reg": _reg(registry_name="SEC_EDGAR", country="US", coverage_status="COVERED", match_found=False, lookup_outcome="NOT_FOUND"),
        "domain_intel": DomainIntel(domain="nonexistent-xyz-999.invalid", dns_resolved=False),
        "pages": {},
        "search_hits": [],
    },
    {
        "id": "name_only_zoho",
        "archetype": "Company name-only input",
        "name": "Zoho Corporation",
        "website": None,
        "email": "",
        "country": "IN",
        "expected_domain": "zoho.com",
        "expected_legal": "ZOHO CORPORATION PRIVATE LIMITED",
        "expected_resolved": True,
        "wd": {"qid": "Q8073482", "name": "Zoho Corporation", "aliases": ["Zoho"], "legal_names": ["Zoho Corporation"], "websites": ["https://www.zoho.com"], "country_iso": ["IN"], "eligible": True, "rank": 8.5, "source_url": "https://www.wikidata.org/wiki/Q8073482"},
        "reg": _reg(registry_name="GLEIF", country="IN", coverage_status="COVERED", match_found=True, legal_name="ZOHO CORPORATION PRIVATE LIMITED", registration_number="335800ZOHOCORP0001", legal_status="Active", company_active=True, incorporation_date="1996-03-17", match_confidence=0.92, source_url="https://search.gleif.org/#/record/335800ZOHOCORP0001"),
        "domain_intel": DomainIntel(domain="zoho.com", dns_resolved=True, tls_valid=True, domain_age_days=9500, rdap_server="rdap.verisign.com"),
        "pages": {
            "zoho.com": _page("https://www.zoho.com", "Zoho | Cloud Software Suite for Businesses", "Zoho Corporation offers CRM, ERP, email, and workplace SaaS applications for businesses worldwide. Copyright Zoho Corporation.", social={"linkedin": "https://www.linkedin.com/company/zoho"}, json_ld={"name": "Zoho Corporation"}),
        },
        "search_hits": [],
    },
    {
        "id": "domain_input_atlassian",
        "archetype": "Company domain input",
        "name": "Atlassian",
        "website": "https://www.atlassian.com",
        "email": "info@atlassian.com",
        "country": "AU",
        "expected_domain": "atlassian.com",
        "expected_legal": "ATLASSIAN CORPORATION",
        "expected_resolved": True,
        "wd": {"qid": "Q757435", "name": "Atlassian", "aliases": ["Atlassian Corporation"], "legal_names": ["Atlassian Corporation"], "websites": ["https://www.atlassian.com"], "country_iso": ["AU", "US"], "eligible": True, "rank": 8.5, "source_url": "https://www.wikidata.org/wiki/Q757435"},
        "reg": _reg(registry_name="ABR_AU", country="AU", coverage_status="COVERED", match_found=True, legal_name="ATLASSIAN CORPORATION", registration_number="53102443916", legal_status="Active", company_active=True, incorporation_date="2002-10-01", match_confidence=0.94, source_url="https://abr.business.gov.au/ABN/View/53102443916"),
        "domain_intel": DomainIntel(domain="atlassian.com", dns_resolved=True, tls_valid=True, domain_age_days=8500, rdap_server="rdap.verisign.com"),
        "pages": {
            "atlassian.com": _page("https://www.atlassian.com", "Atlassian | Software Development and Collaboration Tools", "Atlassian builds Jira, Confluence, Bitbucket, and agile software development tools. Copyright Atlassian.", social={"github": "https://github.com/atlassian"}, json_ld={"name": "Atlassian"}),
        },
        "search_hits": [],
    },
    {
        "id": "incorrect_domain_input",
        "archetype": "Incorrect domain input",
        "name": "Nvidia Corporation",
        "website": "https://unrelated-bakery.example",
        "email": "ops@nvidia.com",
        "country": "US",
        "expected_domain": "nvidia.com",
        "expected_legal": "NVIDIA CORP",
        "expected_resolved": True,
        "wd": {"qid": "Q182477", "name": "Nvidia", "aliases": ["Nvidia Corporation"], "legal_names": ["Nvidia Corporation"], "websites": ["https://www.nvidia.com"], "country_iso": ["US"], "cik": ["0001045810"], "eligible": True, "rank": 9.0, "source_url": "https://www.wikidata.org/wiki/Q182477"},
        "reg": _reg(registry_name="SEC_EDGAR", country="US", coverage_status="COVERED", match_found=True, legal_name="NVIDIA CORP", registration_number="0001045810", legal_status="Active", company_active=True, incorporation_date="1998-02-24", match_confidence=0.98, source_url="https://www.sec.gov/edgar/browse/?CIK=0001045810"),
        "domain_intel": DomainIntel(domain="nvidia.com", dns_resolved=True, tls_valid=True, domain_age_days=10000, rdap_server="rdap.verisign.com"),
        "pages": {
            "unrelated-bakery.example": _page("https://unrelated-bakery.example", "Sweet Crumb Bakery", "Fresh sourdough bread and pastries in Portland."),
            "nvidia.com": _page("https://www.nvidia.com", "NVIDIA Corporation - Accelerated Computing & AI", "NVIDIA Corporation designs GPUs, CUDA software, and data center AI platforms. Copyright NVIDIA Corporation.", json_ld={"name": "NVIDIA Corporation"}),
        },
        "search_hits": [],
    },
]


def run_archetype_benchmark() -> list[dict]:
    results = []
    for case in ARCHETYPES:
        db = _StubSession()
        company_id = uuid.uuid4()
        job_id = uuid.uuid4()
        agent_times: dict[str, int] = {}
        t_total = time.perf_counter()

        def fake_discover(*_a, **_k):
            # The real provider always returns a description; without it the Wikidata path raises KeyError.
            wd = {"description": "Company", **case["wd"]} if case["wd"] else None
            return {"selected": wd, "candidates": [wd] if wd else []}

        def fake_fetch(_db, url, **_kw):
            for key, pg in case["pages"].items():
                if key in url:
                    return pg
            return None

        def fake_crawl(_db, url, **_kw):
            pg = fake_fetch(_db, url)
            return [pg] if pg else []

        def fake_reg(*_a, **_k):
            return case["reg"]

        def fake_search(_db, query, **_kw):
            if not case["search_hits"]:
                raise SearchUnavailable("no search provider configured")
            return case["search_hits"]

        def fake_domain(*_a, **_kw):
            return case["domain_intel"], 10

        with (
            patch("app.services.orchestrator.entity_resolver.discover_company", fake_discover),
            patch("app.services.orchestrator.entity_resolver.fetch_page", fake_fetch),
            patch("app.services.orchestrator.entity_resolver.lookup_company_registry", fake_reg),
            patch("app.services.orchestrator.entity_resolver.search_web_public", fake_search),
            patch("app.services.agents.a1_website.crawl_company_site", fake_crawl),
            patch("app.services.agents.a1_website.inspect_domain_network", fake_domain),
            patch("app.services.agents.a1_website.get_cached_rdap_bootstrap", lambda *_a, **_k: {}),
            patch("app.services.agents.a1_website.persist_domain_intel", lambda _db, _d, raw, _lat, **_k: raw),
            patch("app.services.agents.a1_website.provider_manager.get_cached", lambda *_a, **_k: None),
            patch("app.services.agents.a1_website.search_web_public", fake_search),
            patch("app.services.agents.a2_legal.lookup_company_registry", fake_reg),
            patch("app.services.agents.a3_reputation.search_web_public", fake_search),
            patch("app.services.agents.a7_financial.search_web_public", fake_search),
            patch("app.services.agents.a8_regulatory.search_web_public", fake_search),
            patch("app.services.agents.a8_regulatory._query_gdelt_doc", lambda *_a, **_k: ([], False)),
        ):
            t0 = time.perf_counter()
            er_res = er.resolve_company_entity(
                db,
                company_id=company_id,
                job_id=job_id,
                company_name=case["name"],
                website=case["website"],
                business_email=case["email"],
                country=case["country"],
            )
            agent_times["ENTITY_RESOLVER"] = int((time.perf_counter() - t0) * 1000)

            target_site = (
                (er_res.canonical_entity.official_website or er_res.resolved_entity.website_url)
                if (
                    er_res.status == "RESOLVED"
                    and er_res.resolved_entity
                    and (not er_res.canonical_entity or er_res.canonical_entity.official_domain_validated)
                )
                else case["website"]
            )

            t0 = time.perf_counter()
            w_rep, pages = run_a1_website_investigator(
                db, company_id=company_id, job_id=job_id, company_name=case["name"], country=case["country"], supplied_website=target_site,
                entity_resolution=er_res,
            )
            agent_times["A1_WEBSITE"] = int((time.perf_counter() - t0) * 1000)

            t0 = time.perf_counter()
            l_rep = run_a2_legal_investigator(
                db, company_id=company_id, job_id=job_id, company_name=case["name"], country=case["country"], website_report=w_rep
            )
            agent_times["A2_LEGAL"] = int((time.perf_counter() - t0) * 1000)

            t0 = time.perf_counter()
            r_rep, _ = run_a3_reputation_investigator(
                db, company_id=company_id, job_id=job_id, company_name=case["name"], country=case["country"], website_report=w_rep
            )
            agent_times["A3_REPUTATION"] = int((time.perf_counter() - t0) * 1000)

            evs = [o for o in db.added if isinstance(o, Evidence)]
            valid_ids = {str(e.id) for e in evs}
            bundle = collect_and_curate_job_evidence(company_name=case["name"], official_domain=w_rep.domain or "", evidence_rows=evs)

            t0 = time.perf_counter()
            b_rep, _, _, _ = run_a4_business_investigator(
                db, company_id=company_id, job_id=job_id, company_name=case["name"], country=case["country"],
                stated_industry="Technology", website_report=w_rep, pages=pages, curated_sources=[], valid_evidence_ids=valid_ids,
                legal_report=l_rep, reputation_report=r_rep,
            )
            agent_times["A4_BUSINESS"] = int((time.perf_counter() - t0) * 1000)

            t0 = time.perf_counter()
            f_rep, _, _, _ = run_a7_financial_investigator(
                db, company_id=company_id, job_id=job_id, company_name=case["name"], country=case["country"],
                website_report=w_rep, legal_report=l_rep, reputation_report=r_rep, business_report=b_rep,
            )
            agent_times["A7_FINANCIAL"] = int((time.perf_counter() - t0) * 1000)

            t0 = time.perf_counter()
            rn_rep, _, _, _ = run_a8_regulatory_investigator(
                db, company_id=company_id, job_id=job_id, company_name=case["name"], country=case["country"],
                website_report=w_rep, legal_report=l_rep,
            )
            agent_times["A8_REGULATORY"] = int((time.perf_counter() - t0) * 1000)

            conflicts = run_cross_verification(
                lead_company_name=case["name"], lead_website=case["website"] or "", lead_email=case["email"],
                lead_country=case["country"], lead_industry="Technology",
                website_report=w_rep, legal_report=l_rep, reputation_report=r_rep, business_report=b_rep,
            )
            claim_sum = verify_and_extract_claims(
                company_name=case["name"], country=case["country"], website_report=w_rep, legal_report=l_rep,
                reputation_report=r_rep, business_report=b_rep, financial_report=f_rep, regulatory_news_report=rn_rep,
                conflicts=conflicts, bundle=bundle,
            )

            t0 = time.perf_counter()
            rk_rep, _, _, _ = run_a5_risk_investigator(
                db, company_id=company_id, job_id=job_id, lead_email=case["email"],
                website_report=w_rep, legal_report=l_rep, reputation_report=r_rep, business_report=b_rep,
                conflicts=conflicts, valid_evidence_ids=valid_ids, financial_report=f_rep, regulatory_news_report=rn_rep,
            )
            agent_times["A5_RISK"] = int((time.perf_counter() - t0) * 1000)

            t0 = time.perf_counter()
            op_rep, _, _, _ = run_a6_opportunity_investigator(
                company_name=case["name"], country=case["country"], website_report=w_rep,
                reputation_report=r_rep, business_report=b_rep, valid_evidence_ids=valid_ids, financial_report=f_rep,
            )
            agent_times["A6_OPPORTUNITY"] = int((time.perf_counter() - t0) * 1000)

            evs = [o for o in db.added if isinstance(o, Evidence)]
            sc = compute_deterministic_scores(
                lead_email=case["email"], website_report=w_rep, legal_report=l_rep, reputation_report=r_rep,
                business_report=b_rep, risk_report=rk_rep, opportunity_report=op_rep, conflicts=conflicts,
                total_evidence_count=len(evs), evidence_items=evs, regulatory_news_report=rn_rep,
            )
            td = evaluate_triage(sc, l_rep, conflicts, risk_report=rk_rep, regulatory_news_report=rn_rep)
            now = datetime.now(timezone.utc)
            comp_obj = Company(id=company_id, name=case["name"], domain=w_rep.domain or "", country=case["country"], industry="Technology")
            job_obj = ResearchJob(id=job_id, status="COMPLETED" if w_rep.reachable else "PARTIAL", created_at=now, started_at=now, completed_at=now)
            job_obj.partial_results = {
                "a1_website": w_rep.model_dump(),
                "a2_legal": l_rep.model_dump(),
                "a3_reputation": r_rep.model_dump(),
                "a4_business": b_rep.model_dump(),
                "a5_risk": rk_rep.model_dump(),
                "a6_opportunity": op_rep.model_dump(),
                "a7_financial": f_rep.model_dump(),
                "a8_regulatory": rn_rep.model_dump(),
                "entity_resolution": er_res.model_dump(),
            }
            rep = build_company_report(
                company=comp_obj, job=job_obj,
                scorecard=Scorecard(identity_confidence=sc.identity_confidence, credibility=sc.credibility, risk=sc.risk, opportunity=sc.opportunity, research_coverage=sc.research_coverage, missing_information=sc.missing_information),
                triage=TriageDecision(tier=td.tier, action=td.action, insufficient_data=td.insufficient_data, is_override=False, rule_fired=td.rule_fired),
                evidence_items=evs, conflicts=[], risk_flags=[],
            )
            fc = run_final_fact_check(rep, evidence_items=evs, company_id=str(company_id))

        unique_urls = {e.normalized_url or e.url for e in evs if e.url}
        verified_claims = [c for c in claim_sum.claims if c.verification_status in ("VERIFIED", "CORROBORATED")]
        unverified_claims = [c for c in claim_sum.claims if c.verification_status == "UNVERIFIED"]
        domain_ok = (w_rep.domain == case["expected_domain"]) if case["expected_domain"] else (not w_rep.reachable)
        legal_ok = (l_rep.legal_name == case["expected_legal"]) if case["expected_legal"] else (not l_rep.match_found)
        results.append({
            "id": case["id"],
            "archetype": case["archetype"],
            "er_status": er_res.status,
            "er_errors": [l for l in er_res.limitations if "discovery unavailable" in l or "lookup unavailable" in l],
            "discovered_domain": w_rep.domain,
            "expected_domain": case["expected_domain"],
            "domain_ok": domain_ok,
            "legal_name": l_rep.legal_name,
            "expected_legal": case["expected_legal"],
            "legal_ok": legal_ok,
            "evidence_total": len(evs),
            "unique_sources": len(unique_urls),
            "duplicate_evidence": len(evs) - len(unique_urls),
            "verified_facts": len(verified_claims),
            "unverified_claims": len(unverified_claims),
            "coverage": sc.research_coverage,
            "triage": td.tier,
            "fact_check_passed": fc.passed,
            "fact_check_issues": len(fc.issues),
            "elapsed_ms": int((time.perf_counter() - t_total) * 1000),
            "agent_times_ms": agent_times,
        })
    return results


if __name__ == "__main__":
    print(json.dumps(run_archetype_benchmark(), indent=2))
