"""Regression coverage for the Microsoft/US failure at 85%, without live providers."""
import uuid
from types import SimpleNamespace
from unittest.mock import Mock, create_autospec

import pytest

from app.schemas.research import LegalReport, ReputationReport, WebsiteReport
from app.services.orchestrator import quality_gate as gate
from app.services.orchestrator.outbox import _record_dispatch_failure, dispatch_outbox_events
from app.services.providers.search import SearchHit


def test_followup_uses_real_agent_signatures_and_return_shapes(monkeypatch):
    db = Mock()
    website = WebsiteReport(reachable=True, domain="microsoft.com")
    legal = LegalReport(country="US", coverage_status="COVERED")
    reputation = ReputationReport(search_available=True)
    # Autospec enforces the production signatures: permissive **kwargs mocks hid
    # invalid budget/official_domain arguments and wrong tuple lengths previously.
    a1 = create_autospec(gate.run_a1_website_investigator, return_value=(website, ["page"]))
    a2 = create_autospec(gate.run_a2_legal_investigator, return_value=legal)
    a3 = create_autospec(gate.run_a3_reputation_investigator, return_value=(reputation, ["hit"]))
    search = create_autospec(gate.search_web_public, return_value=[SearchHit("Microsoft", "https://microsoft.com", "Official site", "test")])
    evidence = create_autospec(gate.create_evidence)
    for name, replacement in [("run_a1_website_investigator", a1), ("run_a2_legal_investigator", a2), ("run_a3_reputation_investigator", a3), ("search_web_public", search), ("create_evidence", evidence)]:
        monkeypatch.setattr(gate, name, replacement)
    job_id = uuid.uuid4()
    monkeypatch.setattr(gate.provider_manager, "is_provider_configured", lambda p: True)
    updates = gate.run_targeted_re_research(
        db, company_id=uuid.uuid4(), job_id=job_id, company_name="Microsoft", country="US",
        supplied_website=None, website_report=WebsiteReport(reachable=False),
        legal_report=legal, reputation_report=ReputationReport(search_available=True),
        quality_gate=gate.QualityGateResult(sufficient=False, stages_to_retry=["a1_website", "a2_legal", "a3_reputation"], reformulated_queries=["already tried", "Microsoft official", "Microsoft official"]),
        tried_queries={"already tried"}, depth="standard", re_research_round=0,
    )
    assert updates["website_report"] == website.model_dump()
    assert updates["legal_report"] == legal.model_dump()
    assert updates["reputation_report"] == reputation.model_dump()
    assert updates["pages"] == ["page"]
    assert updates["reputation_hits"] == ["hit"]
    assert updates["re_research_round"] == 1
    assert a1.call_args.kwargs["country"] == "US"
    assert a2.call_args.kwargs["website_report"] is website
    assert a3.call_args.kwargs["website_report"] is website
    search.assert_called_once_with(db, "Microsoft official", max_results=3, job_id=job_id)
    evidence.assert_called_once()


@pytest.mark.parametrize("status", ["FAILED", "COMPLETED", "PARTIAL", "CANCELLED", "RUNNING", "RETRYING"])
def test_execution_status_is_not_overwritten_as_queue_failure(status):
    job = SimpleNamespace(status=status, current_stage=status, progress_pct=85, error_message="Original worker error")
    event = SimpleNamespace(delivery_status="DISPATCHED", last_error=None, attempts=1, payload={})
    _record_dispatch_failure(event, job, TypeError("unexpected keyword argument 'budget'"))
    assert job.current_stage == status
    assert job.progress_pct == 85
    assert job.error_message == "Original worker error"
    assert event.delivery_status == "DELIVERED"
    assert event.last_error is None


def test_real_broker_failure_still_remains_retryable():
    job = SimpleNamespace(status="DISPATCHED", current_stage="DISPATCHED", progress_pct=2)
    event = SimpleNamespace(delivery_status="DISPATCHED", last_error=None, attempts=1, payload={})
    _record_dispatch_failure(event, job, ConnectionError("Broker unavailable"))
    assert job.status == "QUEUED"
    assert job.current_stage == "WAITING_FOR_WORKER"
    assert event.delivery_status == "PENDING"
    assert "_next_retry_at" in event.payload


def test_eager_failure_refreshes_stale_job_before_handling(monkeypatch):
    from app.services.orchestrator import outbox
    job_id = uuid.uuid4()
    event = SimpleNamespace(id=uuid.uuid4(), job_id=job_id, event_type="RESEARCH_JOB_CREATED", payload={"job_id": str(job_id)}, attempts=0)
    job = SimpleNamespace(status="QUEUED", execution_id="execution", partial_results={})
    db = Mock()
    db.scalars.return_value.all.return_value = [event.id]
    db.scalar.side_effect = [event, job, job]
    def refresh(instance, **kwargs):
        assert instance is job
        job.status = "FAILED"
        job.current_stage = "FAILED"
        job.error_message = "Research failed (TypeError)"
    db.refresh.side_effect = refresh
    monkeypatch.setattr(outbox, "get_settings", lambda: SimpleNamespace(celery_task_always_eager=True))
    monkeypatch.setattr(outbox, "enqueue_research_job", Mock(side_effect=TypeError("bad argument")))
    assert dispatch_outbox_events(db) == 0
    db.refresh.assert_called_once_with(job, with_for_update=True)
    assert job.status == "FAILED"
    assert job.current_stage == "FAILED"
    assert event.delivery_status == "DELIVERED"


def test_eager_success_returns_current_job_status(monkeypatch):
    from app.services.orchestrator import outbox
    job_id = uuid.uuid4()
    event = SimpleNamespace(id=uuid.uuid4(), job_id=job_id, event_type="RESEARCH_JOB_CREATED", payload={"job_id": str(job_id)}, attempts=0)
    job = SimpleNamespace(status="QUEUED", execution_id="execution", partial_results={})
    db = Mock()
    db.scalars.return_value.all.return_value = [event.id]
    db.scalar.side_effect = [event, job]
    db.refresh.side_effect = lambda instance: setattr(instance, "status", "PARTIAL")
    monkeypatch.setattr(outbox, "get_settings", lambda: SimpleNamespace(celery_task_always_eager=True))
    monkeypatch.setattr(outbox, "enqueue_research_job", Mock())
    assert dispatch_outbox_events(db) == 1
    assert job.status == "PARTIAL"
    assert event.delivery_status == "DELIVERED"


def test_report_does_not_claim_fact_check_passed_by_default():
    from datetime import datetime, timezone
    from app.schemas.reports import ReportMetadata
    assert not ReportMetadata(research_date=datetime.now(timezone.utc), completion_status="FAILED").fact_check_passed
