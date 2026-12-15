"""Batch 13: technologies read from page code, and skills named in open vacancies."""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.db.models import Evidence, ProviderUsageLog
from app.schemas.research import JobBoard
from app.services.pipeline.source_activity import link_sources
from app.services.providers import job_boards
from app.services.providers.crawl import CrawledPage, extract_page_signals
from app.services.providers.page_technology import group_technologies
from tests.test_improve_batch2 import Sessions  # noqa: F401
from tests.test_improve_batch7 import _details, _evidence, _report
from tests.test_improve_batch8 import _fresh_guards, api, investigate  # noqa: F401

NOW = datetime.now(timezone.utc).isoformat()


def _technologies(html: str, status: int = 200) -> list[str]:
    return extract_page_signals("https://acme.com/", "https://acme.com/", status, f"<html>{html}<body>Acme</body></html>").technologies


# --- page code --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("html, expected", [
    ('<link href="/wp-content/themes/a/style.css" rel="stylesheet">', ["WordPress"]),
    ('<script src="https://www.acme.com/wp-includes/js/jquery/jquery.min.js?ver=3.7"></script>', ["WordPress", "jQuery"]),
    ('<meta name="Generator" content="Drupal 10 (https://www.drupal.org)">', ["Drupal"]),
    ('<script src="/_next/static/chunks/main.js"></script><script id="__NEXT_DATA__" type="application/json">{}</script>', ["Next.js"]),
    ("<script>j.src='https://www.googletagmanager.com/gtm.js?id='+i;</script>", ["Google Tag Manager"]),
    ('<script async src="https://www.googletagmanager.com/gtag/js?id=G-ABC123"></script>', ["Google Analytics"]),
    ('<script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/js/bootstrap.bundle.min.js"></script>', ["Bootstrap"]),
    ('<script src="//js.hs-scripts.com/123.js"></script>', ["HubSpot"]),
])
def test_technologies_are_read_from_code(html, expected):
    assert _technologies(html) == expected


@pytest.mark.parametrize("html", [
    "<p>We build WordPress, Drupal and Shopify sites with React and Google Analytics.</p>",
    '<a href="https://client.com/wp-content/case.pdf">Case study</a><img src="https://client.com/wp-content/logo.png">',
    '<script src="https://partner.com/wp-content/widget.js"></script>',
    '<script type="application/json">{"text": "add //www.googletagmanager.com/gtm.js to your site"}</script>',
    '<script src="https://www.googletagmanager.com/gtag/js?id=AW-123"></script>',
    '<link rel="canonical" href="https://acme.com/wp-content/"><script src="/js/jquery.validate.js"></script>',
])
def test_text_links_and_other_sites_prove_nothing(html):
    assert _technologies(html) == []


def test_blocked_page_is_not_read():
    assert _technologies('<script src="/wp-content/a.js"></script>', status=403) == []


def test_pages_saved_before_this_change_still_load():
    page = CrawledPage(url="u", final_url="u", status_code=200, title="", text="")
    saved = {key: value for key, value in page.__dict__.items() if key != "technologies"}
    assert CrawledPage(**saved).technologies == []


def test_generator_only_names_are_grouped_as_platforms():
    assert group_technologies(["jQuery", "Joomla"]) == {"Website platform": ["Joomla"], "Frameworks and libraries": ["jQuery"]}


def test_run_stores_one_evidence_row_for_page_code(investigate, Sessions):  # noqa: F811
    report, _ = investigate('<script src="/wp-content/a.js"></script>')
    with Sessions() as db:
        rows = list(db.scalars(select(Evidence).where(Evidence.source_type == "website_code")))
    assert report.page_technologies == ["WordPress"]
    assert [str(row.id) for row in rows] == [report.page_technology_evidence_id]
    assert rows[0].excerpt == "Found in page code: WordPress (on /)."
    assert rows[0].source_role == "OFFICIAL_WEBSITE"


def test_run_without_technologies_stores_nothing(investigate, Sessions):  # noqa: F811
    report, _ = investigate("")
    with Sessions() as db:
        assert list(db.scalars(select(Evidence).where(Evidence.source_type == "website_code"))) == []
    assert report.page_technologies == [] and report.page_technology_evidence_id is None


# --- vacancy skills ---------------------------------------------------------------------------------------------------

def _skills(text: str, board: str = "acme") -> list[str]:
    return list(job_boards._count_skills([("Role", None, None, None, text)], board))


