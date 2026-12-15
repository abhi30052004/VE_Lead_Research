"""Regression tests for the first improvement batch (docs/IMPLEMENTATION_PROGRESS.md). No DB or network."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest

from app.core import bootstrap
from app.core.config import DEV_DEMO_PASSWORD_HASH, Settings, get_settings
from app.core.security import verify_password
from app.db.models import User
from app.schemas.reports import ReportMetadata
from app.schemas.research import LegalReport, ReputationReport, WebsiteReport
from app.services.pipeline import curator, fact_checker
from app.services.pipeline.identity import countries_named_in, names_match
from app.services.pipeline.normalization import normalize_company_name
from app.services.providers import archive, search
from app.services.providers.crawl import CrawledPage
from app.services.providers.manager import provider_manager

NEON = {
    "database_url": "postgresql://u:p@ep-x-pooler.neon.tech/d",
    "direct_database_url": "postgresql://u:p@ep-x.neon.tech/d",
}


class StubDB:
    """Returns one preset row for User lookups and records additions."""

    def __init__(self, row=None):
        self.row, self.added = row, []

    def scalar(self, *_a, **_k):
        return self.row

    def add(self, obj):
        self.added.append(obj)

    def flush(self):
        pass


# --- Security ---------------------------------------------------------------


@pytest.mark.parametrize("env", ["production", "staging"])
@pytest.mark.parametrize("demo", [{}, {"demo_mode": False}, {"demo_mode": True}])
def test_public_default_password_is_never_configured_outside_dev(env, demo):
    s = Settings(_env_file=None, app_env=env, **NEON, **demo)
    assert s.demo_admin_password_hash == ""
    assert s.demo_login_enabled is False


def test_custom_admin_hash_is_kept_in_production():
    s = Settings(_env_file=None, app_env="production", demo_admin_password_hash="$argon2id$custom", **NEON)
    assert s.demo_admin_password_hash == "$argon2id$custom"


def _bootstrap(monkeypatch, row=None, **kw):
    monkeypatch.setattr(bootstrap, "get_settings", lambda: Settings(_env_file=None, bootstrap_admin_token="", **NEON, **kw))
    db = StubDB(row)
    bootstrap.ensure_bootstrap_admin(db)
    return db


def test_bootstrap_seeds_no_password_in_production(monkeypatch):
    db = _bootstrap(monkeypatch, app_env="production")
    user = next(o for o in db.added if isinstance(o, User))
    assert user.password_hash is None and user.role == "admin"


def test_bootstrap_with_blank_hash_does_not_crash_or_use_default(monkeypatch):
    db = _bootstrap(monkeypatch, app_env="development", demo_admin_password_hash="")
    assert next(o for o in db.added if isinstance(o, User)).password_hash is None


def test_bootstrap_keeps_local_demo_login(monkeypatch):
    db = _bootstrap(monkeypatch, app_env="development", demo_mode=True)
    assert verify_password("admin123", next(o for o in db.added if isinstance(o, User)).password_hash)


def test_bootstrap_warns_about_existing_default_password_without_changing_it(monkeypatch):
    messages: list[str] = []
    monkeypatch.setattr(bootstrap.logger, "critical", lambda m, *_a: messages.append(m))
    row = SimpleNamespace(id=uuid.uuid4(), username="admin", password_hash=DEV_DEMO_PASSWORD_HASH, role="admin")
    _bootstrap(monkeypatch, row=row, app_env="production")
    assert row.password_hash == DEV_DEMO_PASSWORD_HASH
    assert messages and "public default password" in messages[0]


def test_cors_has_no_wildcard_host_by_default():
    assert Settings(_env_file=None).cors_origin_regex == ""


# --- Identity ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("ZOHO CORPORATION PRIVATE LIMITED", "zoho"),
        ("Acme Company Pvt Ltd", "acme"),
        ("Infosys Private Limited", "infosys"),
        ("Private Company Ltd", "private"),
        ("Private Capital Partners LLP", "private capital partners"),
    ],
)
def test_private_limited_suffix_chains(raw, expected):
    assert normalize_company_name(raw) == expected


def test_zoho_registry_name_matches_brand():
    assert names_match("Zoho Corporation", "ZOHO CORPORATION PRIVATE LIMITED")


def test_countries_named_in_uses_whole_words():
    assert countries_named_in("1 Main St, Indianapolis, Indiana") == set()
    assert countries_named_in("Friedrichstr. 1, Berlin, Germany") == {"DE"}


def _country_conflicts(lead_country: str, address: str):
    from app.schemas.research import BusinessActivityReport
    from app.services.pipeline.cross_verifier import run_cross_verification

    out = run_cross_verification(
        lead_company_name="Acme", lead_website="", lead_email="", lead_country=lead_country, lead_industry=None,
        website_report=WebsiteReport(supplied_url="", domain="", reachable=False),
        legal_report=LegalReport(country="X", coverage_status="COVERED", match_found=True, legal_name="Acme", registered_address=address),
        reputation_report=ReputationReport(), business_report=BusinessActivityReport(),
    )
    return [c for c in out if c.field == "country"]


@pytest.mark.parametrize(
    ("lead", "address", "conflict"),
    [
        ("DE", "Friedrichstr. 1, Berlin, Germany", False),
        ("Germany", "Friedrichstr. 1, Berlin, Germany", False),
        ("SG", "1 Raffles Place, Singapore", False),
        ("WORLDWIDE", "1 Raffles Place, Singapore", False),
        ("US", "12 India Street, Boston, MA, US", False),
        ("US", "100 King Street, Wilmington, DE", False),
        ("DE", "1 Raffles Place, Singapore", True),
        ("US", "10 High Street, Leeds, United Kingdom", True),
    ],
)
def test_country_conflicts(lead, address, conflict):
    assert bool(_country_conflicts(lead, address)) is conflict


# --- Source enrichment ------------------------------------------------------


def _source(url: str) -> curator.CuratedSource:
    return curator.CuratedSource(
        category="reputation", title="t", url=url, normalized_url=url, snippet="short", source_type="search_tavily",
        is_primary_source=False, relevance_score=0.8, content_hash="h",
    )


def _page(url: str, **kw) -> CrawledPage:
    return CrawledPage(**{"url": url, "final_url": url, "status_code": 200, "title": "t", "text": "Full article text " * 20, **kw})


def test_enrichment_fetches_pages_with_the_real_signature(monkeypatch):
    monkeypatch.setattr(curator, "validate_url_ssrf", lambda u: u)
    calls = []

    def fake(db, url, *, job_id=None, http_client=None, robots_cache=None):
        calls.append((db, url, job_id))
        return _page(url)

    monkeypatch.setattr(curator, "fetch_page", fake)
    jid = uuid.uuid4()
    src = _source("https://news.example/a")
    curator.enrich_curated_sources("db", [src], job_id=jid)
    assert calls == [("db", "https://news.example/a", jid)]
    assert src.enriched and src.snippet.startswith("Full article text")


@pytest.mark.parametrize("url", [
    "https://www.linkedin.com/company/acme", "https://facebook.com/acme", "https://www.glassdoor.com/acme",
    "https://maps.google.com/acme", "https://www.trustpilot.com/review/acme",
])
def test_enrichment_never_fetches_restricted_platforms(monkeypatch, url):
    monkeypatch.setattr(curator, "validate_url_ssrf", lambda u: u)
    monkeypatch.setattr(curator, "fetch_page", lambda *_a, **_k: pytest.fail("restricted platform fetched"))
    src = _source(url)
    curator.enrich_curated_sources(None, [src])
    assert not src.enriched


def test_enrichment_handles_missing_blocked_and_redirected_pages(monkeypatch):
    monkeypatch.setattr(curator, "validate_url_ssrf", lambda u: u)
    pages = iter([None, _page("https://b.example", page_status="BLOCKED"), _page("https://c.example", final_url="https://linkedin.com/x")])
    monkeypatch.setattr(curator, "fetch_page", lambda *_a, **_k: next(pages))
    sources = [_source(f"https://{h}.example") for h in "abc"]
    curator.enrich_curated_sources(None, sources)
    assert not any(s.enriched for s in sources)


def test_enrichment_attempts_are_bounded(monkeypatch):
    monkeypatch.setattr(curator, "validate_url_ssrf", lambda u: u)
    calls = []
    monkeypatch.setattr(curator, "fetch_page", lambda _db, url, **_k: calls.append(url))
    curator.enrich_curated_sources(None, [_source(f"https://s{i}.example") for i in range(10)], max_enrich=2)
    assert len(calls) == 4


# --- LLM context and reporting ----------------------------------------------


def test_planner_passes_db_and_job_to_llm(monkeypatch):
    from app.schemas.research import EntityResolutionResult
    from app.services.orchestrator import research_planner

    seen = {}

    def fake(**kw):
        seen.update(kw)
        return SimpleNamespace(available=False, parsed=None)

    monkeypatch.setattr(research_planner.llm_manager, "generate_structured", fake)
    # Deep depth plans six searches; leave room for a refined one whatever the local .env says.
    monkeypatch.setattr(get_settings(), "max_search_calls_per_job", 12)
    db, jid = StubDB(), uuid.uuid4()
    research_planner.create_research_plan(
        db, company_id=uuid.uuid4(), job_id=jid, company_name="Acme", country="US", industry=None, depth="deep",
        entity_resolution=EntityResolutionResult(status="UNRESOLVED"),
    )
    assert seen["db"] is db and seen["job_id"] == jid


@pytest.mark.parametrize(("confirmed", "configured"), [("false", False), ("true", True)])
def test_groq_status_reports_actual_availability(monkeypatch, confirmed, configured):
    from app.services.llm import LLMManager

    for key, value in {"LLM_PROVIDER": "groq", "GROQ_API_KEY": "test-key", "GROQ_FREE_TIER_ENABLED": "true",
                       "GROQ_FREE_ALLOWANCE_CONFIRMED": confirmed}.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    try:
        status = LLMManager().status_summary()
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
    assert status["groq_configured"] is configured
    assert status["groq_api_key_present"] is True
    assert (status["groq_unavailable_reason"] is None) is configured


@pytest.mark.parametrize("passed", [True, False])
def test_fact_check_keeps_outcome_and_provider_failures(monkeypatch, passed):
    meta = ReportMetadata(research_date=datetime.now(timezone.utc), research_outcome="SUPPORTED", provider_failures=["gdelt: timeout"])
    report = SimpleNamespace(research_metadata=meta, limitations=[])
    monkeypatch.setattr(
        fact_checker, "run_final_fact_check",
        lambda *_a, **_k: SimpleNamespace(passed=passed, report=report, issues=[] if passed else ["x"], retries_used=0),
    )
    out = fact_checker.fact_check_and_repair_report(lambda *_a: report, evidence_items=[], company_id="c")
    result = out.report.research_metadata
    assert result.research_outcome == "SUPPORTED"
    assert result.provider_failures == ["gdelt: timeout"]
    assert result.fact_check_passed is passed
    assert result.completion_status == ("COMPLETED" if passed else "PARTIAL")


# --- Search -----------------------------------------------------------------


def _ddg(monkeypatch, html: str):
    real = httpx.Client

    def client(**kw):
        kw.pop("event_hooks", None)
        return real(transport=httpx.MockTransport(lambda _r: httpx.Response(200, text=html)), **kw)

    monkeypatch.setattr(search.httpx, "Client", client)
    return search._search_duckduckgo_html("q", 5, 5)


def test_duckduckgo_zero_results_is_not_a_failure(monkeypatch):
    assert _ddg(monkeypatch, '<div class="result result--no-result"><div class="no-results">No results.</div></div>') == []


def test_duckduckgo_unparseable_results_is_a_failure(monkeypatch):
    with pytest.raises(search.SearchUnavailable):
        _ddg(monkeypatch, '<div class="result"><a class="renamed" href="https://a.example">A</a></div>')


def test_search_returns_empty_list_for_genuine_zero_results(monkeypatch):
    monkeypatch.setattr(provider_manager, "get_cached", lambda *_a, **_k: None)
    monkeypatch.setattr(provider_manager, "put_cached", lambda *_a, **_k: pytest.fail("empty result cached"))
    monkeypatch.setattr(provider_manager, "is_provider_configured", lambda p: p == "duckduckgo")
    monkeypatch.setattr(provider_manager, "reserve_quota", lambda *_a, **_k: object())
    monkeypatch.setattr(provider_manager, "finalize_reservation", lambda *_a, **_k: None)
    monkeypatch.setattr(provider_manager, "execute_with_policy", lambda _p, fn, **_k: fn())
    monkeypatch.setattr(search, "_search_duckduckgo_html", lambda *_a: [])
    assert search.search_web_public(None, "acme") == []


# --- Risk, coverage and archive ---------------------------------------------


def _risk_flags(**kw):
    from app.schemas.research import BusinessActivityReport
    from app.services.agents.a5_risk import run_a5_risk_investigator

    report, *_ = run_a5_risk_investigator(
        StubDB(), company_id=uuid.uuid4(), job_id=uuid.uuid4(), lead_email="",
        website_report=WebsiteReport(supplied_url="https://a.example", domain="a.example", reachable=False, **kw),
        legal_report=LegalReport(country="US", coverage_status="NOT_COVERED"),
        reputation_report=ReputationReport(), business_report=BusinessActivityReport(), conflicts=[], valid_evidence_ids=set(),
    )
    return [f for f in report.flags if f.category == "website_authenticity"]


def test_technical_failure_is_uncertainty_not_negative_evidence():
    flags = _risk_flags(failure_classification="TECHNICAL_FAILURE", access_status="INACCESSIBLE", dns_resolved=True)
    assert flags and all(f.signal_type == "TECHNICAL_UNCERTAINTY" and f.severity == "LOW" for f in flags)


def test_unresolved_domain_is_still_negative_evidence():
    flags = _risk_flags(failure_classification="CONFIRMED_NEGATIVE", access_status="INACCESSIBLE", dns_resolved=False)
    assert any(f.signal_type == "NEGATIVE_EVIDENCE" for f in flags)


@pytest.mark.parametrize(("available", "points"), [(False, 0.0), (True, 15.0)])
def test_reputation_coverage_requires_a_completed_search(available, points):
    from app.schemas.research import BusinessActivityReport, OpportunityReport, RiskReport
    from app.services.pipeline.scoring import compute_deterministic_scores

    def coverage(reputation):
        return compute_deterministic_scores(
            lead_email="", website_report=WebsiteReport(supplied_url="", domain="", reachable=False),
            legal_report=LegalReport(country="US", coverage_status="NOT_COVERED"), reputation_report=reputation,
            business_report=BusinessActivityReport(), risk_report=RiskReport(), opportunity_report=OpportunityReport(),
            conflicts=[], total_evidence_count=0,
        ).research_coverage

    base = coverage(ReputationReport(search_available=False))
    assert coverage(ReputationReport(search_available=available, public_reviews_summary="text")) - base == points


def test_commoncrawl_collection_list_is_cached(monkeypatch):
    monkeypatch.setenv("ENABLE_HISTORICAL_CHECKS", "true")
    get_settings.cache_clear()
    writes = {}
    monkeypatch.setattr(provider_manager, "get_cached", lambda *_a, **_k: None)
    monkeypatch.setattr(provider_manager, "put_cached", lambda _db, prov, key, _url, content, *_a, **_k: writes.update({(prov, key): content}))
    monkeypatch.setattr(provider_manager, "reserve_quota", lambda *_a, **_k: object())
    monkeypatch.setattr(provider_manager, "finalize_reservation", lambda *_a, **_k: None)
    monkeypatch.setattr(archive, "_fetch_wayback_status", lambda *_a: {"available": False})
    real = httpx.Client

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/collinfo.json":
            return httpx.Response(200, json=[{"id": "CC-1", "cdx-api": "https://index.commoncrawl.org/CC-1-index"}])
        return httpx.Response(404)

    monkeypatch.setattr(archive.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    try:
        archive.check_historical_website(None, "acme.example")
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
    assert writes[("commoncrawl", "__collinfo__")]["collections"][0]["id"] == "CC-1"
