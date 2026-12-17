"""Batch 10: fewer database trips per request, and lead submission that does not wait for the queue."""
from __future__ import annotations

import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.pool import QueuePool

from app.core.config import get_settings
from app.db import session as db_session
from app.db.models import AccessToken, Company, Lead, OutboxEvent, ResearchJob, User
from app.services.orchestrator import outbox
from app.services.pipeline.normalization import normalize_company_name
from app.services.providers.manager import provider_manager
from tests.test_improve_batch2 import Sessions, _job, _token, api, owner_id  # noqa: F401  (fixtures)


@pytest.fixture()
def queue_mode(monkeypatch):
    """Normal (not eager) mode, with the background dispatch recorded instead of run."""
    monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "false")
    get_settings.cache_clear()
    calls: list[str] = []
    monkeypatch.setattr(outbox, "_dispatch_in_own_session", lambda: calls.append("dispatch"))
    yield calls
    monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "true")
    get_settings.cache_clear()


@pytest.fixture()
def statements(Sessions):  # noqa: F811
    seen: list[str] = []
    engine = Sessions.kw["bind"]

    def _record(_conn, _cursor, statement, *_args):
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", _record)
    yield seen
    event.remove(engine, "before_cursor_execute", _record)


def _submit(api, headers, **over):  # noqa: F811
    body = {"company_name": "Speedy Ltd", "website": "https://speedy.example", "country": "GB", **over}
    return api.post("/api/v1/leads", headers=headers, json=body)


# --------------------------------------------------------------------------- submitting a lead


def test_submit_answers_before_dispatch_and_keeps_the_event(Sessions, api, queue_mode, statements):  # noqa: F811
    headers = _token(Sessions, "analyst", ["read", "write"], last_used_at=datetime.now(timezone.utc))
    statements.clear()
    r = _submit(api, headers)
    assert r.status_code == 202
    assert len(statements) <= 7, statements  # sign-in, lookup, five inserts; the rest happens afterwards
    data = r.json()["data"]
    assert (data["latest_job_status"], data["deduplicated"], data["company_name"]) == ("QUEUED", False, "Speedy Ltd")
    assert data["created_at"] and data["triage_tier"] is None
    assert queue_mode == ["dispatch"]
    with Sessions() as db:
        row = db.scalar(select(OutboxEvent))
        assert (row.delivery_status, str(row.job_id)) == ("PENDING", data["latest_job_id"])


def test_repeat_submit_returns_the_same_lead_with_its_current_status(Sessions, api, queue_mode):  # noqa: F811
    headers = _token(Sessions, "analyst", ["read", "write"])
    first = _submit(api, headers).json()["data"]
    with Sessions() as db:
        db.get(ResearchJob, uuid.UUID(first["latest_job_id"])).status = "COMPLETED"
        db.commit()
    again = _submit(api, headers).json()["data"]
    assert (again["id"], again["deduplicated"], again["latest_job_status"]) == (first["id"], True, "COMPLETED")
    assert _submit(api, headers, idempotency_key="k1").status_code == 202
    assert _submit(api, headers, idempotency_key="k1").status_code == 409


def test_new_lead_reuses_the_company_with_the_same_domain(Sessions, api, queue_mode):  # noqa: F811
    headers = _token(Sessions, "analyst", ["read", "write"])
    with Sessions() as db:
        for domain in (None, "speedy.example"):
            db.add(Company(name="Speedy Ltd", normalized_name=normalize_company_name("Speedy Ltd"), domain=domain, country="GB"))
        db.commit()
    company_id = _submit(api, headers).json()["data"]["company_id"]
    with Sessions() as db:
        chosen = db.get(Company, uuid.UUID(company_id))
        assert chosen.domain == "speedy.example"
        assert len(list(db.scalars(select(Company)))) == 2
        assert len(list(db.scalars(select(Lead)))) == 1


