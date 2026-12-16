from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest

from app.db.models import ProviderUsageLog
from app.schemas.reports import CompanyReport
from app.schemas.research import (
    BusinessActivityReport,
    EntityResolutionResult,
    LegalReport,
    OpportunityReport,
    ReputationReport,
    RiskReport,
    SocialProfileOut,
    WebsiteReport,
)
from app.services.pipeline.report_content import build_company_report
from app.services.pipeline.scoring import compute_deterministic_scores
from app.services.pipeline.source_activity import link_sources, summarise_attempts
from app.services.pipeline.triage import evaluate_triage
from app.services.providers.github import GitHubRateLimitError, collect_github_company_signals
from app.services.providers.manager import provider_manager


class _StubResult:
    def __init__(self, rows: list[object]) -> None:
        self._rows = rows

    def all(self) -> list[object]:
        return list(self._rows)


class _StubSession:
    def __init__(self) -> None:
        self.added: list[object] = []

    def add(self, obj: object) -> None:
        if getattr(obj, "id", None) is None:
            setattr(obj, "id", uuid.uuid4())
        if getattr(obj, "retrieved_at", None) is None:
            setattr(obj, "retrieved_at", datetime.now(timezone.utc))
        self.added.append(obj)

    def flush(self) -> None:
        pass

    def scalar(self, *_args, **_kwargs) -> None:
        return None

    def scalars(self, *_args, **_kwargs) -> _StubResult:
        return _StubResult([])


def test_corroborated_org_produces_up_to_three_cited_findings_and_no_duplicate_link_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stub = _StubSession()
    job_id = uuid.uuid4()
    comp_id = uuid.uuid4()
    now = datetime.now(timezone.utc)

    monkeypatch.setattr(provider_manager, "get_cached", lambda *_a, **_kw: None)
    monkeypatch.setattr(provider_manager, "reserve_quota", lambda *_a, **_kw: object())
    logs: list[ProviderUsageLog] = []
    monkeypatch.setattr(
        provider_manager,
        "finalize_reservation",
        lambda _db, _res, *, provider, operation, job_id, success, cached=False, error=None, **_kw: logs.append(
            ProviderUsageLog(provider=provider, operation=operation, job_id=job_id, month_key="2026-12", success=success, cached=cached, error=error)
        ),
    )
    monkeypatch.setattr(provider_manager, "put_cached", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        "app.services.providers.github._fetch_org_and_repos",
        lambda org, _timeout: {
            "found": True,
            "is_org": True,
            "org": {"login": org, "name": "Acme Corp", "blog": "https://acme.example", "html_url": f"https://github.com/{org}"},
            "repos": [
                {"name": "sdk-python", "full_name": f"{org}/sdk-python", "url": f"https://github.com/{org}/sdk-python", "description": "Python SDK", "last_pushed_at": "2026-11-01T10:00:00Z"},
                {"name": "cli", "full_name": f"{org}/cli", "url": f"https://github.com/{org}/cli", "description": "CLI tool", "last_pushed_at": "2026-10-15T08:00:00Z"},
                {"name": "docs", "full_name": f"{org}/docs", "url": f"https://github.com/{org}/docs", "description": None, "last_pushed_at": None},
            ],
        },
    )

    gh_profile_ev_id = uuid.uuid4()
    w_rep = WebsiteReport(domain="acme.example", reachable=True, http_status=200, identity_alignment="ALIGNED")
    r_rep = ReputationReport(
        profiles=[
            SocialProfileOut(
                platform="github",
                url="https://github.com/acme-corp",
                handle="acme-corp",
                outbound_from_official_site=True,
                evidence_id=str(gh_profile_ev_id),
            )
        ],
        evidence_ids=[str(gh_profile_ev_id)],
    )
    res = collect_github_company_signals(
        stub,
        company_id=comp_id,
        job_id=job_id,
        company_name="Acme Corp",
        website_report=w_rep,
        reputation_report=r_rep,
    )
    assert res.status == "COLLECTED"
    assert len(res.items) == 3
    assert len(res.evidence_ids) == 3

    gh_evs = [e for e in stub.added if getattr(e, "source_type", None) == "github_repository"]
    profile_ev = SimpleNamespace(
        id=gh_profile_ev_id,
        title="GitHub link published by the company website",
        url="https://github.com/acme-corp",
        source_type="official_social_link",
        verification_status="PARTIALLY_VERIFIED",
        confidence=0.75,
        retrieved_at=now,
        published_at=None,
        excerpt="Official website outbound social link: https://github.com/acme-corp",
        source_role="SOCIAL_PROFILE",
        provider="a3_reputation",
    )
    company = SimpleNamespace(id=comp_id, name="Acme Corp", domain="acme.example", country="US", industry="Software")
    job = SimpleNamespace(
        id=job_id,
        status="COMPLETED",
        completed_at=now,
        started_at=now,
        created_at=now,
        partial_results={
            "a1_website": w_rep.model_dump(),
            "a2_legal": {"country": "US", "coverage_status": "NOT_COVERED"},
            "a3_reputation": r_rep.model_dump(),
            "a4_business": {"industry": "Software"},
            "github_signals": {
                "status": res.status,
                "organization": res.organization,
                "organization_url": res.organization_url,
                "reason": res.reason,
                "evidence_ids": res.evidence_ids,
                "items": [
                    {
                        "source": "github",
                        "organization": item.organization,
                        "repository": item.repository,
                        "description": item.description,
                        "url": item.url,
                        "last_pushed_at": item.last_pushed_at,
                        "match_reason": item.match_reason,
                        "evidence_id": item.evidence_id,
                    }
                    for item in res.items
                ],
            },
        },
    )
    activity = summarise_attempts(logs, [*gh_evs, profile_ev])
    report = build_company_report(
        company=company,
        job=job,
        scorecard=None,
        triage=None,
        evidence_items=[*gh_evs, profile_ev],
        conflicts=[],
        risk_flags=[],
        source_activity=activity,
    )
    validated = CompanyReport.model_validate_json(report.model_dump_json())
    assert validated.public_company_signals is not None
    assert len(validated.public_company_signals.items) == 3
    assert all(len(item.references) == 1 for item in validated.public_company_signals.items)
    # No duplicate LINK_ONLY row for GitHub when GitHub attempt was recorded
    gh_rows = [row for row in validated.source_activity if row.key == "github"]
    assert len(gh_rows) == 1
    assert gh_rows[0].status == "SUCCESS"


