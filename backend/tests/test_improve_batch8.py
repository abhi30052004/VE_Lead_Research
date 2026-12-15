"""Batch 8: open vacancies from public job boards that the company's own website links to."""
from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.db.models import Evidence, ProviderUsageLog, ResearchJob
from app.schemas.research import JobBoard, WebsiteReport
from app.services.agents import a1_website
from app.services.agents.a4_business import _extract_deterministic_business_intel
from app.services.pipeline.source_activity import collect_source_activity
from app.services.providers import job_boards
from app.services.providers.crawl import extract_page_signals
from app.services.providers.domain import DomainIntel
from app.services.providers.manager import provider_manager
from tests.test_improve_batch2 import Sessions, _job  # noqa: F401
from tests.test_improve_batch7 import _details, _evidence, _report

NOW = datetime.now(timezone.utc)
RECENT, OLD = NOW - timedelta(days=3), NOW - timedelta(days=90)
GREENHOUSE = {"departments": [
    {"name": "Engineering", "jobs": [
        {"id": 1, "title": "Python Developer", "location": {"name": "London"}, "first_published": RECENT.isoformat()},
        {"id": 2, "title": "QA Engineer", "location": {"name": "Remote"}, "first_published": OLD.isoformat()}]},
    {"name": "Platform", "jobs": [
        {"id": 1, "title": "Python Developer", "location": {"name": "London"}, "first_published": RECENT.isoformat()}]},
    {"name": "Legal", "jobs": []}]}
LEVER = [{"text": "Account Manager", "categories": {"team": "Sales", "location": "Leeds"}, "createdAt": int(RECENT.timestamp() * 1000)}]
ASHBY = {"jobs": [
    {"title": "Designer", "department": "Design", "location": "Paris", "publishedAt": OLD.isoformat(), "isListed": True},
    {"title": "Hidden role", "department": "Design", "location": "Paris", "publishedAt": OLD.isoformat(), "isListed": False}]}


@pytest.fixture(autouse=True)
def _fresh_guards():
    provider_manager.reset_runtime_guards()
    get_settings.cache_clear()
    yield
    provider_manager.reset_runtime_guards()
    get_settings.cache_clear()


@pytest.fixture()
def api(monkeypatch):
    """Replace the network call; returns the list of URLs requested."""
    calls: list[str] = []

    def use(answer):
        def _get(url):
            calls.append(url)
            if isinstance(answer, int):
                request = httpx.Request("GET", url)
                raise httpx.HTTPStatusError(f"HTTP {answer}", request=request, response=httpx.Response(answer, request=request))
            if isinstance(answer, Exception):
                raise answer
            return answer
        monkeypatch.setattr(job_boards, "_get_json", _get)
        return calls

    return use


# --- finding the board ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("html, expected", [
    ('<a href="https://boards.greenhouse.io/acme">Jobs</a>', ["greenhouse:acme"]),
    ('<a href="https://job-boards.greenhouse.io/acme/jobs/123">Job</a>', ["greenhouse:acme"]),
    ('<script src="https://boards.greenhouse.io/embed/job_board/js?for=acme"></script>', ["greenhouse:acme"]),
    ('<iframe src="https://boards.greenhouse.io/embed/job_app?token=9&amp;for=acme"></iframe>', ["greenhouse:acme"]),
    ('<script>{"url":"https:\\/\\/jobs.lever.co\\/acme\\/1"}</script>', ["lever:acme"]),
    ('<a href="https://jobs.eu.lever.co/acme">Jobs</a>', ["lever_eu:acme"]),
    ('<a href="https://jobs.ashbyhq.com/Acme%20Labs?x=1">Jobs</a>', ["ashby:Acme Labs"]),
    ('<a href="https://jobs.lever.co/acme">1</a><a href="https://jobs.lever.co/ACME/2">2</a>', ["lever:acme"]),
    ('<a href="https://greenhouse.io/blog">Blog</a><a href="https://notgreenhouse.io/acme">x</a>', []),
    ('<a href="https://boards.greenhouse.io/embed">x</a>', []),
])
def test_board_links_are_found_in_pages(html, expected):
    page = extract_page_signals("https://acme.com", "https://acme.com", 200, f"<html><body>{html}</body></html>")
    assert page.job_boards == expected


def test_careers_page_that_redirects_to_a_board_is_recognised():
    page = extract_page_signals("https://acme.com/careers", "https://jobs.lever.co/acme", 200, "<html><body>Jobs</body></html>")
    assert page.job_boards == ["lever:acme"]


