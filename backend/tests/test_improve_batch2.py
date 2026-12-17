"""
Batch 2 regressions: shared budget, re-research reruns, stale rows after retry, quota ledger, token scopes.

Rows are stored in a throwaway SQLite file so real ORM behaviour is exercised without Neon. The application
engine is never used. PostgreSQL row and advisory locking cannot be reproduced here; it needs TEST_DATABASE_URL.
"""
from __future__ import annotations

import io
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.sqlite import DATETIME as SQLITE_DATETIME
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.core.security import generate_token, hash_token, rate_limiter, scope_satisfies
from app.db.base import Base
from app.db.models import (
    AccessToken,
    AgentRun,
    Claim,
    Company,
    Conflict,
    ProviderUsageLog,
    QuotaReservation,
    Report,
    ResearchJob,
    TriageDecision,
    User,
)
from app.db.session import get_db
from app.main import app
from app.mcp_server import server as mcp
from app.schemas.research import (
    BusinessActivityReport,
    ClaimVerificationSummary,
    EntityResolutionResult,
    FinancialReport,
    FollowUpResearchTask,
    LegalReport,
    OpportunityReport,
    RegulatoryNewsReport,
    ReputationReport,
    RiskReport,
    WebsiteReport,
)
from app.services.agents import a3_reputation
from app.services.agents.base import create_evidence
from app.services.orchestrator import graph as graph_mod
from app.services.orchestrator import quality_gate as gate
from app.services.orchestrator.budget_manager import SharedResearchBudget
from app.services.pipeline.cross_verifier import ConflictDraft
from app.services.pipeline.curator import CollectedEvidenceBundle
from app.services.providers.manager import provider_manager
from app.services.providers.search import SearchHit

NOW = datetime.now(timezone.utc)


@compiles(JSONB, "sqlite")
def _jsonb_as_json(_type, _compiler, **_kw):
    return "JSON"


