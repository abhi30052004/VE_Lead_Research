"""Batch 14: what an archived copy of the homepage said about three years ago."""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select

from app.db.models import Evidence
from app.services.agents import a1_website
from app.services.pipeline.curator import collect_and_curate_job_evidence
from app.services.providers import archive, archived_homepage as old
import tests.test_improve_batch7 as b7
from tests.test_improve_batch2 import Sessions  # noqa: F401
from tests.test_improve_batch7 import _details, _evidence, _report
from tests.test_improve_batch8 import _fresh_guards, investigate  # noqa: F401

NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)
PAGE = "<html><head><title>{title}</title><meta name='description' content='{about}'></head><body><p>{body}</p></body></html>"


@pytest.fixture(autouse=True)
def _fresh_pacing(monkeypatch):
    old._recent_reads.clear()
    monkeypatch.setattr(old, "_paused_until", 0.0)


@pytest.fixture()
def web(monkeypatch):
    """Answer archive requests from a table of address -> response. Returns the addresses requested."""
    calls: list[str] = []
    real = httpx.Client

    def use(answers):
        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(str(request.url))
            answer = answers[str(request.url)] if str(request.url) in answers else answers["*"]
            if isinstance(answer, Exception):
                raise answer
            return answer
        monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
        return calls
    return use


def _redirect(to):
    return httpx.Response(302, headers={"location": to})


FIRST = "https://web.archive.org/web/20231216id_/https://acme.com/"
COPY = "https://web.archive.org/web/20231214204039id_/https://www.acme.com/"


def test_nearest_copy_is_followed_and_read(web):
    calls = web({FIRST: _redirect(COPY), COPY: httpx.Response(200, html=PAGE.format(title="Old Acme", about="We print maps.", body="Maps " * 50))})
    found = old._fetch("acme.com", NOW)
    assert calls == [FIRST, COPY]
    assert (found["stamp"], found["title"], found["description"]) == ("20231214204039", "Old Acme", "We print maps.")
    assert found["url"] == "https://web.archive.org/web/20231214204039/https://www.acme.com/"  # the readable copy, for people


def test_another_domain_is_recorded_and_not_opened(web):
    calls = web({FIRST: _redirect("https://web.archive.org/web/20231217014314id_/https://twitter.com/")})
    assert old._fetch("acme.com", NOW)["forwarded_to"] == "twitter.com"
    assert calls == [FIRST]


@pytest.mark.parametrize("answer", [
    httpx.Response(404),
    httpx.Response(403),  # the saved copy is itself a refusal page
    _redirect("https://evil.example/"),
    _redirect("https://web.archive.org/web/20260901000000id_/https://acme.com/"),  # too recent to be history
])
def test_unusable_copies_give_nothing(web, answer):
    calls = web({"*": answer})
    assert old._fetch("acme.com", NOW) is None
    assert len(calls) == 1


def test_redirect_loop_stops(web):
    calls = web({"*": _redirect(COPY)})
    with pytest.raises(TimeoutError):
        old._fetch("acme.com", NOW)
    assert len(calls) == old._MAX_REQUESTS


@pytest.fixture()
def ledger(monkeypatch):
    saved: dict[str, dict] = {}
    outcomes: list[bool] = []
    manager = old.provider_manager
    monkeypatch.setattr(manager, "get_cached", lambda _db, _prov, key: saved.get(key))
    monkeypatch.setattr(manager, "put_cached", lambda _db, _prov, key, _url, content, *_a: saved.update({key: content}))
    monkeypatch.setattr(manager, "reserve_quota", lambda *_a, **_k: object())
    monkeypatch.setattr(manager, "finalize_reservation", lambda *_a, **k: outcomes.append(k["success"]))
    return SimpleNamespace(saved=saved, outcomes=outcomes)


def test_failure_is_not_saved_and_pauses_only_page_reads(web, ledger):
    calls = web({"*": httpx.ConnectError("refused")})
    assert old.read_archived_homepage(None, "acme.com", "Acme") is None
    assert old.read_archived_homepage(None, "other.com", "Other") is None
    assert len(calls) == 1 and ledger.saved == {} and ledger.outcomes == [False]
    assert not old.provider_manager.is_circuit_open("wayback")[0]


def test_no_more_than_three_pages_a_minute_and_saved_answers_are_reused(web, ledger):
    calls = web({"*": httpx.Response(404)})
    for name in ("a.com", "b.com", "c.com", "d.com", "a.com"):
        assert old.read_archived_homepage(None, name, "Acme") is None
    assert len(calls) == old._READS_PER_MINUTE
    assert set(ledger.saved) == {"homepage:a.com", "homepage:b.com", "homepage:c.com"}