def test_same_name_org_or_personal_account_produces_no_findings(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = _StubSession()
    monkeypatch.setattr(provider_manager, "get_cached", lambda *_a, **_kw: None)
    monkeypatch.setattr(provider_manager, "reserve_quota", lambda *_a, **_kw: object())
    monkeypatch.setattr(provider_manager, "finalize_reservation", lambda *_a, **_kw: None)
    monkeypatch.setattr(provider_manager, "put_cached", lambda *_a, **_kw: None)

    # Same-name org whose blog points to a different domain
    monkeypatch.setattr(
        "app.services.providers.github._fetch_org_and_repos",
        lambda org, _timeout: {
            "found": True,
            "is_org": True,
            "org": {"login": org, "blog": "https://other-company.example", "html_url": f"https://github.com/{org}"},
            "repos": [{"name": "repo1", "full_name": f"{org}/repo1", "url": f"https://github.com/{org}/repo1"}],
        },
    )
    res_same_name = collect_github_company_signals(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Acme Corp",
        website_report=WebsiteReport(domain="acme.example", reachable=True, http_status=200),
        reputation_report=ReputationReport(
            profiles=[SocialProfileOut(platform="github", url="https://github.com/acme-other", handle="acme-other", outbound_from_official_site=False)]
        ),
    )
    assert res_same_name.status == "NOT_ATTEMPTED"
    assert res_same_name.items == []

    # Personal account (is_org=False)
    monkeypatch.setattr(
        "app.services.providers.github._fetch_org_and_repos",
        lambda *_a, **_kw: {"found": False, "is_org": False, "org": None, "repos": []},
    )
    res_user = collect_github_company_signals(
        stub,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Acme Corp",
        website_report=WebsiteReport(domain="acme.example", reachable=True, http_status=200),
        reputation_report=ReputationReport(
            profiles=[SocialProfileOut(platform="github", url="https://github.com/personal-user", handle="personal-user", outbound_from_official_site=True)]
        ),
    )
    assert res_user.status == "NOT_ATTEMPTED"
    assert res_user.items == []


def test_rate_limit_timeout_and_empty_results_status(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = _StubSession()
    w_rep = WebsiteReport(domain="acme.example", reachable=True, http_status=200)
    r_rep = ReputationReport(
        profiles=[SocialProfileOut(platform="github", url="https://github.com/acme-corp", handle="acme-corp", outbound_from_official_site=True)]
    )

    for exc_factory, expected_status in [
        (lambda *_a, **_kw: (_ for _ in ()).throw(GitHubRateLimitError("GitHub API rate limit exceeded (HTTP 429)")), "QUOTA_EXCEEDED"),
        (lambda *_a, **_kw: (_ for _ in ()).throw(httpx.TimeoutException("timed out")), "FAILED"),
    ]:
        logs: list[ProviderUsageLog] = []
        monkeypatch.setattr(provider_manager, "get_cached", lambda *_a, **_kw: None)
        monkeypatch.setattr(provider_manager, "reserve_quota", lambda *_a, **_kw: object())
        monkeypatch.setattr(
            provider_manager,
            "finalize_reservation",
            lambda _db, _res, *, provider, operation, job_id, success, error=None, **_kw: logs.append(
                ProviderUsageLog(provider=provider, operation=operation, job_id=job_id, month_key="2026-12", success=success, cached=False, error=error)
            ),
        )
        monkeypatch.setattr("app.services.providers.github._fetch_org_and_repos", exc_factory)
        res = collect_github_company_signals(
            stub, company_id=uuid.uuid4(), job_id=uuid.uuid4(), company_name="Acme Corp", website_report=w_rep, reputation_report=r_rep
        )
        assert res.status == "UNAVAILABLE"
        rows = summarise_attempts(logs, [])
        assert rows[0].key == "github" and rows[0].status == expected_status

    # Empty repos -> EMPTY and NOT_FOUND in source_activity
    logs = []
    monkeypatch.setattr(
        provider_manager,
        "finalize_reservation",
        lambda _db, _res, *, provider, operation, job_id, success, error=None, **_kw: logs.append(
            ProviderUsageLog(provider=provider, operation=operation, job_id=job_id, month_key="2026-12", success=success, cached=False, error=error)
        ),
    )
    monkeypatch.setattr(provider_manager, "put_cached", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        "app.services.providers.github._fetch_org_and_repos",
        lambda org, _timeout: {"found": True, "is_org": True, "org": {"login": org, "blog": "https://acme.example", "html_url": f"https://github.com/{org}"}, "repos": []},
    )
    res_empty = collect_github_company_signals(
        stub, company_id=uuid.uuid4(), job_id=uuid.uuid4(), company_name="Acme Corp", website_report=w_rep, reputation_report=r_rep
    )
    assert res_empty.status == "EMPTY"
    assert summarise_attempts(logs, [])[0].status == "NOT_FOUND"


def test_cache_reuse_attributes_to_current_run_and_keeps_scores_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    stub = _StubSession()
    cached_payload = {
        "found": True,
        "is_org": True,
        "org": {"login": "acme-corp", "blog": "https://acme.example", "html_url": "https://github.com/acme-corp"},
        "repos": [{"name": "core", "full_name": "acme-corp/core", "url": "https://github.com/acme-corp/core", "description": "Core", "last_pushed_at": "2026-12-01T00:00:00Z"}],
    }
    monkeypatch.setattr(provider_manager, "get_cached", lambda *_a, **_kw: cached_payload)
    monkeypatch.setattr(provider_manager, "finalize_reservation", lambda *_a, **_kw: None)

    w_rep = WebsiteReport(domain="acme.example", reachable=True, http_status=200, tls_valid=True, domain_age_days=500)
    l_rep = LegalReport(country="US", coverage_status="COVERED", match_found=True, legal_name="Acme Corp")
    r_rep = ReputationReport(
        profiles=[SocialProfileOut(platform="github", url="https://github.com/acme-corp", handle="acme-corp", outbound_from_official_site=True)]
    )
    b_rep = BusinessActivityReport(industry="Software", services_and_products=["Cloud API"])

    before_scores = compute_deterministic_scores(
        lead_email="ops@acme.example",
        website_report=w_rep,
        legal_report=l_rep,
        reputation_report=r_rep,
        business_report=b_rep,
        risk_report=RiskReport(),
        opportunity_report=OpportunityReport(),
        conflicts=[],
        total_evidence_count=2,
        evidence_items=[],
    )
    before_triage = evaluate_triage(before_scores, l_rep, [])

    res = collect_github_company_signals(
        stub, company_id=uuid.uuid4(), job_id=uuid.uuid4(), company_name="Acme Corp", website_report=w_rep, reputation_report=r_rep
    )
    assert res.status == "COLLECTED"
    assert len(res.items) == 1

    # Even if GitHub evidence is passed in evidence_items, scores & triage remain identical
    gh_evs = [e for e in stub.added if getattr(e, "source_type", None) == "github_repository"]
    after_scores = compute_deterministic_scores(
        lead_email="ops@acme.example",
        website_report=w_rep,
        legal_report=l_rep,
        reputation_report=r_rep,
        business_report=b_rep,
        risk_report=RiskReport(),
        opportunity_report=OpportunityReport(),
        conflicts=[],
        total_evidence_count=2,
        evidence_items=gh_evs,
    )
    after_triage = evaluate_triage(after_scores, l_rep, [])
    assert (after_scores.identity_confidence, after_scores.credibility, after_scores.risk, after_scores.opportunity, after_scores.research_coverage) == (
        before_scores.identity_confidence, before_scores.credibility, before_scores.risk, before_scores.opportunity, before_scores.research_coverage
    )
    assert after_triage == before_triage


def test_excluded_github_evidence_omits_finding_and_old_reports_load() -> None:
    now = datetime.now(timezone.utc)
    company = SimpleNamespace(id=uuid.uuid4(), name="Legacy Corp", domain="legacy.example", country="US", industry="Software")
    missing_eid = str(uuid.uuid4())
    job_with_missing_ev = SimpleNamespace(
        id=uuid.uuid4(),
        status="COMPLETED",
        completed_at=now,
        started_at=now,
        created_at=now,
        partial_results={
            "a1_website": {"domain": "legacy.example", "reachable": True},
            "a2_legal": {"country": "US", "coverage_status": "NOT_COVERED"},
            "a3_reputation": {},
            "a4_business": {"industry": "Software"},
            "github_signals": {
                "status": "COLLECTED",
                "organization": "legacy-org",
                "evidence_ids": [missing_eid],
                "items": [{"source": "github", "organization": "legacy-org", "repository": "app", "url": "https://github.com/legacy-org/app", "evidence_id": missing_eid}],
            },
        },
    )
    rep_omitted = build_company_report(
        company=company, job=job_with_missing_ev, scorecard=None, triage=None, evidence_items=[], conflicts=[], risk_flags=[]
    )
    assert rep_omitted.public_company_signals is not None
    assert rep_omitted.public_company_signals.items == []
    assert "excluded" in (rep_omitted.public_company_signals.reason or "").lower() or "attributed" in (rep_omitted.public_company_signals.reason or "").lower()

    # Old report without github_signals
    old_job = SimpleNamespace(
        id=uuid.uuid4(),
        status="COMPLETED",
        completed_at=now - timedelta(days=5),
        started_at=now - timedelta(days=5),
        created_at=now - timedelta(days=5),
        partial_results={"a1_website": {"domain": "legacy.example", "reachable": True}, "a2_legal": {"country": "US", "coverage_status": "NOT_COVERED"}},
    )
    old_rep = build_company_report(company=company, job=old_job, scorecard=None, triage=None, evidence_items=[], conflicts=[], risk_flags=[])
    assert old_rep.public_company_signals is None