@pytest.mark.parametrize("text, expected", [
    ("<li>Python, SQL and C#</li>", ["Python", "C#", "SQL"]),
    ("JavaScript and Node.js", ["JavaScript", "Node.js"]),
    ("ASP.NET or C++", ["C++", ".NET"]),
    ("React, Excel and Swift.", ["Swift", "React", "Excel"]),
    ("React quickly, be swift, Excel at your job and go far", []),
    ("We react. You excel. Javanese. mysqlx", []),
])
def test_skills_are_whole_words_and_not_everyday_ones(text, expected):
    assert sorted(_skills(text)) == sorted(expected)


def test_own_product_is_not_a_skill():
    assert _skills("Figma and Python", "figma") == ["Python"]
    assert _skills("C# and Python", "cyberco") == ["Python", "C#"]


def test_each_vacancy_counts_once_per_skill(Sessions, api):  # noqa: F811
    api({"jobs": [
        {"id": 1, "title": "Python Developer", "departments": [], "content": "&lt;p&gt;Python Python AWS&lt;/p&gt;", "first_published": NOW},
        {"id": 2, "title": "Analyst", "departments": [], "content": "&lt;p&gt;Python&lt;/p&gt;", "first_published": NOW}]})
    with Sessions() as db:
        assert job_boards.fetch_job_board(db, "greenhouse:acme").skills == {"Python": 2, "AWS": 1}


def test_lever_and_ashby_descriptions_are_read(Sessions, api):  # noqa: F811
    api([{"text": "Dev", "categories": {}, "descriptionPlain": "Kafka", "lists": [{"text": "Needs", "content": "<li>Docker</li>"}]}])
    with Sessions() as db:
        assert set(job_boards.fetch_job_board(db, "lever:acme").skills) == {"Kafka", "Docker"}
    api({"jobs": [{"title": "Dev", "descriptionPlain": "Terraform"}]})
    with Sessions() as db:
        assert set(job_boards.fetch_job_board(db, "ashby:acme").skills) == {"Terraform"}


def test_very_large_board_falls_back_to_counts_only(Sessions, monkeypatch):  # noqa: F811
    def _get(url):
        if "content=true" in url:
            raise job_boards.BoardTooLarge("Job board response too large")
        return {"departments": [{"name": "Ops", "jobs": [{"id": 1, "title": "Python Lead"}]}]}

    monkeypatch.setattr(job_boards, "_get_json", _get)
    with Sessions() as db:
        board = job_boards.fetch_job_board(db, "greenhouse:acme")
        assert [row.success for row in db.scalars(select(ProviderUsageLog).order_by(ProviderUsageLog.created_at))] == [False, True]
    assert (board.provider, board.total, board.url) == ("greenhouse", 1, "https://job-boards.greenhouse.io/acme")


# --- report -----------------------------------------------------------------------------------------------------------

def _with_row(monkeypatch, row, website):
    import tests.test_improve_batch7 as helpers
    build = helpers.build_company_report
    monkeypatch.setattr(helpers, "build_company_report", lambda *, evidence_items, **kw: build(evidence_items=[*evidence_items, row], **kw))
    return _report(website=website)[0]


def test_report_shows_page_code_technologies_with_their_own_source(monkeypatch):
    row = _evidence(uuid4(), "https://acme.com/#page-code", "website_code", "Technologies in the page code of acme.com",
                    "Found in page code: WordPress (on /); Hotjar (on /).", "http_crawler", "PARTIALLY_VERIFIED")
    report = _with_row(monkeypatch, row, {"page_technologies": ["WordPress", "Hotjar"], "page_technology_evidence_id": str(row.id)})
    section = next(item for item in report.intelligence_sections if item.key == "technology")
    found = {item.label: (item.detail, item.references) for item in section.findings if "page code" in item.label}
    source = next(item for item in report.sources if item.source_type == "website_code")
    assert found == {"Website platform (from page code)": ("WordPress", [source.reference]),
                     "Analytics and marketing tools (from page code)": ("Hotjar", [source.reference])}
    assert source.collection_method == "Read from the page code"
    from app.schemas.reports import SourceActivity
    website_row = SourceActivity(source="Official website", category="Website", key="website", status="SUCCESS", attempts=1)
    assert source.reference in link_sources([website_row], report.sources)[0].references


def test_report_shows_skills(monkeypatch):
    board = JobBoard(provider="greenhouse", board="acme", url="https://job-boards.greenhouse.io/acme", total=3, skills={"Python": 2, "AWS": 1})
    row = _evidence(uuid4(), board.url, "job_board_greenhouse", "Open vacancies for acme.com on Greenhouse", "x", "greenhouse", "PARTIALLY_VERIFIED")
    board.evidence_id = str(row.id)
    report = _with_row(monkeypatch, row, {"job_board": board.model_dump()})
    assert "Python (2), AWS (1)" in _details(report, "hiring")