@pytest.mark.parametrize("title, named", [("ACME - home", True), ("Blue Maps", False)])
def test_the_text_says_when_the_old_copy_does_not_name_the_company(ledger, title, named):
    ledger.saved["homepage:acme.com"] = {"stamp": "20231214204039", "url": COPY, "title": title, "description": "", "text": "Maps"}
    text = old.describe_archived_homepage(old.read_archived_homepage(None, "acme.com", "Acme Ltd"), "Acme")
    assert ("does not name the company" in text) is not named
    assert text.startswith(f'The homepage saved on 2023-12-14 had the title "{title}".') and text.endswith('Today the title is "Acme".')
    assert "rebrand" not in text.lower() and "renamed" not in text.lower()


def test_basic_check_keeps_its_answer_when_the_second_lookup_is_refused(web):
    available = {"archived_snapshots": {"closest": {"available": True, "url": "https://web.archive.org/web/2024/x", "timestamp": "20240101000000"}}}
    lookup = "https://archive.org/wayback/available?url=acme.com"
    web({lookup: httpx.Response(200, json=available), "*": httpx.ConnectError("refused")})
    assert archive._fetch_wayback_status("acme.com", 5)["available"] is True
    web({lookup: httpx.Response(200, json={"archived_snapshots": {}}), "*": httpx.ConnectError("refused")})
    with pytest.raises(httpx.ConnectError):  # "no copies" would be a guess
        archive._fetch_wayback_status("acme.com", 5)


def test_run_stores_the_old_homepage_as_its_own_evidence(investigate, Sessions, monkeypatch):  # noqa: F811
    real = a1_website.run_a1_website_investigator

    def run(*args, **kwargs):  # the shared fixture switches the archive off just before the run
        monkeypatch.setattr(a1_website, "check_historical_website", lambda *_a, **_k: SimpleNamespace(
            wayback_available=True, commoncrawl_available=False, wayback_earliest_timestamp="2010", wayback_latest_timestamp="2026",
            wayback_snapshot_url=None))
        return real(*args, **kwargs)

    monkeypatch.setenv("ENABLE_HISTORICAL_CHECKS", "true")
    old.get_settings.cache_clear()
    monkeypatch.setattr(a1_website, "run_a1_website_investigator", run)
    monkeypatch.setattr(old, "read_archived_homepage", lambda *_a, **_k: old.ArchivedHomepage(
        copied_at="2023-12-14", url=COPY, title="Acme Maps", names_company=True))
    report, _ = investigate("")
    with Sessions() as db:
        rows = list(db.scalars(select(Evidence).where(Evidence.source_type == old.SOURCE_TYPE)))
    assert len(rows) == 1 and rows[0].excerpt == report.earlier_homepage
    assert report.earlier_homepage == 'The homepage saved on 2023-12-14 had the title "Acme Maps". Today the title is "Acme Ltd".'


def test_old_homepage_is_in_the_report_but_supports_no_claim():
    sentence = 'The homepage saved on 2023-12-14 had the title "Acme Maps".'
    report, items, company = _report()
    row = _evidence(company.id, COPY, old.SOURCE_TYPE, "Homepage of acme.com saved on 2023-12-14", sentence, "wayback", "PARTIALLY_VERIFIED")
    bundle = collect_and_curate_job_evidence(company_name="Acme Ltd", official_domain="acme.com", evidence_rows=[*items, row])
    assert row not in bundle.evidence_rows and len(bundle.evidence_rows) == len(items)
    assert sentence not in _details(report, "history")


def test_report_shows_the_old_homepage_with_its_source(monkeypatch):
    sentence = 'The homepage saved on 2023-12-14 had the title "Acme Maps".'
    real = b7._evidence

    def evidence(company_id, url, kind, *args, **kwargs):
        if kind == "archive_wayback_commoncrawl":
            return real(company_id, COPY, old.SOURCE_TYPE, "Homepage of acme.com saved on 2023-12-14", sentence, "wayback", "PARTIALLY_VERIFIED")
        return real(company_id, url, kind, *args, **kwargs)

    monkeypatch.setattr(b7, "_evidence", evidence)
    report, _, _ = b7._report(website={"earlier_homepage": sentence, "historical_summary": None})
    assert _details(report, "history") == [sentence]
    source = next(s for s in report.sources if s.source_type == old.SOURCE_TYPE)
    assert source.category == "Website history" and source.url == COPY
