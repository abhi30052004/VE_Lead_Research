"""Batch 15: CSV import saves many rows per database trip, and one bad row no longer spoils the rest."""
from __future__ import annotations

import pytest
from sqlalchemy import event, func, select, text
from sqlalchemy.exc import DataError

from app.api.v1 import leads as leads_api
from app.db.models import AuditLog, Company, Lead, OutboxEvent, ResearchJob
from app.schemas.leads import LeadCreate
from app.services.orchestrator.intake import intake_lead, intake_leads
from tests.test_improve_batch2 import Sessions, _token, api  # noqa: F401
from tests.test_improve_batch10 import queue_mode, statements  # noqa: F401


@pytest.fixture()
def upload(Sessions, api, queue_mode):  # noqa: F811
    headers = _token(Sessions, "analyst", ["read", "write"])

    def _send(text: str):
        return api.post("/api/v1/leads/import", headers=headers, files={"file": ("leads.csv", text.encode(), "text/csv")})
    return _send


def _rows(count: int, start: int = 0) -> str:
    return "company_name,website,country\n" + "".join(f"Firm {n} Ltd,https://firm{n}.example,GB\n" for n in range(start, start + count))


def _counts(Sessions):  # noqa: F811
    with Sessions() as db:
        return [db.scalar(select(func.count()).select_from(model)) for model in (Company, Lead, ResearchJob, OutboxEvent)]


def test_number_of_statements_does_not_grow_with_the_rows(upload, statements, Sessions):  # noqa: F811
    used = []
    for count, start in ((2, 0), (100, 1000)):
        statements.clear()
        assert upload(_rows(count, start)).json()["data"]["created_count"] == count
        used.append(len(statements))
    assert used[1] <= used[0] <= 12  # the first request also records that the token was used
    assert _counts(Sessions) == [102] * 4


def test_every_lead_is_complete_and_linked(upload, Sessions):  # noqa: F811
    data = upload("company_name,website,email,country,industry,notes\n Acme Ltd ,acme.com,Hi@Acme.com,gb,Tech,call\n").json()["data"]
    with Sessions() as db:
        lead, job, event_row, audit = (db.scalar(select(model)) for model in (Lead, ResearchJob, OutboxEvent, AuditLog))
        assert (lead.company_name, lead.website, lead.contact_email, lead.country, lead.industry, lead.notes, lead.source) == (
            "Acme Ltd", "https://acme.com", "hi@acme.com", "GB", "Tech", "call", "csv")
        assert lead.company.normalized_name == "acme" and lead.company.domain == "acme.com"
        assert job.lead_id == lead.id and job.company_id == lead.company_id and job.idempotency_key == f"job:{lead.idempotency_key}"
        assert event_row.job_id == job.id and event_row.payload["execution_id"] == job.execution_id
        assert audit.action == "LEAD_INTAKE" and audit.target_id == str(lead.id)
    assert (data["lead_ids"], data["job_ids"]) == ([str(lead.id)], [str(job.id)])


def test_repeats_in_the_file_and_second_uploads_are_recognised(upload, Sessions):  # noqa: F811
    text = _rows(2) + "Firm 0 Ltd,https://firm0.example,GB\n"
    first, second = upload(text).json()["data"], upload(text).json()["data"]
    assert (first["created_count"], first["deduplicated_count"]) == (2, 1)
    assert (second["created_count"], second["deduplicated_count"]) == (0, 3)
    assert first["lead_ids"] == second["lead_ids"] and first["job_ids"][0] == first["job_ids"][2]
    assert _counts(Sessions) == [2] * 4


MATCHING = [
    dict(company_name="Acme Ltd", website="https://acme.com", country="GB"),
    dict(company_name="ACME Limited", website="https://acme.co.uk", country="gb", business_email="a@acme.co.uk"),  # same company
    dict(company_name="Acme Ltd", website="https://acme.com", country="US"),  # other country
    dict(company_name="Blank Ltd", country="GB"),
    dict(company_name="Blank Ltd", website="https://blank.example", country="GB", industry="Tech"),  # fills the gaps
    dict(company_name="Acme Ltd", website="https://acme.com", country="GB"),  # repeat
]


def test_bulk_and_single_intake_give_the_same_result(Sessions):  # noqa: F811
    def shape(outcomes):
        seen: list = []
        for o in outcomes:
            if o.company.id not in seen:
                seen.append(o.company.id)
        return [(seen.index(o.company.id), o.company.domain, o.company.industry, o.lead.idempotency_key, o.deduplicated) for o in outcomes]

    with Sessions() as db:
        one_by_one = shape([intake_lead(db, **{"website": None, **row}) for row in MATCHING])
        db.rollback()
        together = shape(intake_leads(db, [LeadCreate(**row) for row in MATCHING], source="csv"))
    assert together == one_by_one