def test_main_careers_page_is_visited_before_other_pages():
    links = "".join(f'<a href="/product-{n}">p</a>' for n in range(30)) + '<a href="/jobs/123">Job</a><a href="/jobs">Jobs</a><a href="/jobs/456">Job</a>'
    page = extract_page_signals("https://acme.com", "https://acme.com", 200, f"<html><body>{links}</body></html>")
    assert page.relevant_links[0] == "https://acme.com/jobs"
    assert len(page.relevant_links) == 20 and "https://acme.com/jobs/123" not in page.relevant_links


@pytest.mark.parametrize("board, name, domain, expected", [
    ("acme", "Acme Ltd", None, True),
    ("acmelabs", "Acme Ltd", "acme.com", True),
    ("widgetco", "Holding Name PLC", "widgetco.io", True),
    ("bigclient", "Acme Ltd", "acme.com", False),
    ("abc", "AB Ltd", "ab.com", False),
])
def test_only_a_board_named_after_the_company_is_accepted(board, name, domain, expected):
    assert job_boards.belongs_to_company(board, name, domain) is expected


# --- reading the board ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("link, answer, total, recent, departments, newest", [
    ("greenhouse:acme", GREENHOUSE, 2, 1, {"Platform": 1, "Engineering": 1}, "Python Developer"),
    ("lever:acme", LEVER, 1, 1, {"Sales": 1}, "Account Manager"),
    ("ashby:acme", ASHBY, 1, 0, {"Design": 1}, "Designer"),
])
def test_each_format_is_read(Sessions, api, link, answer, total, recent, departments, newest):  # noqa: F811
    api(answer)
    with Sessions() as db:
        board = job_boards.fetch_job_board(db, link)
    assert (board.total, board.recent, board.departments, board.newest_titles[0]) == (total, recent, departments, newest)


def test_second_read_uses_the_cache(Sessions, api):  # noqa: F811
    calls = api(LEVER)
    with Sessions() as db:
        first, second = (job_boards.fetch_job_board(db, "lever:acme") for _ in range(2))
        assert [row.cached for row in db.scalars(select(ProviderUsageLog))].count(True) == 1
    assert len(calls) == 1 and first == second


def test_cut_off_list_says_at_least(Sessions, api):  # noqa: F811
    api(LEVER * job_boards._LEVER_LIMIT)
    with Sessions() as db:
        board = job_boards.fetch_job_board(db, "lever:acme")
    assert job_boards.describe_job_board(board).startswith("At least 200 open vacancies")


@pytest.mark.parametrize("answer", [404, 403, ValueError("bad"), {"unexpected": True}])
def test_failed_lookup_returns_nothing_and_is_logged(Sessions, api, answer):  # noqa: F811
    api(answer)
    with Sessions() as db:
        assert job_boards.fetch_job_board(db, "greenhouse:acme") is None
        assert [row.success for row in db.scalars(select(ProviderUsageLog))] == [False]


def test_missing_boards_do_not_block_the_provider(Sessions, api):  # noqa: F811
    api(404)
    with Sessions() as db:
        for number in range(5):
            job_boards.fetch_job_board(db, f"greenhouse:gone{number}")
    assert provider_manager.is_circuit_open("greenhouse")[0] is False


def test_switch_turns_all_three_off_and_the_report_says_so(Sessions, api, monkeypatch):  # noqa: F811
    monkeypatch.setenv("ENABLE_PUBLIC_JOB_BOARDS", "false")
    get_settings.cache_clear()
    calls = api(LEVER)
    with Sessions() as db:
        assert job_boards.fetch_job_board(db, "lever:acme") is None
        rows = collect_source_activity(db, job_id=uuid4(), since=NOW, evidence=[], country="GB", include_inactive=True)
    assert calls == []
    assert {row.source for row in rows if row.category == "Job board" and row.status == "DISABLED"} == {
        "Greenhouse", "Lever", "Ashby"}


# --- research run -----------------------------------------------------------------------------------------------------

