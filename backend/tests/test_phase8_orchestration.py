from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import OperationalError

from app.schemas.research import (
    BusinessActivityReport,
    ClaimOut,
    ClaimVerificationSummary,
    EntityResolutionResult,
    LegalReport,
    ReputationReport,
    WebsiteReport,
)
from app.services.orchestrator.graph import (
    _build_langgraph,
    _merge_unique_list,
    _update_job_progress,
    execute_research_workflow,
)
from app.services.orchestrator.quality_gate import (
    MAX_RE_RESEARCH_ROUNDS,
    apply_privacy_filter,
    evaluate_research_quality_gate,
)
from app.services.pipeline.curator import CollectedEvidenceBundle


def test_phase8_graph_topology_fan_out_fan_in_and_conditional_edges() -> None:
    compiled = _build_langgraph(attempt_no=1)
    graph_repr = compiled.get_graph()
    nodes = set(graph_repr.nodes.keys())
    expected_nodes = {
        "privacy_filter",
        "entity_resolution",
        "research_planner",
        "a1_website",
        "a2_legal",
        "a3_reputation",
        "collector",
        "curator",
        "a4_business",
        "a7_a8",
        "cross_verifier",
        "claim_verification",
        "quality_gate",
        "targeted_re_research",
        "a5_a6",
        "scoring_triage",
        "report_generation",
        "final_fact_check",
        "finalize",
    }
    assert expected_nodes <= nodes

    edges = {(e.source, e.target) for e in graph_repr.edges}
    assert ("__start__", "privacy_filter") in edges
    assert ("privacy_filter", "entity_resolution") in edges  # privacy before external discovery (AutoRepair Fix 5)
    assert ("a1_website", "a2_legal") in edges
    assert ("a1_website", "a3_reputation") in edges
    assert ("a2_legal", "collector") in edges
    assert ("a3_reputation", "collector") in edges
    assert ("cross_verifier", "claim_verification") in edges
    assert ("claim_verification", "quality_gate") in edges
    assert ("quality_gate", "targeted_re_research") in edges
    assert ("targeted_re_research", "collector") in edges
    assert ("quality_gate", "a5_a6") in edges
    assert ("a5_a6", "scoring_triage") in edges
    assert ("scoring_triage", "report_generation") in edges
    assert ("report_generation", "final_fact_check") in edges
    assert ("final_fact_check", "finalize") in edges


def test_state_reducers_and_privacy_filter() -> None:
    merged = _merge_unique_list(["a", "b"], ["b", "c"])
    assert merged == ["a", "b", "c"]

    scrubbed = apply_privacy_filter(
        {
            "company_name": "Acme Corp",
            "contact_email": "secret@acme.com",
            "phone": "+1-555-0100",
            "notes": "private sales note",
        }
    )
    assert scrubbed["company_name"] == "Acme Corp"
    assert "contact_email" not in scrubbed
    assert "phone" not in scrubbed
    assert "notes" not in scrubbed


def test_quality_gate_bounded_loops_and_quota_exhaustion() -> None:
    er = EntityResolutionResult(status="RESOLVED", confidence=0.9)
    w_missing = WebsiteReport(domain="acme.example", reachable=False)
    l_unavail = LegalReport(country="US", coverage_status="COVERED", lookup_outcome="REGISTRY_UNAVAILABLE")
    r_missing = ReputationReport(search_available=False)
    b_empty = BusinessActivityReport()
    c_sum = ClaimVerificationSummary(
        total_claims=1,
        claims=[ClaimOut(claim_type="legal_registration", subject="Acme", claim_text="Reg", verification_status="UNVERIFIED")],
    )
    bundle_empty = CollectedEvidenceBundle(independent_group_count=0)

    # Round 0 with remaining time and quota -> triggers targeted re-research
    qg0 = evaluate_research_quality_gate(
        entity_resolution=er,
        website_report=w_missing,
        legal_report=l_unavail,
        reputation_report=r_missing,
        business_report=b_empty,
        claim_summary=c_sum,
        conflicts=[],
        bundle=bundle_empty,
        re_research_round=0,
        remaining_seconds=60.0,
        has_provider_quota=True,
    )
    assert qg0.sufficient is False
    assert qg0.can_re_research is True
    assert "a1_website" in qg0.stages_to_retry
    assert "a2_legal" in qg0.stages_to_retry

    # Round == MAX_RE_RESEARCH_ROUNDS (2) -> bounded stop, never infinite loop
    qg_max = evaluate_research_quality_gate(
        entity_resolution=er,
        website_report=w_missing,
        legal_report=l_unavail,
        reputation_report=r_missing,
        business_report=b_empty,
        claim_summary=c_sum,
        conflicts=[],
        bundle=bundle_empty,
        re_research_round=MAX_RE_RESEARCH_ROUNDS,
        remaining_seconds=60.0,
        has_provider_quota=True,
    )
    assert qg_max.can_re_research is False

    # Exhausted time or quota -> stops re-research
    qg_no_quota = evaluate_research_quality_gate(
        entity_resolution=er,
        website_report=w_missing,
        legal_report=l_unavail,
        reputation_report=r_missing,
        business_report=b_empty,
        claim_summary=c_sum,
        conflicts=[],
        bundle=bundle_empty,
        re_research_round=0,
        remaining_seconds=60.0,
        has_provider_quota=False,
    )
    assert qg_no_quota.can_re_research is False

    qg_timeout = evaluate_research_quality_gate(
        entity_resolution=er,
        website_report=w_missing,
        legal_report=l_unavail,
        reputation_report=r_missing,
        business_report=b_empty,
        claim_summary=c_sum,
        conflicts=[],
        bundle=bundle_empty,
        re_research_round=0,
        remaining_seconds=1.0,
        has_provider_quota=True,
    )
    assert qg_timeout.can_re_research is False