def test_the_company_with_the_same_domain_wins(Sessions):  # noqa: F811
    with Sessions() as db:
        older = Company(name="Acme", normalized_name="acme", domain="other.com", country="GB")
        match = Company(name="Acme", normalized_name="acme", domain="acme.com", country="GB")
        db.add_all([older])
        db.flush()
        db.add(match)
        db.flush()
        rows = [LeadCreate(company_name="Acme", website=site, country="GB") for site in ("acme.com", "new.com")]
        assert [o.company.id for o in intake_leads(db, rows, source="csv")] == [match.id, older.id]


def test_a_row_the_database_refuses_is_reported_and_the_rest_are_saved(upload, Sessions):  # noqa: F811
    engine = Sessions.kw["bind"]

    def refuse(_conn, _cursor, statement, parameters, *_args):
        if statement.startswith("INSERT INTO leads") and "Firm 5 Ltd" in str(parameters):
            raise DataError("secret sql", {}, Exception("value too long"))

    event.listen(engine, "before_cursor_execute", refuse)
    try:
        data = upload(_rows(12)).json()["data"]
    finally:
        event.remove(engine, "before_cursor_execute", refuse)
    assert (data["created_count"], data["failed_count"], len(data["lead_ids"])) == (11, 1, 11)
    assert data["errors"][0]["row"] == 7 and "secret" not in data["errors"][0]["error"]
    assert _counts(Sessions) == [11] * 4


def test_invalid_rows_have_a_short_reason(upload):
    data = upload("company_name,email,country\nGood Ltd,,GB\nBad Ltd,not-an-email,GB\n,,GB\n").json()["data"]
    assert (data["total_rows"], data["created_count"], data["failed_count"]) == (3, 1, 2)
    assert data["errors"][0] == {"row": 3, "error": "business_email: Invalid business email format"}
    assert data["errors"][1]["error"].startswith("company_name: ")


def test_too_large_files_import_nothing(upload, Sessions, monkeypatch):  # noqa: F811
    monkeypatch.setattr(leads_api, "_IMPORT_MAX_ROWS", 3)
    assert upload(_rows(4)).status_code == 422
    monkeypatch.setattr(leads_api, "_IMPORT_MAX_BYTES", 20)
    assert upload(_rows(1)).status_code == 422
    assert _counts(Sessions) == [0] * 4


def test_long_files_are_saved_in_parts(upload, Sessions, monkeypatch):  # noqa: F811
    monkeypatch.setattr(leads_api, "_IMPORT_CHUNK", 3)
    data = upload(_rows(7) + "Firm 0 Ltd,https://firm0.example,GB\n").json()["data"]
    assert (data["created_count"], data["deduplicated_count"]) == (7, 1)
    assert _counts(Sessions) == [7] * 4


def test_single_lead_intake_respects_foreign_key_order(Sessions):  # noqa: F811
    with Sessions() as db:
        db.execute(text("PRAGMA foreign_keys=ON"))
        outcome = intake_lead(
            db,
            company_name="FK Order Co",
            website="https://fkorder.example",
            country="US",
        )
        db.commit()
        assert outcome.deduplicated is False
        assert outcome.outbox_event.job_id == outcome.job.id


def test_import_on_postgresql(db_session):
    """Needs TEST_DATABASE_URL: checks the locks and foreign keys that SQLite does not."""
    rows = [LeadCreate(company_name=f"Bulk {n}", website=f"https://bulk{n}.example", country="GB") for n in range(30)]
    first = intake_leads(db_session, rows, source="csv")
    again = intake_leads(db_session, rows, source="csv")
    assert not any(o.deduplicated for o in first) and all(o.deduplicated for o in again)
    db_session.rollback()


def test_single_lead_is_saved_in_one_trip_on_postgresql(db_session):
    """Needs TEST_DATABASE_URL: SQLite saves the records one by one."""
    seen: list[str] = []

    def record(_conn, _cursor, statement, *_args):
        seen.append(statement)

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", record)
    try:
        outcome = intake_lead(db_session, company_name="One Trip Ltd", website="https://onetrip.example", country="GB")
    finally:
        event.remove(engine, "before_cursor_execute", record)
    assert len(seen) == 3  # locks, lookup, save
    db_session.refresh(outcome.job)
    assert (outcome.job.lead_id, outcome.job.company_id, outcome.job.retry_count) == (outcome.lead.id, outcome.company.id, 0)
    assert outcome.outbox_event.job_id == outcome.job.id
    db_session.rollback()
