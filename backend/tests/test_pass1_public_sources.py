from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.core.config import get_settings
from app.schemas.reports import CompanyReport
from app.schemas.research import (
    BusinessActivityReport,
    LegalReport,
    OpportunityReport,
    ReputationReport,
    RiskReport,
    SocialProfileOut,
    WebsiteReport,
)
from app.services.agents.a3_reputation import run_a3_reputation_investigator
from app.services.orchestrator.budget_manager import SharedResearchBudget
from app.services.pipeline.report_content import build_company_report
from app.services.pipeline.scoring import compute_deterministic_scores
from app.services.pipeline.source_activity import link_sources
from app.services.providers.crawl import CrawledPage, fetch_page
from app.services.providers.manager import provider_manager
from app.services.providers.search import SearchBudgetExceeded, SearchHit
from app.services.providers.source_roles import extract_social_links, normalize_platform_url


class _StubResult:
    def __init__(self, rows: list[object]) -> None:
        self._rows = rows

    def all(self) -> list[object]:
        return list(self._rows)


class _StubSession:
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


def test_platform_url_normalization_and_category_separation() -> None:
    html = """
    <a href="https://www.linkedin.com/company/acme-corp/?trk=public">LI</a>
    <a href="https://www.facebook.com/acmecorp/?ref=page">FB</a>
    <a href="https://www.instagram.com/acmecorp/?hl=en">IG</a>
    <a href="https://twitter.com/acmecorp?s=20">X</a>
    <a href="https://www.youtube.com/@acmecorp">YT</a>
    <a href="https://github.com/orgs/acmecorp/repositories">GH</a>
    <a href="https://www.trustpilot.com/review/acme.example">TP</a>
    <a href="https://www.crunchbase.com/organization/acme-corp">CB</a>
    """
    extracted = extract_social_links(html)
    assert extracted == {
        "linkedin": "https://www.linkedin.com/company/acme-corp",
        "facebook": "https://www.facebook.com/acmecorp",
        "instagram": "https://www.instagram.com/acmecorp",
        "x": "https://x.com/acmecorp",
        "youtube": "https://www.youtube.com/@acmecorp",
        "github": "https://github.com/acmecorp",
    }
    assert normalize_platform_url("https://www.trustpilot.com/review/acme.example").category == "review"
    assert normalize_platform_url("https://www.g2.com/products/acme/reviews").category == "review"
    assert normalize_platform_url("https://www.crunchbase.com/organization/acme-corp").category == "directory"