def test_progress_never_moves_backwards() -> None:
    job = SimpleNamespace(
        id=uuid.uuid4(),
        status="RUNNING",
        current_stage="QUALITY_GATE_DONE",
        progress_pct=85,
        partial_results={},
    )

    class _FakeDB:
        def scalar(self, *_a, **_kw):
            return job

        def commit(self) -> None:
            pass

    _update_job_progress(_FakeDB(), job, stage="COLLECTOR_DONE", progress_pct=55)
    assert job.progress_pct == 85
    assert job.current_stage == "QUALITY_GATE_DONE"

    _update_job_progress(_FakeDB(), job, stage="FINAL_FACT_CHECK_DONE", progress_pct=98)
    assert job.progress_pct == 98
    assert job.current_stage == "FINAL_FACT_CHECK_DONE"


def test_duplicate_execution_cancellation_and_neon_disconnection(monkeypatch: pytest.MonkeyPatch) -> None:
    job_id = str(uuid.uuid4())

    # 1. Stale execution_id is skipped
    class _StaleSession:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def scalar(self, *_a, **_kw):
            return SimpleNamespace(id=uuid.UUID(job_id), execution_id="current-exec", status="QUEUED")

    monkeypatch.setattr("app.services.orchestrator.graph.SessionLocal", lambda: _StaleSession())
    assert execute_research_workflow(job_id, execution_id="old-exec") == "SKIPPED"

    # 2. Cancelled job returns CANCELLED immediately without executing
    class _CancelledSession:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def scalar(self, *_a, **_kw):
            return SimpleNamespace(id=uuid.UUID(job_id), execution_id="exec-1", status="CANCELLED")

    monkeypatch.setattr("app.services.orchestrator.graph.SessionLocal", lambda: _CancelledSession())
    assert execute_research_workflow(job_id, execution_id="exec-1") == "CANCELLED"

    # 3. Neon disconnection raises OperationalError cleanly (no silent hang)
    class _BrokenSession:
        def __enter__(self):
            raise OperationalError("SELECT 1", {}, Exception("Neon connection lost"))

        def __exit__(self, *_args):
            pass

    monkeypatch.setattr("app.services.orchestrator.graph.SessionLocal", lambda: _BrokenSession())
    with pytest.raises(OperationalError):
        execute_research_workflow(job_id)


def test_worker_restart_recovery_with_allow_running_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    job_uuid = uuid.uuid4()
    comp_uuid = uuid.uuid4()
    job_obj = SimpleNamespace(
        id=job_uuid,
        company_id=comp_uuid,
        lead_id=None,
        execution_id="exec-restart",
        status="RUNNING",
        depth="quick",
        retry_count=1,
        created_at=datetime.now(timezone.utc),
        started_at=None,
        current_stage="A4_BUSINESS_DONE",
        progress_pct=70,
        error_message=None,
        partial_results={},
    )
    comp_obj = SimpleNamespace(id=comp_uuid, name="Restart Corp", domain="restart.example", country="US", industry="SaaS")

    session_count = {"n": 0}

    class _RestartSession:
        def __init__(self) -> None:
            session_count["n"] += 1
            self.session_idx = session_count["n"]
            self.calls = 0

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def scalar(self, *_a, **_kw):
            self.calls += 1
            if self.session_idx == 1:
                return job_obj if self.calls == 1 else comp_obj
            return "COMPLETED"

        def query(self, *_a, **_kw):
            return SimpleNamespace(filter=lambda *_f, **_kf: SimpleNamespace(count=lambda: 0))

        def commit(self) -> None:
            pass

    invoked = {"called": False}

    class _FakeGraph:
        def invoke(self, state):
            invoked["called"] = True
            assert state["re_research_round"] == 0
            return state

    monkeypatch.setattr("app.services.orchestrator.graph.SessionLocal", lambda: _RestartSession())
    monkeypatch.setattr("app.services.orchestrator.graph._build_langgraph", lambda **_kw: _FakeGraph())
    res = execute_research_workflow(str(job_uuid), allow_running_retry=True, execution_id="exec-restart")
    assert invoked["called"] is True
    assert res == "COMPLETED"
