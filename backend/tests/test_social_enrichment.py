from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.schemas.research import SocialProfileOut
from app.services.agents.a3_reputation import _extract_profile_details, _matches_target_entity
from app.services.agents.social_enrichment import enrich_profiles, page_failure
from app.services.providers.crawl import CrawledPage
from app.services.providers.search import SearchHit


def page(url, **kwargs):
    return CrawledPage(url=url, final_url=url, status_code=kwargs.pop("status_code", 200), title="Acme",
                       text=kwargs.pop("text", "Acme business services at acme.example. " * 8), **kwargs)


def run(fetch, search, budget=None, seed_evidence=()):
    profile = SocialProfileOut(platform="linkedin", url="https://www.linkedin.com/company/acme", handle="acme")
    saved = []
    def evidence(*args, **kwargs):
        saved.append(kwargs)
        return SimpleNamespace(id=str(len(saved)))
    manager = SimpleNamespace(finalize_reservation=Mock())
    result = enrich_profiles([profile], db=None, company_id="c", job_id="j", company_name="Acme", domain="acme.example",
                             budget=budget, fetch=fetch, search=search, evidence=evidence, manager=manager,
                             details=_extract_profile_details, matches_entity=_matches_target_entity, seed_evidence=seed_evidence)
    return profile, saved, result


def hit(url, snippet, date=None):
    return SearchHit(url=url, title="Acme", snippet=snippet, provider="tavily", published_at=date)


def test_blocked_profile_keeps_sourced_section_fallback_and_rejects_other_company():
    fetch = Mock(side_effect=lambda db, url, **kw: page(url, status_code=403))
    def search(db, query, **kw):
        if "posts updates" in query:
            return [hit("https://www.linkedin.com/posts/acme_update-1", "Acme launched a service", "2026-12-01")]
        if "contact email" in query:
            return [hit("https://www.linkedin.com/company/acme/about", "Acme contact: sales@acme.example")]
        return [hit("https://www.linkedin.com/company/other/about", "Acme other business"),
                hit("https://www.linkedin.com/company/acme/about", "Acme business services")]
    profile, saved, _ = run(fetch, search)
    assert len(saved) == 3
    assert profile.fetch_status == "PARTIAL"
    assert all(s.status == "PARTIAL" and s.direct_status == "RESTRICTED" for s in profile.sections)
    assert all(not s["is_primary_source"] and s["provider"] == "tavily" for s in saved)
    assert "Most recent post found" in profile.latest_post
    assert fetch.call_count == 1  # Do not repeat requests after a platform blocks access.


def test_posts_use_individual_permalink_dates_not_profile_date_or_pinned_order():
    root = "https://www.linkedin.com/company/acme"
    old = "https://www.linkedin.com/posts/acme_old"
    new = "https://www.linkedin.com/posts/acme_new"
    def fetch(db, url, **kw):
        if url == old:
            return page(url, published_at="2026-01-01")
        if url == new:
            return page(url, published_at="2026-12-01")
        return page(url, relevant_links=[old, new], published_at="2027-01-01")
    profile, _, _ = run(fetch, lambda *a, **kw: [])
    assert profile.latest_post and new in profile.latest_post
    assert "2027" not in profile.latest_post
    assert _extract_profile_details("Acme", "", "About company", "2027-01-01")["latest_post"] is None


@pytest.mark.parametrize("code,status", [(401, "LOGIN_WALL"), (403, "RESTRICTED"), (404, "NOT_FOUND"), (429, "RATE_LIMITED"), (500, "FAILED")])
def test_failure_classification(code, status):
    assert page_failure(page("https://www.linkedin.com/company/acme", status_code=code))[0] == status


def test_missing_post_date_is_not_reported_as_latest():
    profile, _, _ = run(lambda db, url, **kw: page(url, status_code=403),
                        lambda *a, **kw: [hit("https://www.linkedin.com/posts/acme_update", "Acme launched a service")])
    assert any(i.section == "posts" for i in profile.collected)
    assert profile.latest_post is None


def test_budget_exhaustion_does_not_trigger_network_or_claim_no_results():
    fetch, search = Mock(), Mock()
    budget = SimpleNamespace(spend=lambda *a: False, acquire_search=lambda *a, **kw: False)
    profile, saved, result = run(fetch, search, budget)
    fetch.assert_not_called()
    search.assert_not_called()
    assert not saved and result[2]
    assert all(s.status == "BUDGET_SKIPPED" for s in profile.sections)