@pytest.fixture()
def Sessions(tmp_path, monkeypatch):
    # SQLite drops time zones; PostgreSQL returns aware datetimes, and the report code relies on that.
    to_python = SQLITE_DATETIME.result_processor

    def aware(self, dialect, coltype):
        convert = to_python(self, dialect, coltype)

        def process(value):
            parsed = convert(value) if convert else value
            return parsed.replace(tzinfo=timezone.utc) if parsed is not None else None

        return process

    monkeypatch.setattr(SQLITE_DATETIME, "result_processor", aware)
    engine = create_engine(f"sqlite:///{tmp_path / 'batch2.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    engine.dispose()


def _job(Sessions, **kw) -> uuid.UUID:
    with Sessions() as db:
        company = Company(name="Acme Ltd", normalized_name="acme", domain="acme.co.uk", country="GB")
        db.add(company)
        db.flush()
        job = ResearchJob(company_id=company.id, idempotency_key=uuid.uuid4().hex, **kw)
        db.add(job)
        db.commit()
        return job.id


def _evidence(db, job, *, title, at):
    ev = create_evidence(
        db, company_id=job.company_id, job_id=job.id, agent="A1_WEBSITE", title=title, summary=title,
        url=f"https://acme.co.uk/{title}", source_type="official_website", excerpt=f"Acme {title}",
        verification_status="VERIFIED",
    )
    ev.retrieved_at = at
    return ev


# --------------------------------------------------------------------------- PIPE-10 budget


def test_budget_round_trips_through_state():
    budget = SharedResearchBudget(depth="standard")
    assert budget.allocate_search("A8_REGULATORY")
    assert budget.acquire_search("acme funding", agent="A7_FINANCIAL")
    assert budget.acquire_search("acme follow up", agent="RE_RESEARCH", followup=True)
    budget.record_llm_call()
    restored = SharedResearchBudget.from_snapshot(json.loads(json.dumps(budget.snapshot())))
    assert restored.snapshot() == budget.snapshot()


def test_missing_snapshot_gives_fresh_budget_for_depth():
    assert SharedResearchBudget.from_snapshot(None, depth="quick").snapshot() == SharedResearchBudget(depth="quick").snapshot()


def test_held_unit_survives_until_its_agent_runs():
    budget = SharedResearchBudget(depth="standard", search_total=3)  # one initial unit, two in reserve
    assert budget.allocate_search("A8_REGULATORY")
    assert not budget.acquire_search("acme funding", agent="A7_FINANCIAL")
    assert budget.acquire_search("acme warnings", agent="A8_REGULATORY")
    assert budget.pools["search"].spent == 1


def test_unused_allocations_return_to_the_pool():
    budget = SharedResearchBudget(depth="standard", search_total=3)
    budget.allocate_search("A4_BUSINESS")
    budget.release_allocations(keep=("A7_FINANCIAL", "A8_REGULATORY"))
    assert budget.acquire_search("acme funding", agent="A7_FINANCIAL")


def test_repeating_own_query_is_free_but_another_agents_query_is_refused():
    budget = SharedResearchBudget(depth="standard")
    assert budget.acquire_search("Acme  Reviews", agent="A3_REPUTATION")
    assert budget.acquire_search("acme reviews", agent="A3_REPUTATION")
    assert budget.pools["search"].spent == 1
    assert not budget.acquire_search("acme reviews", agent="A7_FINANCIAL")


# --------------------------------------------------------------------------- PIPE-11 quality gate


def _gate(**kw):
    args = dict(
        entity_resolution=EntityResolutionResult(status="RESOLVED", confidence=0.9),
        website_report=WebsiteReport(reachable=True, dns_resolved=True, domain="acme.co.uk"),
        legal_report=LegalReport(country="GB", coverage_status="COVERED", lookup_outcome="NOT_FOUND"),
        reputation_report=ReputationReport(search_available=True),
        business_report=BusinessActivityReport(), claim_summary=None, conflicts=[],
        bundle=CollectedEvidenceBundle(independent_group_count=1), re_research_round=0, remaining_seconds=60.0,
    )
    return gate.evaluate_research_quality_gate(**{**args, **kw})


def _with_query(q):
    return ClaimVerificationSummary(
        follow_up_tasks=[FollowUpResearchTask(target_field="business_activity", reason="missing", suggested_query=q)]
    )


def test_completed_search_with_no_results_does_not_trigger_another_round():
    result = _gate()
    assert "reputation" in result.missing_categories
    assert result.can_re_research is False


def test_search_outage_triggers_retry_only_when_a_provider_exists():
    down = ReputationReport(search_available=False)
    assert _gate(reputation_report=down).can_re_research is True
    assert _gate(reputation_report=down, search_configured=False).can_re_research is False


def test_queries_already_tried_do_not_trigger_another_round():
    assert _gate(claim_summary=_with_query("acme services")).can_re_research is True
    assert _gate(claim_summary=_with_query("acme services"), tried_queries={"acme services"}).can_re_research is False
    assert _gate(claim_summary=_with_query("acme services"), search_configured=False).can_re_research is False


def test_unknown_website_is_not_retried_without_url_or_search():
    missing = WebsiteReport(reachable=False)
    assert "a1_website" not in _gate(website_report=missing, search_configured=False).stages_to_retry
    known = WebsiteReport(reachable=False, supplied_url="https://acme.co.uk")
    assert "a1_website" in _gate(website_report=known, search_configured=False).stages_to_retry


# --------------------------------------------------------------------------- PIPE-11/12 whole graph


@pytest.fixture()
def workflow(Sessions, monkeypatch):
    """Real graph, planner, claims, scoring and report; investigators and providers replaced by counters."""
    calls: dict[str, int] = {}
    unavailable = LegalReport(country="GB", coverage_status="COVERED", lookup_outcome="REGISTRY_UNAVAILABLE")
    found = LegalReport(
        country="GB", coverage_status="COVERED", lookup_outcome="MATCHED", match_found=True, registered_name="Acme Ltd"
    )
    control = {"legal_retry": found, "a7_budget": None}

    def count(name, value):
        def _run(*_a, **kw):
            calls[name] = calls.get(name, 0) + 1
            return value(kw) if callable(value) else value
        return _run

    def website(kw):
        with Sessions() as db:
            job = db.get(ResearchJob, kw["job_id"])
            ev = _evidence(db, job, title="home", at=datetime.now(timezone.utc))
            db.commit()
        return WebsiteReport(reachable=True, dns_resolved=True, domain="acme.co.uk", evidence_ids=[str(ev.id)]), []

    def a7(kw):
        control["a7_budget"] = kw["budget"].snapshot()
        return FinancialReport(), "deterministic", "rule", 0

    monkeypatch.setattr(graph_mod, "SessionLocal", Sessions)
    monkeypatch.setattr(graph_mod, "resolve_company_entity", lambda *_a, **_k: EntityResolutionResult(status="RESOLVED", confidence=0.9))
    monkeypatch.setattr(graph_mod, "run_a1_website_investigator", count("a1", website))
    monkeypatch.setattr(graph_mod, "run_a2_legal_investigator", count("a2", unavailable))
    monkeypatch.setattr(graph_mod, "run_a3_reputation_investigator", count("a3", (ReputationReport(search_available=True), [])))
    monkeypatch.setattr(graph_mod, "run_a4_business_investigator", count("a4", (BusinessActivityReport(), "deterministic", "rule", 0)))
    monkeypatch.setattr(graph_mod, "run_a7_financial_investigator", count("a7", a7))
    monkeypatch.setattr(graph_mod, "run_a8_regulatory_investigator", count("a8", (RegulatoryNewsReport(), "deterministic", "rule", 0)))
    monkeypatch.setattr(graph_mod, "run_a5_risk_investigator", count("a5", (RiskReport(), "deterministic", "rule", 0)))
    monkeypatch.setattr(graph_mod, "run_a6_with_session", count("a6", (OpportunityReport(), "deterministic", "rule", 0)))
    monkeypatch.setattr(graph_mod, "run_cross_verification", count("cross", [ConflictDraft(
        field="country", values=["GB", "DE"], evidence_ids=[], confidence=0.8, severity="MEDIUM", description="Country differs")]))
    monkeypatch.setattr(gate, "run_a2_legal_investigator", count("a2_retry", lambda _kw: control["legal_retry"]))
    return calls, control, unavailable


def _run(Sessions, job_id):
    status = graph_mod.execute_research_workflow(str(job_id))
    assert status in ("COMPLETED", "PARTIAL")
    with Sessions() as db:
        return db.get(ResearchJob, job_id)


def test_useful_re_research_reruns_stages_without_duplicate_rows(Sessions, workflow):
    calls, _, _ = workflow
    job = _run(Sessions, _job(Sessions))
    assert calls["a2_retry"] == 1
    assert calls["a4"] == calls["a7"] == calls["a8"] == 2
    with Sessions() as db:
        assert db.scalar(select(func.count(Conflict.id)).where(Conflict.job_id == job.id)) == 1
        keys = [(c.claim_type, c.claim_text) for c in db.scalars(select(Claim).where(Claim.job_id == job.id))]
    assert keys and len(keys) == len(set(keys))


def test_re_research_that_changes_nothing_goes_straight_to_risk(Sessions, workflow):
    calls, control, unavailable = workflow
    control["legal_retry"] = unavailable
    _run(Sessions, _job(Sessions))
    assert calls["a2_retry"] == 1
    assert calls["a4"] == calls["a7"] == calls["a8"] == calls["cross"] == 1
    assert calls["a5"] == calls["a6"] == 1


def test_financial_agent_sees_budget_already_planned(Sessions, workflow):
    _, control, _ = workflow
    _run(Sessions, _job(Sessions))
    snap = control["a7_budget"]
    # Standard depth with a known website plans A3 x2 and A8 x1. The A3 stub used none, so only A8's unit stays held.
    assert snap["allocations"] == {"A8_REGULATORY": 1}
    assert snap["pools"]["search"]["spent"] == 1


def test_claim_summary_and_checkpoint_are_saved_to_partial_results(Sessions, workflow):
    job = _run(Sessions, _job(Sessions))
    assert job.partial_results["claim_verification"]["total_claims"] >= 1
    assert job.partial_results["_checkpoint"]["execution_id"] == job.execution_id


def test_earlier_run_rows_are_kept_but_not_reported(Sessions, workflow):
    job_id = _job(Sessions, retry_count=1)
    old = NOW - timedelta(days=2)
    with Sessions() as db:
        job = db.get(ResearchJob, job_id)
        db.add(Conflict(company_id=job.company_id, job_id=job_id, field="old", description="old", created_at=old))
        db.add(AgentRun(job_id=job_id, agent="A4_BUSINESS", provider="retired_provider", created_at=old))
        db.commit()
    _run(Sessions, job_id)
    with Sessions() as db:
        assert db.scalar(select(func.count(Conflict.id)).where(Conflict.job_id == job_id, Conflict.field == "old")) == 1
        report = db.scalar(select(Report).where(Report.job_id == job_id, Report.format == "json")).summary_json["report"]
    assert "retired_provider" not in json.dumps(report)


# --------------------------------------------------------------------------- PIPE-12 stale rows


def test_reputation_agent_reuses_only_current_run_urls(Sessions, monkeypatch):
    job_id = _job(Sessions, started_at=NOW)
    url = "https://www.trustpilot.com/review/acme.co.uk"
    monkeypatch.setattr(
        a3_reputation, "search_web_public",
        lambda *_a, **_k: [SearchHit(title="Acme Ltd reviews acme.co.uk", url=url, snippet="Acme Ltd acme.co.uk customer reviews", provider="test")],
    )
    with Sessions() as db:
        job = db.get(ResearchJob, job_id)
        ev = _evidence(db, job, title="old", at=NOW - timedelta(days=2))
        ev.url = url
        db.commit()
        report, _ = a3_reputation.run_a3_reputation_investigator(
            db, company_id=job.company_id, job_id=job_id, company_name="Acme Ltd", country="GB",
            website_report=WebsiteReport(domain="acme.co.uk", reachable=True), evidence_since=NOW,
        )
    assert [m.source_url for m in report.mentions] == [url]


# --------------------------------------------------------------------------- PIPE-13 quota ledger


@pytest.fixture()
def open_quota(monkeypatch):
    monkeypatch.setattr(provider_manager, "is_provider_allowed", lambda _p: (True, None))
    monkeypatch.setattr(provider_manager, "is_circuit_open", lambda _p: (False, None))


def test_reservation_is_committed_before_the_external_call(Sessions, open_quota):
    job_id = _job(Sessions)
    with Sessions() as caller, Sessions() as other:
        reservation = provider_manager.reserve_quota(caller, "gdelt", job_id=job_id)
        assert not caller.new and not caller.dirty
        # Visible to another connection, so the transaction that held the advisory lock has ended.
        assert other.get(QuotaReservation, reservation.id).status == "RESERVED"


def test_usage_survives_agent_rollback(Sessions, open_quota):
    job_id = _job(Sessions)
    with Sessions() as caller:
        reservation = provider_manager.reserve_quota(caller, "gdelt", job_id=job_id)
        provider_manager.finalize_reservation(
            caller, reservation, provider="gdelt", operation="news", job_id=job_id, success=True)
        provider_manager.put_cached(caller, "gdelt", "k", "https://example.com", {"v": 1}, 60)
        caller.rollback()
    with Sessions() as db:
        assert db.get(QuotaReservation, reservation.id).status == "CONSUMED"
        assert db.scalar(select(func.sum(ProviderUsageLog.units)).where(ProviderUsageLog.job_id == job_id)) == 1
        assert provider_manager.get_cached(db, "gdelt", "k") == {"v": 1}


@pytest.mark.parametrize("provider, status, units", [("tavily", "CONSUMED", 1), ("groq", "CONSUMED", 1), ("gdelt", "RELEASED", 0)])
def test_failed_call_stays_charged_only_where_it_may_be_billed(Sessions, open_quota, provider, status, units):
    with Sessions() as db:
        reservation = provider_manager.reserve_quota(db, provider)
        assert reservation is not None
        provider_manager.finalize_reservation(
            db, reservation, provider=provider, operation="call", job_id=None, success=False, error="HTTP 503"
        )
    with Sessions() as db:
        row = db.scalar(select(QuotaReservation).where(QuotaReservation.provider == provider))
        assert (row.status, row.consumed_units) == (status, units)


def test_agent_rows_are_not_committed_by_the_ledger(Sessions, open_quota):
    job_id = _job(Sessions)
    with Sessions() as caller:
        job = caller.get(ResearchJob, job_id)
        caller.add(Conflict(company_id=job.company_id, job_id=job_id, field="pending", description="pending"))
        provider_manager.reserve_quota(caller, "gdelt", job_id=job_id)
        caller.rollback()
    with Sessions() as db:
        assert db.scalar(select(func.count(Conflict.id))) == 0


def test_in_flight_reservations_count_towards_the_job_limit(Sessions, open_quota):
    job_id = _job(Sessions)
    with Sessions() as db:
        provider_manager.reserve_quota(db, "gdelt", job_id=job_id)
        assert provider_manager.total_job_live_calls(db, job_id) == 1


# --------------------------------------------------------------------------- HTTP: stale rows and scopes


@pytest.fixture()
def api(Sessions):
    rate_limiter.reset()

    def _db():
        with Sessions() as db:
            yield db

    app.dependency_overrides[get_db] = _db
    yield TestClient(app)
    app.dependency_overrides.pop(get_db, None)


def _token(Sessions, role, scopes, **kw) -> dict[str, str]:
    raw, thash = generate_token()
    with Sessions() as db:
        user = User(email=f"{uuid.uuid4().hex}@test.local", full_name="T", role=role, is_active=kw.pop("is_active", True))
        db.add(user)
        db.flush()
        db.add(AccessToken(user_id=user.id, name="t", token_hash=thash, scopes=scopes, **kw))
        db.commit()
    return {"Authorization": f"Bearer {raw}"}


def owner_id(Sessions, headers):
    with Sessions() as db:
        return db.scalar(select(AccessToken.user_id).where(AccessToken.token_hash == hash_token(headers["Authorization"][7:])))


def _retried_job(Sessions, **kw):
    job_id = _job(Sessions, retry_count=1, **kw)
    with Sessions() as db:
        job = db.get(ResearchJob, job_id)
        for title, at in (("old", NOW - timedelta(days=2)), ("new", NOW + timedelta(seconds=1))):
            _evidence(db, job, title=title, at=at)
            db.add(Conflict(company_id=job.company_id, job_id=job_id, field=title, description=title, created_at=at))
        db.add(TriageDecision(company_id=job.company_id, job_id=job_id, tier="LOW", action="PROCEED", rule_fired="r", decided_by="system"))
        db.commit()
    return job_id


def test_endpoints_return_only_the_current_run(Sessions, api):
    headers = _token(Sessions, "analyst", ["read", "write"])
    job_id = _retried_job(Sessions, status="RUNNING", started_at=NOW, created_by_user_id=owner_id(Sessions, headers))
    assert [e["title"] for e in api.get(f"/api/v1/research/{job_id}/evidence", headers=headers).json()["data"]] == ["new"]
    assert [c["field"] for c in api.get(f"/api/v1/research/{job_id}/conflicts", headers=headers).json()["data"]] == ["new"]
    assert api.get(f"/api/v1/research/{job_id}/triage", headers=headers).status_code == 404
    feedback = api.post(f"/api/v1/research/{job_id}/feedback", headers=headers, json={"verdict_correct": True, "reason": "ok"})
    assert feedback.status_code == 404


def test_waiting_retry_shows_no_rows_from_the_previous_run(Sessions, api):
    job_id = _job(Sessions, retry_count=1, status="QUEUED")
    with Sessions() as db:
        _evidence(db, db.get(ResearchJob, job_id), title="old", at=datetime.now(timezone.utc))
        db.commit()
    headers = _token(Sessions, "viewer", ["read"])
    assert api.get(f"/api/v1/research/{job_id}/evidence", headers=headers).json()["data"] == []


def test_mcp_tools_return_only_the_current_run(Sessions):
    job_id = _retried_job(Sessions, status="RUNNING", started_at=NOW)
    with Sessions() as db:
        user = User(email="m@test.local", full_name="M", role="analyst", is_active=True)
        db.add(user)
        db.commit()
        evidence = mcp.execute_mcp_tool(db, user=user, tool_name="get_evidence", arguments={"job_id": str(job_id)})
        state = mcp.execute_mcp_tool(db, user=user, tool_name="get_research_status", arguments={"job_id": str(job_id)})
    assert [e["title"] for e in evidence["evidence"]] == ["new"]
    assert state["triage"] is None


@pytest.mark.parametrize("held, required, ok", [
    (["read"], "read", True), (["read"], "write", False), (["write"], "read", True), (["write"], "mcp:read", False),
    (["mcp:write"], "mcp:read", True), (["mcp:read"], "mcp:write", False), (["write"], "admin", False),
    (["admin"], "mcp:write", True), ([], "read", False), (None, "read", False),
])
def test_scope_rules(held, required, ok):
    assert scope_satisfies(held, required) is ok


def test_read_only_token_cannot_write_but_can_log_out(Sessions, api):
    headers = _token(Sessions, "admin", ["read"])
    assert api.get("/api/v1/auth/me", headers=headers).status_code == 200
    assert api.post("/api/v1/auth/tokens", headers=headers, json={"name": "x-token"}).status_code == 403
    assert api.post("/api/v1/auth/logout", headers=headers).status_code == 200
    assert api.get("/api/v1/auth/me", headers=headers).status_code == 401


def test_admin_routes_need_the_admin_scope_as_well_as_the_role(Sessions, api, monkeypatch):
    monkeypatch.setattr("app.api.v1.research.recover_outbox_events", lambda *_a, **_k: 0)
    url = "/api/v1/research/outbox/recover"
    assert api.post(url, headers=_token(Sessions, "admin", ["read", "write"])).status_code == 403
    assert api.post(url, headers=_token(Sessions, "manager", ["admin"])).status_code == 403
    assert api.post(url, headers=_token(Sessions, "admin", ["admin"])).status_code == 200


@pytest.mark.parametrize("role, held, requested, expected", [
    ("analyst", ["write"], ["read", "write"], 201),
    ("analyst", ["write"], ["mcp:read", "mcp:write"], 201),
    ("analyst", ["write"], ["admin"], 403),
    ("admin", ["write"], ["admin"], 403),
    ("admin", ["admin"], ["admin"], 201),
    ("admin", ["admin"], ["everything"], 422),
    ("admin", ["admin"], [], 422),
])
def test_token_minting_limits(Sessions, api, role, held, requested, expected):
    response = api.post("/api/v1/auth/tokens", headers=_token(Sessions, role, held), json={"name": "new-token", "scopes": requested})
    assert response.status_code == expected


def test_mcp_http_scopes(Sessions, api):
    prefix = next(r.path for r in app.routes if getattr(r, "endpoint", None) is mcp.mcp_jsonrpc_endpoint)

    def call(headers, method, **params):
        return api.post(prefix, headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).status_code

    read = _token(Sessions, "analyst", ["mcp:read"])
    assert call(_token(Sessions, "analyst", ["read", "write"]), "tools/list") == 403
    assert call(read, "tools/list") == 200
    assert call(read, "tools/call", name="research_company", arguments={"company_name": "Acme", "country": "GB"}) == 403


@pytest.mark.parametrize("kw, message", [
    ({"expires_at": NOW - timedelta(hours=1)}, "expired"),
    ({"is_active": False}, "inactive"),
    ({"revoked_at": NOW}, "revoked"),
    ({"scopes": ["read"]}, "mcp:read"),
    ({}, None),
])
def test_stdio_mcp_checks_token_on_each_request(Sessions, monkeypatch, kw, message):
    headers = _token(Sessions, "analyst", kw.pop("scopes", ["mcp:read"]), **kw)
    out = io.StringIO()
    monkeypatch.setenv("VE_MCP_TOKEN", headers["Authorization"].removeprefix("Bearer "))
    monkeypatch.setattr(mcp, "SessionLocal", Sessions)
    monkeypatch.setattr("sys.stdin", io.StringIO('{"id": 1, "method": "tools/list"}\n'))
    monkeypatch.setattr("sys.stdout", out)
    mcp.run_stdio_mcp_loop()
    reply = json.loads(out.getvalue())
    if message:
        assert message in reply["error"]["message"]
    else:
        assert reply["result"]["tools"]