def test_four_existing_profiles_do_not_suppress_missing_enabled_platform(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = _StubSession()
    w_rep = WebsiteReport(
        domain="acme.example",
        reachable=True,
        http_status=200,
        social_links={
            "linkedin": "https://www.linkedin.com/company/acme-corp",
            "facebook": "https://www.facebook.com/acmecorp",
            "x": "https://x.com/acmecorp",
            "github": "https://github.com/acmecorp",
        },
    )
    queries: list[str] = []

    def _mock_search(_db, query: str, **_kw):
        queries.append(query)
        if "instagram.com" in query:
            return [
                SearchHit(
                    title="Acme Corp (@acmecorp) • Instagram",
                    url="https://www.instagram.com/acmecorp/?hl=en",
                    snippet="Acme Corp official Instagram — acme.example",
                    provider="tavily",
                ),
            ]
        return []

    monkeypatch.setattr("app.services.agents.a3_reputation.search_web_public", _mock_search)
    rep, _ = run_a3_reputation_investigator(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Acme Corp",
        country="US",
        website_report=w_rep,
        budget=SharedResearchBudget(depth="deep"),
    )
    assert any("instagram.com" in q for q in queries)
    assert any("youtube.com" in q for q in queries)
    assert any(p.platform == "instagram" and p.url == "https://www.instagram.com/acmecorp" for p in rep.profiles)


def test_restricted_homepage_still_yields_corroborated_fallback_links(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = _StubSession()
    w_rep = WebsiteReport(
        supplied_url="https://infosys.example",
        domain="infosys.example",
        reachable=False,
        http_status=403,
        access_status="BLOCKED",
        failure_classification="ACCESS_RESTRICTED",
        social_links={},
    )

    def _mock_search(_db, query: str, **_kw):
        if "linkedin.com" in query:
            return [
                SearchHit(
                    title="Infosys | LinkedIn",
                    url="https://www.linkedin.com/company/infosys",
                    snippet="Infosys (infosys.example) — 300,000+ employees global technology consulting.",
                    provider="tavily",
                ),
                SearchHit(
                    title="Infosys - YouTube",
                    url="https://www.youtube.com/@Infosys",
                    snippet="Official Infosys channel",
                    provider="tavily",
                ),
            ]
        return []

    monkeypatch.setattr("app.services.agents.a3_reputation.search_web_public", _mock_search)
    rep, _ = run_a3_reputation_investigator(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Infosys",
        country="IN",
        website_report=w_rep,
    )
    li = next(p for p in rep.profiles if p.platform == "linkedin")
    assert li.links_to_official_domain is True
    assert li.ownership_status == "IDENTITY_MATCHED"
    assert li.employee_signal == "300,000+ employees (public snippet)"


def test_unrelated_similar_name_never_gains_verified_evidence(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = _StubSession()
    w_rep = WebsiteReport(domain="acme-robotics.example", reachable=True, http_status=200)

    def _mock_search(_db, query: str, **_kw):
        if "linkedin.com" in query:
            return [
                SearchHit(
                    title="Acme Robotics Logistics",
                    url="https://www.linkedin.com/company/acme-logistics",
                    snippet="Acme Robotics Logistics in Texas — visit acme-logistics.example",
                    provider="tavily",
                ),
            ]
        if "x.com" in query:
            return [
                SearchHit(
                    title="Acme Robotics",
                    url="https://x.com/acmerobotics",
                    snippet="Acme Robotics updates",
                    provider="tavily",
                ),
            ]
        return []

    monkeypatch.setattr("app.services.agents.a3_reputation.search_web_public", _mock_search)
    rep, _ = run_a3_reputation_investigator(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Acme Robotics",
        country="US",
        website_report=w_rep,
    )
    assert any("acme-logistics.example" in msg for msg in rep.inconsistent_profiles)
    x_prof = next(p for p in rep.profiles if p.platform == "x")
    assert x_prof.links_to_official_domain is False
    assert x_prof.verified is False
    assert x_prof.ownership_status == "UNVERIFIED"


def test_outbound_link_is_link_only_and_scores_no_backlink_points(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = _StubSession()
    w_rep = WebsiteReport(
        domain="northbridge.example",
        reachable=True,
        http_status=200,
        social_links={"linkedin": "https://www.linkedin.com/company/northbridge-systems"},
    )
    monkeypatch.setattr("app.services.agents.a3_reputation.search_web_public", lambda *_a, **_kw: [])
    rep, _ = run_a3_reputation_investigator(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Northbridge Systems",
        country="US",
        website_report=w_rep,
    )
    outbound_ev = [e for e in stub.added if getattr(e, "source_type", None) == "official_social_link"]
    assert len(outbound_ev) == 1
    outbound_ev[0].entity_relevance_score = 1.0

    score_outbound = compute_deterministic_scores(
        lead_email="ops@northbridge.example",
        website_report=w_rep,
        legal_report=LegalReport(country="US", coverage_status="COVERED"),
        reputation_report=rep,
        business_report=BusinessActivityReport(),
        risk_report=RiskReport(),
        opportunity_report=OpportunityReport(),
        conflicts=[],
        total_evidence_count=1,
        evidence_items=outbound_ev,
    )
    assert not any(f.factor == "Verified social profile backlinks" for f in score_outbound.factors)
    assert any(f.factor == "Unverified public social profile" for f in score_outbound.factors)

    # Now add a genuine backlink profile and verify it earns +15 and cites its specific evidence_id
    backlink_ev = SimpleNamespace(
        id=uuid.uuid4(),
        source_type="social_search_tavily",
        verification_status="PARTIALLY_VERIFIED",
        dedup_group_id=None,
        entity_relevance_score=1.0,
    )
    rep_with_backlink = rep.model_copy(
        update={
            "profiles": [
                *rep.profiles,
                SocialProfileOut(
                    platform="x",
                    url="https://x.com/northbridge",
                    links_to_official_domain=True,
                    verified=False,
                    ownership_status="IDENTITY_MATCHED",
                    outbound_from_official_site=False,
                    evidence_id=str(backlink_ev.id),
                ),
            ]
        }
    )
    score_backlink = compute_deterministic_scores(
        lead_email="ops@northbridge.example",
        website_report=w_rep,
        legal_report=LegalReport(country="US", coverage_status="COVERED"),
        reputation_report=rep_with_backlink,
        business_report=BusinessActivityReport(),
        risk_report=RiskReport(),
        opportunity_report=OpportunityReport(),
        conflicts=[],
        total_evidence_count=2,
        evidence_items=[*outbound_ev, backlink_ev],
    )
    bl_factor = next(f for f in score_backlink.factors if f.factor == "Verified social profile backlinks")
    assert bl_factor.contribution == 15.0
    assert bl_factor.evidence_ids == [str(backlink_ev.id)]


def test_budget_exhaustion_vs_genuine_zero_results(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = _StubSession()
    w_rep = WebsiteReport(domain="quiet.example", reachable=True, http_status=200)

    monkeypatch.setattr("app.services.agents.a3_reputation.search_web_public", lambda *_a, **_kw: [])
    rep_zero, _ = run_a3_reputation_investigator(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Quiet Co",
        country="US",
        website_report=w_rep,
    )
    assert rep_zero.search_available is True
    assert rep_zero.search_budget_exhausted is False
    assert rep_zero.search_outcome == "COMPLETED"

    def _raise_budget(*_a, **_kw):
        raise SearchBudgetExceeded("Per-job search budget reached")

    monkeypatch.setattr("app.services.agents.a3_reputation.search_web_public", _raise_budget)
    rep_budget, _ = run_a3_reputation_investigator(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Quiet Co",
        country="US",
        website_report=w_rep,
    )
    assert rep_budget.search_available is True
    assert rep_budget.search_budget_exhausted is True
    assert rep_budget.search_outcome == "BUDGET_SKIPPED"


def test_browser_blocked_or_empty_never_logs_success_or_caches(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = _StubSession()
    logged: list[tuple[str, bool, str | None]] = []
    cached_writes: list[str] = []

    monkeypatch.setenv("ENABLE_CRAWL4AI", "true")
    monkeypatch.setenv("ENABLE_PLAYWRIGHT", "true")
    get_settings.cache_clear()
    monkeypatch.setattr("app.services.providers.crawl._is_allowed_by_robots", lambda *_a, **_kw: True)
    monkeypatch.setattr("app.services.providers.crawl.validate_url_ssrf", lambda url, **_kw: url)
    monkeypatch.setattr(provider_manager, "get_cached", lambda *_a, **_kw: None)
    monkeypatch.setattr(provider_manager, "reserve_quota", lambda *_a, **_kw: object())
    monkeypatch.setattr(
        provider_manager,
        "finalize_reservation",
        lambda _db, _res, *, provider, success, error=None, **_kw: logged.append((provider, success, error)),
    )
    monkeypatch.setattr(
        provider_manager,
        "put_cached",
        lambda _db, _ns, key, *_a, **_kw: cached_writes.append(key),
    )

    js_shell = CrawledPage(
        url="https://spa.example",
        final_url="https://spa.example",
        status_code=200,
        title="App",
        text="",
        page_status="JS_REQUIRED",
        is_js_only=True,
    )
    monkeypatch.setattr("app.services.providers.crawl._fetch_http_network", lambda *_a, **_kw: (js_shell, 12, None))

    # Playwright runs first when enabled; if it returns BLOCKED, it stops immediately without logging success or caching.
    monkeypatch.setattr(
        "app.services.providers.crawl._crawl_with_playwright",
        lambda *_a, **_kw: CrawledPage(
            url="https://spa.example",
            final_url="https://spa.example",
            status_code=403,
            title="Access Denied",
            text="Access denied",
            provider="playwright",
            page_status="BLOCKED",
        ),
    )
    page = fetch_page(stub, "https://spa.example")
    assert page is not None and page.page_status == "BLOCKED"
    assert ("playwright", False, "HTTP 403 access blocked") in logged
    assert cached_writes == []
    get_settings.cache_clear()


def test_existing_saved_report_still_renders_and_links() -> None:
    now = datetime.now(timezone.utc)
    ev_id = uuid.uuid4()
    company = SimpleNamespace(
        id=uuid.uuid4(),
        name="Legacy Corp",
        domain="legacy.example",
        country="US",
        industry="Software",
    )
    job = SimpleNamespace(
        id=uuid.uuid4(),
        status="COMPLETED",
        completed_at=now,
        started_at=now,
        created_at=now,
        partial_results={
            "a1_website": {"domain": "legacy.example", "reachable": True, "evidence_ids": []},
            "a2_legal": {"country": "US", "coverage_status": "NOT_COVERED", "evidence_ids": []},
            "a3_reputation": {
                "profiles": [
                    {
                        "platform": "linkedin",
                        "url": "https://www.linkedin.com/company/legacy-corp",
                        "links_to_official_domain": True,
                        "verified": True,
                        "ownership_status": "VERIFIED_OWNERSHIP",
                        "evidence_id": str(ev_id),
                    }
                ],
                "evidence_ids": [str(ev_id)],
            },
            "a4_business": {"industry": "Software", "evidence_ids": []},
        },
    )
    ev = SimpleNamespace(
        id=ev_id,
        title="LinkedIn link published by the company website",
        url="https://www.linkedin.com/company/legacy-corp",
        source_type="official_social_link",
        verification_status="VERIFIED",
        confidence=0.9,
        retrieved_at=now,
        published_at=None,
        excerpt="Official website outbound social link",
        source_role="SOCIAL_PROFILE",
        provider="a3_reputation",
    )
    report = build_company_report(
        company=company,
        job=job,
        scorecard=None,
        triage=None,
        evidence_items=[ev],
        conflicts=[],
        risk_flags=[],
    )
    validated = CompanyReport.model_validate_json(report.model_dump_json())
    assert any(s.url == "https://www.linkedin.com/company/legacy-corp" for s in validated.sources)
    linked = link_sources([], validated.sources)
    assert isinstance(linked, list)


def test_per_platform_search_personal_leads_and_all_outcomes(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = _StubSession()
    w_rep = WebsiteReport(
        domain="teckvalley.co.in",
        reachable=True,
        http_status=200,
        social_links={"linkedin": "https://www.linkedin.com/company/teckvalley"},
    )
    queries: list[str] = []

    def _mock_search(_db, query: str, **_kw):
        queries.append(query)
        if "facebook.com" in query:
            return [
                SearchHit(
                    title="TeckValley - Facebook",
                    url="https://www.facebook.com/teckvalley",
                    snippet="TeckValley official Facebook page — teckvalley.co.in",
                    provider="tavily",
                )
            ]
        if "instagram.com" in query:
            return []
        if "x.com" in query:
            return [
                SearchHit(
                    title="Shreyasi Singh — LinkedIn",
                    url="https://www.linkedin.com/in/shreyasi-singh",
                    snippet="Shreyasi Singh at TeckValley (teckvalley.co.in)",
                    provider="tavily",
                )
            ]
        return []

    monkeypatch.setattr("app.services.agents.a3_reputation.search_web_public", _mock_search)
    monkeypatch.setenv("ENABLE_PLAYWRIGHT", "false")
    get_settings.cache_clear()
    budget = SharedResearchBudget(depth="standard")

    rep, _ = run_a3_reputation_investigator(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="TeckValley",
        country="IN",
        website_report=w_rep,
        budget=budget,
    )
    # Facebook, Instagram, X each got their own separate query before reviews
    assert any("site:facebook.com" in q and "site:instagram.com" not in q for q in queries)
    assert any("site:instagram.com" in q and "site:x.com" not in q for q in queries)
    assert any("site:x.com" in q for q in queries)
    assert rep.platform_outcomes["linkedin"] == "FOUND"
    assert rep.platform_outcomes["facebook"] == "FOUND"
    assert rep.platform_outcomes["instagram"] == "NOT_FOUND"
    assert rep.platform_outcomes["x"] == "NOT_FOUND"
    assert not any("/in/" in p.url for p in rep.profiles)


def test_prepare_tavily_query_and_extended_platform_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.providers.search import _prepare_tavily_query

    cleaned, domains = _prepare_tavily_query("teckvalley india (site:x.com OR site:twitter.com)")
    assert cleaned == "teckvalley india"
    assert domains == ["x.com", "twitter.com"]

    stub = _StubSession()
    w_rep = WebsiteReport(domain="teckvalley.co.in", reachable=True, http_status=200)

    def _mock_search(_db, query: str, **_kw):
        if "glassdoor.com" in query:
            return [SearchHit(title="TeckValley Reviews | Glassdoor", url="https://www.glassdoor.com/Overview/Working-at-TeckValley-EI_IE123.htm", snippet="TeckValley India", provider="tavily")]
        if "trustpilot.com" in query:
            return [SearchHit(title="TeckValley Reviews | Trustpilot", url="https://www.trustpilot.com/review/teckvalley.co.in", snippet="TeckValley customer reviews", provider="tavily")]
        if "g2.com" in query:
            return [SearchHit(title="TeckValley | G2", url="https://www.g2.com/products/teckvalley/reviews", snippet="TeckValley software", provider="tavily")]
        if "crunchbase.com" in query:
            return [SearchHit(title="TeckValley - Crunchbase Company Profile", url="https://www.crunchbase.com/organization/teckvalley", snippet="TeckValley funding", provider="tavily")]
        return []

    monkeypatch.setattr("app.services.agents.a3_reputation.search_web_public", _mock_search)
    rep, _ = run_a3_reputation_investigator(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="TeckValley India Pvt. Ltd.",
        country="IN",
        website_report=w_rep,
        budget=SharedResearchBudget(depth="standard"),
    )
    for plat in ("glassdoor", "trustpilot", "g2", "crunchbase"):
        assert rep.platform_outcomes[plat] == "FOUND"
    assert any("trustpilot.com" in m.source_url for m in rep.mentions)


def test_google_news_rss_and_tech_fingerprinting(monkeypatch: pytest.MonkeyPatch) -> None:
    from bs4 import BeautifulSoup
    from app.services.agents.a8_regulatory import _query_google_news_rss
    from app.services.providers.page_technology import find_page_technologies

    rss_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>TeckValley expands operations - Example Times</title>
        <link>https://exampletimes.com/teckvalley-expands</link>
        <pubDate>Mon, 16 Dec 2026 10:00:00 GMT</pubDate>
        <source url="https://exampletimes.com">Example Times</source>
      </item>
    </channel></rss>"""

    class _Resp:
        content = rss_xml
        def raise_for_status(self) -> None:
            return None

    class _Client:
        def __init__(self, **_kw): ...
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def get(self, *_a, **_kw): return _Resp()

    monkeypatch.setattr("app.services.agents.a8_regulatory.httpx.Client", _Client)
    monkeypatch.setattr("app.services.agents.a8_regulatory.provider_manager.get_cached", lambda *_a, **_kw: None)
    monkeypatch.setattr("app.services.agents.a8_regulatory.provider_manager.put_cached", lambda *_a, **_kw: None)
    monkeypatch.setattr("app.services.agents.a8_regulatory.provider_manager.is_provider_configured", lambda p: p == "google_news")
    monkeypatch.setattr("app.services.agents.a8_regulatory.provider_manager.reserve_quota", lambda *_a, **_kw: object())
    monkeypatch.setattr("app.services.agents.a8_regulatory.provider_manager.finalize_reservation", lambda *_a, **_kw: None)

    articles, ok = _query_google_news_rss(_StubSession(), "TeckValley", "IN", 5, uuid.uuid4())
    assert ok is True
    assert len(articles) == 1
    assert articles[0]["_news_provider"] == "google_news"
    assert articles[0]["domain"] == "exampletimes.com"

    html = """
    <html><head>
      <link rel="stylesheet" href="/assets/tailwindcss.min.css" />
      <script src="https://cdnjs.cloudflare.com/ajax/libs/app.js"></script>
      <script src="https://cdn.mxpnl.com/libs/mixpanel-2-latest.min.js"></script>
      <script src="https://checkout.razorpay.com/v1/checkout.js"></script>
    </head><body></body></html>
    """
    techs = find_page_technologies(BeautifulSoup(html, "html.parser"), "https://teckvalley.co.in/")
    assert {"Tailwind CSS", "Cloudflare", "Mixpanel", "Razorpay"}.issubset(set(techs))