def test_discovery_description_survives_exhausted_budget_with_original_evidence():
    from datetime import datetime, timezone
    seed = SimpleNamespace(id="discovery-1", title="Acme LinkedIn", url="https://www.linkedin.com/company/acme",
        source_type="social_search_duckduckgo", provider="duckduckgo", verification_status="PARTIALLY_VERIFIED",
        excerpt="Acme business services", retrieved_at=datetime(2026, 12, 16, tzinfo=timezone.utc))
    fetch, search = Mock(), Mock()
    budget = SimpleNamespace(spend=lambda *a: False, acquire_search=lambda *a, **kw: False)
    profile, saved, _ = run(fetch, search, budget, [seed])
    assert profile.sections[0].status == "PARTIAL"
    assert profile.collected[0].text == seed.excerpt
    assert profile.collected[0].evidence_id == seed.id
    assert profile.collected[0].retrieved_at == seed.retrieved_at.isoformat()
    assert not saved
    search.assert_not_called()


def test_facebook_named_page_keeps_complete_identity():
    from app.services.providers.source_roles import normalize_platform_url
    url = "https://www.facebook.com/p/TeckValley-100089123456789/"
    assert normalize_platform_url(url).canonical_url == url.rstrip("/")
    assert normalize_platform_url(url + "about").canonical_url == url.rstrip("/")
    assert normalize_platform_url("https://www.facebook.com/p") is None
    legacy = "https://www.facebook.com/pages/TeckValley/123456789"
    assert normalize_platform_url(legacy + "/about").canonical_url == legacy


def test_two_reserved_searches_cover_contacts_and_posts_across_platforms():
    from app.services.orchestrator.budget_manager import SharedResearchBudget
    budget = SharedResearchBudget(search_total=8)
    budget.allocate_search("A3_SOCIAL")
    budget.allocate_search("A3_SOCIAL")
    while budget.spend("search"):
        pass
    profiles = [SocialProfileOut(platform=p, url=url, handle="acme") for p, url in (
        ("linkedin", "https://www.linkedin.com/company/acme"), ("facebook", "https://www.facebook.com/acme"))]
    seeds = [SimpleNamespace(id=str(n), title="Acme", url=p.url, excerpt="Acme business services",
        source_type="social_search_duckduckgo", verification_status="PARTIALLY_VERIFIED") for n, p in enumerate(profiles)]
    search = Mock(return_value=[])
    enrich_profiles(profiles, db=None, company_id="c", job_id="j", company_name="Acme", domain="acme.example", budget=budget,
        fetch=lambda db, url, **kw: page(url, status_code=403), search=search, evidence=Mock(),
        manager=SimpleNamespace(finalize_reservation=Mock()), details=_extract_profile_details,
        matches_entity=_matches_target_entity, seed_evidence=seeds)
    assert search.call_count == 2
    assert all("linkedin.com" in call.args[1] and "facebook.com" in call.args[1] for call in search.call_args_list)
    assert all(p.sections[0].status == "PARTIAL" for p in profiles)
    assert all(s.status != "BUDGET_SKIPPED" for p in profiles for s in p.sections)


def test_personal_lead_excerpt_requires_explicit_employer_and_role():
    def search(db, query, **kw):
        if "contact email" not in query:
            return []
        return [hit("https://www.linkedin.com/in/jane", "Jane Doe, Director at Acme"),
                hit("https://www.linkedin.com/in/john", "John Doe, Director at Another Business"),
                hit("https://www.linkedin.com/in/sam", "Sam follows Acme")]
    profile, saved, _ = run(lambda db, url, **kw: page(url, status_code=403), search)
    assert len(saved) == 1
    assert profile.collected[0].section == "contacts"
    assert profile.collected[0].text == "Jane Doe, Director at Acme"