def test_failed_background_dispatch_is_left_for_the_sweeper(monkeypatch):
    def _down():
        raise OperationalError("x", {}, Exception("connection closed"))

    monkeypatch.setattr(outbox, "session_scope", _down)
    outbox._dispatch_in_own_session()  # must not raise: the user already has the answer


def test_csv_import_and_retry_also_dispatch_afterwards(Sessions, api, queue_mode):  # noqa: F811
    headers = _token(Sessions, "analyst", ["read", "write"])
    files = {"file": ("leads.csv", b"company_name,country\nOne Ltd,GB\nTwo Ltd,US\n", "text/csv")}
    r = api.post("/api/v1/leads/import", headers=headers, files=files)
    assert (r.status_code, r.json()["data"]["created_count"]) == (202, 2)
    job_id = _job(Sessions, status="COMPLETED", created_by_user_id=owner_id(Sessions, headers))
    r = api.post(f"/api/v1/research/{job_id}/retry", headers=headers)
    assert (r.status_code, r.json()["data"]["status"]) == (202, "QUEUED")
    assert queue_mode == ["dispatch", "dispatch"]


# --------------------------------------------------------------------------- sign-in check


def test_sign_in_is_one_query_and_last_used_is_written_at_most_every_five_minutes(Sessions, api, statements):  # noqa: F811
    headers = _token(Sessions, "viewer", ["read"])
    statements.clear()
    assert api.get("/api/v1/leads", headers=headers).status_code == 200
    assert [s.split()[0] for s in statements] == ["SELECT", "UPDATE", "SELECT"]
    statements.clear()
    assert api.get("/api/v1/leads", headers=headers).status_code == 200
    assert [s.split()[0] for s in statements] == ["SELECT", "SELECT"]
    with Sessions() as db:
        token = db.scalar(select(AccessToken))
        token.last_used_at = datetime.now(timezone.utc) - timedelta(minutes=6)
        db.commit()
    statements.clear()
    api.get("/api/v1/leads", headers=headers)
    assert "UPDATE" in [s.split()[0] for s in statements]


@pytest.mark.parametrize("change", ["revoke", "expire", "deactivate"])
def test_access_still_ends_at_once(Sessions, api, change):  # noqa: F811
    headers = _token(Sessions, "viewer", ["read"])
    assert api.get("/api/v1/leads", headers=headers).status_code == 200
    with Sessions() as db:
        token = db.scalar(select(AccessToken))
        if change == "revoke":
            token.revoked_at = datetime.now(timezone.utc)
        elif change == "expire":
            token.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        else:
            db.scalar(select(User)).is_active = False
        db.commit()
    assert api.get("/api/v1/leads", headers=headers).status_code == 401


# --------------------------------------------------------------------------- pages


@pytest.mark.parametrize("path, most", [
    ("/api/v1/research/dashboard/stats", 3),
    ("/api/v1/research/{job}?include_details=false&include_report=false", 4),
    ("/api/v1/companies/{company}?include_details=false", 3),
])
def test_pages_stay_within_their_query_budget(Sessions, api, statements, path, most):  # noqa: F811
    headers = _token(Sessions, "viewer", ["read"], last_used_at=datetime.now(timezone.utc))
    job_id = _job(Sessions, status="QUEUED", created_by_user_id=owner_id(Sessions, headers))
    with Sessions() as db:
        company_id = db.get(ResearchJob, job_id).company_id
    statements.clear()
    r = api.get(path.format(job=job_id, company=company_id), headers=headers)
    assert r.status_code == 200
    assert len(statements) <= most, statements


def test_dashboard_totals(Sessions, api):  # noqa: F811
    headers = _token(Sessions, "viewer", ["read"])
    for status in ("COMPLETED", "PARTIAL", "QUEUED", "RUNNING", "FAILED"):
        _job(Sessions, status=status, created_by_user_id=owner_id(Sessions, headers))
    data = api.get("/api/v1/research/dashboard/stats", headers=headers).json()["data"]
    assert (data["research_completed"], data["research_partial"], data["research_running"], data["research_failures"]) == (2, 1, 2, 1)
    assert data["triage_distribution"] == {"LOW": 0, "MEDIUM": 0, "HIGH": 0}
    assert data["opportunity_overview"] == {"average_opportunity_score": 0.0, "high_opportunity_count": 0}