@pytest.fixture()
def investigate(Sessions, monkeypatch):  # noqa: F811
    # SQLite allows one writer, so the usage ledger shares the agent's session here. PostgreSQL uses its own.
    monkeypatch.setattr(provider_manager, "_ledger_session", lambda db: nullcontext(db))

    def _run(html):
        page = extract_page_signals("https://acme.com/", "https://acme.com/", 200,
                                    f"<html><title>Acme Ltd</title><body>{'Acme Ltd builds software. ' * 10}{html}</body></html>")
        monkeypatch.setattr(a1_website, "crawl_company_site", lambda *_a, **_k: [page])
        monkeypatch.setattr(a1_website, "inspect_domain", lambda *_a, **_k: DomainIntel(domain="acme.com", dns_resolved=True))
        monkeypatch.setattr(a1_website, "check_historical_website", lambda *_a, **_k: SimpleNamespace(
            wayback_available=False, commoncrawl_available=False))
        job_id = _job(Sessions, started_at=NOW)
        with Sessions() as db:
            job = db.get(ResearchJob, job_id)
            report, _ = a1_website.run_a1_website_investigator(
                db, company_id=job.company_id, job_id=job_id, company_name="Acme Ltd", country="GB", supplied_website="https://acme.com")
            db.commit()
            rows = list(db.scalars(select(Evidence).where(Evidence.job_id == job_id, Evidence.source_type.startswith("job_board_"))))
            return report, rows
    return _run


def test_linked_board_becomes_cited_evidence(investigate, api):
    calls = api(GREENHOUSE)
    report, rows = investigate('<a href="https://boards.greenhouse.io/acme">Jobs</a>')
    assert calls == ["https://boards-api.greenhouse.io/v1/boards/acme/departments"]
    assert report.job_board.total == 2
    assert [str(row.id) for row in rows] == [report.job_board.evidence_id]
    assert (rows[0].provider, rows[0].source_role) == ("greenhouse", "CAREERS_PAGE")


def test_client_board_is_not_read_or_counted(investigate, api):
    calls = api(GREENHOUSE)
    report, rows = investigate('<a href="https://boards.greenhouse.io/bigclient">Our client is hiring</a>')
    assert calls == [] and rows == [] and report.job_board is None
    assert any("does not match this company" in note for note in report.limitations)


def test_site_without_a_board_makes_no_request(investigate, api):
    calls = api(GREENHOUSE)
    report, _ = investigate("")
    assert calls == [] and report.job_board is None
    assert not any("job board" in note for note in report.limitations)


def test_failed_board_never_stops_the_website_check(investigate, api):
    api(503)
    report, rows = investigate('<a href="https://jobs.lever.co/acme">Jobs</a>')
    assert report.reachable and rows == []
    assert any("could not be read" in note for note in report.limitations)


# --- report -----------------------------------------------------------------------------------------------------------

def _with_board(monkeypatch, total, **extra):
    board = JobBoard(provider="greenhouse", board="acme", url="https://job-boards.greenhouse.io/acme", total=total, **extra)
    row = _evidence(uuid4(), board.url, "job_board_greenhouse", "Open vacancies for acme.com on Greenhouse",
                    job_boards.describe_job_board(board), "greenhouse", "PARTIALLY_VERIFIED")
    board.evidence_id = str(row.id)
    import tests.test_improve_batch7 as helpers
    build = helpers.build_company_report
    monkeypatch.setattr(helpers, "build_company_report", lambda *, evidence_items, **kw: build(evidence_items=[*evidence_items, row], **kw))
    return _report(website={"job_board": board.model_dump()})[0]


def test_report_shows_vacancies_with_a_source(monkeypatch):
    report = _with_board(monkeypatch, 12, recent=3, departments={"Engineering": 9, "Sales": 3}, locations={"London": 12},
                         newest_titles=["Python Developer"], newest_date="2026-11-30")
    assert _details(report, "hiring") == [
        "12 open vacancies listed on the company's Greenhouse job board, 3 posted in the last 30 days.",
        "Engineering (9), Sales (3)", "London (12)", "Python Developer (newest posted 2026-11-30)"]
    source = next(item for item in report.sources if item.source_type == "job_board_greenhouse")
    assert (source.category, source.collection_method) == ("Job board", "Public job-board API")


def test_empty_board_is_reported_as_no_vacancies(monkeypatch):
    assert _details(_with_board(monkeypatch, 0), "hiring") == ["The company's Greenhouse job board lists no open vacancies."]


@pytest.mark.parametrize("total, expected", [(12, True), (0, False)])
def test_only_real_vacancies_count_as_a_hiring_signal(total, expected):
    board = JobBoard(provider="lever", board="acme", url="https://jobs.lever.co/acme", total=total)
    result = _extract_deterministic_business_intel(
        company_name="Acme Ltd", country="GB", stated_industry=None, website_report=WebsiteReport(job_board=board),
        legal_report=None, reputation_report=None, pages=[], primary_sources=[], independent_sources=[])
    assert any("12 open vacancies" in signal for signal in result.hiring_and_expansion_signals) is expected