def test_report_retains_fallback_details_and_actual_failed_request_count():
    from datetime import datetime, timezone
    from uuid import uuid4
    from app.db.models import Company, ResearchJob, Evidence
    from app.schemas.reports import SourceActivity
    from app.services.pipeline.report_content import build_company_report

    now = datetime.now(timezone.utc)
    company = Company(id=uuid4(), name="Acme", domain="acme.example", country="GB")
    eid = uuid4()
    item = Evidence(id=eid, title="Acme LinkedIn About", url="https://www.linkedin.com/company/acme/about",
                    source_type="social_search_linkedin_about", provider="tavily", excerpt="Acme services at acme.example",
                    confidence=0.6, verification_status="PARTIALLY_VERIFIED", retrieved_at=now)
    profile = SocialProfileOut(platform="linkedin", url="https://www.linkedin.com/company/acme",
        sections=[{"section": "about", "status": "PARTIAL", "direct_status": "RESTRICTED"}],
        collected=[{"section": "about", "text": item.excerpt, "url": item.url, "method": "Indexed search excerpt",
                    "retrieved_at": now.isoformat(), "evidence_id": str(eid)}])
    job = ResearchJob(id=uuid4(), status="PARTIAL", created_at=now, completed_at=now,
                      partial_results={"a3_reputation": {"profiles": [profile.model_dump()], "evidence_ids": [str(eid)]}})
    report = build_company_report(company=company, job=job, scorecard=None, triage=None, evidence_items=[item],
             conflicts=[], risk_flags=[], source_activity=[SourceActivity(source="LinkedIn", key="linkedin", category="Social profile",
             status="RESTRICTED", attempts=1, succeeded=0, reason="The site blocked automated access.")])
    row = report.source_activity[0]
    assert row.status == "PARTIAL" and row.attempts == 1 and row.succeeded == 0
    assert row.profiles[0].collected[0].evidence_id == str(eid)
    assert row.references == [report.sources[0].reference]
    # Existing saved reports can display their already-collected About excerpt without new research.
    from app.services.pipeline.report_content import _update_stored_sources
    row.profiles[0].collected.clear()
    row.profiles[0].sections[0].status = "BUDGET_SKIPPED"
    _update_stored_sources(report)
    assert row.profiles[0].collected[0].text == item.excerpt
    assert row.profiles[0].collected[0].evidence_id == str(eid)
    assert row.profiles[0].sections[0].status == "PARTIAL"


def test_soft_404_and_unavailable_pages_are_marked_not_found():
    from app.services.providers.crawl import extract_page_signals

    soft = extract_page_signals(
        "https://acme.example/missing",
        "https://acme.example/missing",
        200,
        "<html><head><title>Page Not Found | Acme</title></head><body><h1>This page isn't available</h1></body></html>",
    )
    assert soft.page_status == "NOT_FOUND"
    assert page_failure(soft)[0] == "NOT_FOUND"


def test_social_enrichment_falls_back_to_base_url_before_marking_not_found():
    base = "https://www.linkedin.com/company/acme"

    def fetch(db, url, **kw):
        if url.endswith("/about/"):
            return page(url, status_code=404, page_status="NOT_FOUND", text="")
        return page(base, status_code=200, text="Acme business services at acme.example. " * 8)

    profile, saved, _ = run(fetch, lambda *a, **kw: [])
    assert profile.fetch_status != "NOT_FOUND"
    assert any(i.section == "about" for i in profile.collected)
    assert saved


def test_a3_drops_dead_404_extracted_social_links(monkeypatch):
    from uuid import uuid4
    from app.schemas.research import WebsiteReport
    from app.services.agents.a3_reputation import run_a3_reputation_investigator

    class DummySession:
        def __init__(self):
            self.new = []

        def scalars(self, *a, **kw):
            return SimpleNamespace(all=lambda: [])

        def scalar(self, *a, **kw):
            return None

        def add(self, obj):
            if getattr(obj, "id", None) is None:
                obj.id = uuid4()
            self.new.append(obj)

        def expunge(self, obj):
            if obj in self.new:
                self.new.remove(obj)

        def flush(self):
            pass

    db = DummySession()
    monkeypatch.setattr(
        "app.services.agents.a3_reputation.fetch_page",
        lambda db, url, **kw: page(url, status_code=404, page_status="NOT_FOUND", text=""),
    )
    monkeypatch.setattr("app.services.agents.a3_reputation.search_web_public", lambda *a, **kw: [])
    monkeypatch.setattr("app.services.agents.a3_reputation.provider_manager.finalize_reservation", lambda *a, **kw: None)

    wr = WebsiteReport(
        domain="acme.example",
        reachable=True,
        social_links={"linkedin": "https://www.linkedin.com/company/dead-acme"},
    )
    rep, _ = run_a3_reputation_investigator(
        db,
        company_id=uuid4(),
        job_id=uuid4(),
        company_name="Acme",
        country="US",
        website_report=wr,
    )
    assert rep.profiles == []
    assert rep.platform_outcomes.get("linkedin") == "NOT_FOUND"
    assert db.new == []