def test_company_page_rejects_a_job_of_another_company(Sessions, api):  # noqa: F811
    headers = _token(Sessions, "viewer", ["read"])
    mine, other = (_job(Sessions, created_by_user_id=owner_id(Sessions, headers)) for _ in range(2))
    with Sessions() as db:
        company_id = db.get(ResearchJob, mine).company_id
        other_company = db.get(ResearchJob, other).company_id
    assert company_id != other_company
    assert api.get(f"/api/v1/companies/{company_id}?job_id={other}", headers=headers).status_code == 404
    assert api.get(f"/api/v1/companies/{company_id}?job_id={mine}", headers=headers).json()["data"]["job"]["id"] == str(mine)
    assert api.get(f"/api/v1/companies/{uuid.uuid4()}", headers=headers).status_code == 404


# --------------------------------------------------------------------------- connections


def test_only_idle_connections_are_pinged_and_dropped_ones_are_replaced(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'p.db'}", poolclass=QueuePool, pool_size=1)
    db_session._ping_idle_connections(engine)
    pings: list[int] = []
    alive = [True]

    def _ping(_connection):
        pings.append(1)
        if not alive[0]:
            raise OperationalError("ping", {}, Exception("server closed the connection"))
        return True

    monkeypatch.setattr(engine.dialect, "do_ping", _ping)
    for _ in range(3):
        with engine.connect() as conn:
            first = conn.connection.driver_connection
    assert pings == []

    real = time.monotonic
    monkeypatch.setattr(db_session.time, "monotonic", lambda: real() + 60)
    with engine.connect() as conn:
        assert conn.connection.driver_connection is first
    assert len(pings) == 1

    alive[0] = False
    monkeypatch.setattr(db_session.time, "monotonic", lambda: real() + 180)
    with engine.connect() as conn:
        assert conn.connection.driver_connection is not first
    engine.dispose()


def test_read_session_autocommits_but_the_quota_lock_gets_a_real_transaction(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'q.db'}")
    monkeypatch.setattr(db_session, "_engine", engine)
    with db_session._read_session() as db:
        assert db.connection().get_execution_options()["isolation_level"] == "AUTOCOMMIT"
        with provider_manager._ledger_session(db) as ledger:
            assert isinstance(ledger, Session)
            assert ledger.connection().get_execution_options().get("isolation_level") is None
    engine.dispose()


def test_leads_can_be_split_by_research_outcome(Sessions, api, queue_mode):  # noqa: F811
    headers = _token(Sessions, "admin", ["read", "write"])
    jobs = {}
    for status in ("COMPLETED", "PARTIAL", "RUNNING", "FAILED", "CANCELLED"):
        jobs[status] = _submit(api, headers, company_name=f"{status} Ltd", website=None).json()["data"]["latest_job_id"]
    with Sessions() as db:
        for status, job_id in jobs.items():
            db.get(ResearchJob, uuid.UUID(job_id)).status = status
        company = Company(name="No Job Ltd", normalized_name="no job", country="GB")
        db.add(company)
        db.flush()
        db.add(Lead(company_id=company.id, company_name="No Job Ltd", contact_email="", country="GB", idempotency_key="no-job"))
        db.commit()

    def names(query):
        return {lead["company_name"] for lead in api.get(f"/api/v1/leads{query}", headers=headers).json()["data"]}

    assert names("?research=finished") == {"COMPLETED Ltd", "PARTIAL Ltd"}
    assert names("?research=failed") == {"FAILED Ltd", "CANCELLED Ltd"}
    assert names("?research=active") == {"RUNNING Ltd", "No Job Ltd"}
    assert names("") == names("?research=finished") | names("?research=failed") | names("?research=active")
    assert api.get("/api/v1/leads?research=other", headers=headers).status_code == 422
