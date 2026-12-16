from __future__ import annotations

import sys
import types
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.core.config import get_settings
from app.db.models import Evidence, ProviderUsageLog
from app.schemas.reports import CompanyReport
from app.services.agents.a1_website import run_a1_website_investigator
from app.services.agents.a3_reputation import run_a3_reputation_investigator
from app.services.pipeline.report_content import build_company_report
from app.services.pipeline.source_activity import summarise_attempts
from app.services.providers.crawl import CrawledPage, _crawl_with_playwright, extract_page_signals, fetch_page
from app.services.providers.domain import DomainIntel
from app.services.providers.github import collect_github_company_signals
from app.services.providers.manager import provider_manager

_JS_SHELL_HTML = """<!doctype html>
<html>
<head><title>Pilot Corp</title></head>
<body>
  <div id="root"></div>
  <noscript>You need to enable JavaScript to run this app.</noscript>
  <script src="/app.js"></script>
</body>
</html>"""

_HYDRATED_HTML = """<!doctype html>
<html>
<head>
  <title>Pilot Corp | Enterprise Automation</title>
  <meta name="description" content="Pilot Corp delivers enterprise cloud automation." />
</head>
<body>
  <div id="root" data-reactroot="true">
    <h1>Pilot Corp</h1>
    <p>Pilot Corp provides enterprise cloud automation, managed data engineering, and API integration services for mid-market teams worldwide.</p>
    <a href="https://www.linkedin.com/company/pilot-corp">LinkedIn</a>
    <a href="https://github.com/pilot-corp">GitHub</a>
  </div>
  <script src="https://www.googletagmanager.com/gtag/js?id=G-TEST1234"></script>
</body>
</html>"""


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


def _install_fake_playwright(
    monkeypatch: pytest.MonkeyPatch,
    *,
    rendered_html: str,
    status: int = 200,
    raise_on_wait: bool = False,
    raise_on_goto: Exception | None = None,
    subresource_urls: list[str] | None = None,
) -> dict[str, object]:
    """Install a controlled playwright.sync_api stub in sys.modules to test _crawl_with_playwright directly."""
    calls: dict[str, object] = {"closed": False, "aborted_urls": [], "continued_urls": [], "waited": False}

    class _FakeRoute:
        def __init__(self, url: str) -> None:
            self.request = SimpleNamespace(url=url)

        def abort(self, _code: str) -> None:
            calls["aborted_urls"].append(self.request.url)

        def continue_(self) -> None:
            calls["continued_urls"].append(self.request.url)

    class _FakePage:
        url = "https://pilot-corp.example/"

        def route(self, _pattern: str, handler) -> None:
            for u in subresource_urls or []:
                handler(_FakeRoute(u))

        def goto(self, _url: str, *, wait_until: str, timeout: int):
            calls["wait_until"] = wait_until
            calls["goto_timeout"] = timeout
            if raise_on_goto is not None:
                raise raise_on_goto
            return SimpleNamespace(status=status)

        def wait_for_function(self, _expr: str, *, timeout: int) -> None:
            calls["waited"] = True
            calls["wait_timeout"] = timeout
            if raise_on_wait:
                raise TimeoutError("Timed out waiting for hydration")

        def content(self) -> str:
            return rendered_html

    class _FakeContext:
        def new_page(self) -> _FakePage:
            return _FakePage()

        def close(self) -> None:
            calls["context_closed"] = True

    class _FakeBrowser:
        def new_context(self, **_kw) -> _FakeContext:
            return _FakeContext()

        def close(self) -> None:
            calls["closed"] = True

    class _FakeCM:
        def __enter__(self):
            return SimpleNamespace(chromium=SimpleNamespace(launch=lambda **_kw: _FakeBrowser()))

        def __exit__(self, *_a):
            return False

    fake_sync_api = types.ModuleType("playwright.sync_api")
    fake_sync_api.sync_playwright = lambda: _FakeCM()  # type: ignore[attr-defined]
    fake_pw_pkg = types.ModuleType("playwright")
    fake_pw_pkg.sync_api = fake_sync_api  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "playwright", fake_pw_pkg)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", fake_sync_api)
    return calls


def test_crawl_with_playwright_waits_for_hydration_and_blocks_private_subresources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.services.providers.crawl.validate_browser_request_url", lambda url, **_kw: url)
    monkeypatch.setattr(
        "app.services.providers.crawl._validate_browser_subresource_decision",
        lambda url: (False, "private IP") if "169.254.169.254" in url else (True, None),
    )
    calls = _install_fake_playwright(
        monkeypatch,
        rendered_html=_HYDRATED_HTML,
        subresource_urls=["http://169.254.169.254/latest/meta-data", "https://www.googletagmanager.com/gtag/js?id=G-TEST1234"],
    )

    page = _crawl_with_playwright("https://pilot-corp.example", timeout=10)
    assert calls["wait_until"] == "domcontentloaded"
    assert calls["waited"] is True
    assert calls["closed"] is True
    assert calls["context_closed"] is True
    assert calls["aborted_urls"] == ["http://169.254.169.254/latest/meta-data"]
    assert page.provider == "playwright"
    assert page.page_status == "ACCESSIBLE"
    assert page.social_links["linkedin"] == "https://www.linkedin.com/company/pilot-corp"
    assert page.social_links["github"] == "https://github.com/pilot-corp"
    assert "Google Analytics" in page.technologies
    assert "React" in page.technologies


def test_pilot_case1_http_only_js_shell_vs_case2_playwright_full_pipeline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(timezone.utc)
    monkeypatch.setattr("app.services.providers.crawl._is_allowed_by_robots", lambda *_a, **_kw: True)
    monkeypatch.setattr("app.services.providers.crawl.validate_url_ssrf", lambda url, **_kw: url)
    monkeypatch.setattr("app.services.providers.crawl.validate_browser_request_url", lambda url, **_kw: url)
    monkeypatch.setattr(provider_manager, "get_cached", lambda *_a, **_kw: None)
    monkeypatch.setattr(provider_manager, "reserve_quota", lambda *_a, **_kw: object())
    monkeypatch.setattr(provider_manager, "put_cached", lambda *_a, **_kw: None)

    js_shell = extract_page_signals("https://pilot-corp.example", "https://pilot-corp.example/", 200, _JS_SHELL_HTML, provider="http_crawler")
    assert js_shell.is_js_only is True
    assert js_shell.page_status == "JS_REQUIRED"
    assert js_shell.social_links == {}
    assert js_shell.technologies == []

    # Case 1: HTTP-only (ENABLE_PLAYWRIGHT=false) -> no usable findings
    monkeypatch.setenv("ENABLE_PLAYWRIGHT", "false")
    monkeypatch.setenv("ENABLE_CRAWL4AI", "false")
    get_settings.cache_clear()
    monkeypatch.setattr("app.services.providers.crawl._fetch_http_network", lambda *_a, **_kw: (js_shell, 18, None))
    monkeypatch.setattr(
        "app.services.agents.a1_website.inspect_domain",
        lambda *_a, **_kw: DomainIntel(domain="pilot-corp.example", dns_resolved=True, tls_valid=True, domain_age_days=900),
    )

    logs_before: list[ProviderUsageLog] = []
    monkeypatch.setattr(
        provider_manager,
        "finalize_reservation",
        lambda _db, _res, *, provider, operation, job_id, success, latency_ms=None, error=None, **_kw: logs_before.append(
            ProviderUsageLog(provider=provider, operation=operation, job_id=job_id, month_key="2026-12", success=success, latency_ms=latency_ms, cached=False, error=error)
        ),
    )
    stub_before = _StubSession()
    w_before, _ = run_a1_website_investigator(
        stub_before,
        company_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        company_name="Pilot Corp",
        country="US",
        supplied_website="https://pilot-corp.example",
        max_pages=1,
    )
    assert w_before.reachable is False
    assert w_before.access_status == "JS_REQUIRED"
    assert w_before.social_links == {}
    assert w_before.page_technologies == []

    # Case 2: Playwright enabled -> renders fixture and feeds A1 -> A3 -> GitHub -> Report
    monkeypatch.setenv("ENABLE_PLAYWRIGHT", "true")
    get_settings.cache_clear()
    _install_fake_playwright(monkeypatch, rendered_html=_HYDRATED_HTML)

    logs_after: list[ProviderUsageLog] = []
    monkeypatch.setattr(
        provider_manager,
        "finalize_reservation",
        lambda _db, _res, *, provider, operation, job_id, success, latency_ms=None, error=None, **_kw: logs_after.append(
            ProviderUsageLog(provider=provider, operation=operation, job_id=job_id, month_key="2026-12", success=success, latency_ms=latency_ms, cached=False, error=error)
        ),
    )
    # In Case 2 (Playwright enabled), fetch_page tries Playwright FIRST; mock search_web_public and GitHub
    monkeypatch.setattr("app.services.agents.a3_reputation.search_web_public", lambda *_a, **_kw: [])
    # Profile inspection in A3 also calls fetch_page; return blocked for social URLs so A3 stays on outbound links
    orig_fetch = fetch_page
    monkeypatch.setattr(
        "app.services.agents.a3_reputation.fetch_page",
        lambda *_a, **_kw: CrawledPage(url="https://social.example", final_url="https://social.example", status_code=403, title="", text="", page_status="BLOCKED"),
    )
    monkeypatch.setattr(
        "app.services.providers.github._fetch_org_and_repos",
        lambda org, _timeout: {
            "found": True,
            "is_org": True,
            "org": {"login": org, "blog": "https://pilot-corp.example", "html_url": f"https://github.com/{org}"},
            "repos": [
                {
                    "name": "pilot-sdk",
                    "full_name": f"{org}/pilot-sdk",
                    "url": f"https://github.com/{org}/pilot-sdk",
                    "description": "Automation SDK",
                    "last_pushed_at": "2026-12-01T00:00:00Z",
                }
            ],
        },
    )

    stub_after = _StubSession()
    comp_id = uuid.uuid4()
    job_id = uuid.uuid4()
    w_after, _ = run_a1_website_investigator(
        stub_after,
        company_id=comp_id,
        job_id=job_id,
        company_name="Pilot Corp",
        country="US",
        supplied_website="https://pilot-corp.example",
        max_pages=1,
    )
    assert w_after.reachable is True
    assert w_after.access_status == "ACCESSIBLE"
    assert w_after.social_links["linkedin"] == "https://www.linkedin.com/company/pilot-corp"
    assert w_after.social_links["github"] == "https://github.com/pilot-corp"
    assert "Google Analytics" in w_after.page_technologies

    r_after, _ = run_a3_reputation_investigator(
        stub_after,
        company_id=comp_id,
        job_id=job_id,
        company_name="Pilot Corp",
        country="US",
        website_report=w_after,
    )
    gh_after = collect_github_company_signals(
        stub_after,
        company_id=comp_id,
        job_id=job_id,
        company_name="Pilot Corp",
        website_report=w_after,
        reputation_report=r_after,
    )
    assert gh_after.status == "COLLECTED"
    assert gh_after.items[0].repository == "pilot-sdk"

    company = SimpleNamespace(id=comp_id, name="Pilot Corp", domain="pilot-corp.example", country="US", industry="Software")
    job = SimpleNamespace(
        id=job_id,
        status="COMPLETED",
        completed_at=now,
        started_at=now,
        created_at=now,
        partial_results={
            "a1_website": w_after.model_dump(),
            "a2_legal": {"country": "US", "coverage_status": "NOT_COVERED"},
            "a3_reputation": r_after.model_dump(),
            "a4_business": {"industry": "Software"},
            "github_signals": {
                "status": gh_after.status,
                "organization": gh_after.organization,
                "organization_url": gh_after.organization_url,
                "reason": gh_after.reason,
                "evidence_ids": gh_after.evidence_ids,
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
                    for item in gh_after.items
                ],
            },
        },
    )
    ev_items = [e for e in stub_after.added if isinstance(e, Evidence)]
    activity = summarise_attempts(logs_after, ev_items)
    report = build_company_report(
        company=company,
        job=job,
        scorecard=None,
        triage=None,
        evidence_items=ev_items,
        conflicts=[],
        risk_flags=[],
        source_activity=activity,
    )
    validated = CompanyReport.model_validate_json(report.model_dump_json())
    # Case 2: Playwright enabled -> renders fixture and feeds A1 -> A3 -> GitHub -> Report
    website_row = next(r for r in validated.source_activity if r.key == "website")
    assert website_row.status == "SUCCESS"
    assert "Playwright" in website_row.method
    assert validated.public_company_signals is not None and len(validated.public_company_signals.items) == 1
    get_settings.cache_clear()


def test_pilot_case3_http_when_disabled_and_case4_playwright_first_stops_on_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stub = _StubSession()
    monkeypatch.setattr("app.services.providers.crawl._is_allowed_by_robots", lambda *_a, **_kw: True)
    monkeypatch.setattr("app.services.providers.crawl.validate_url_ssrf", lambda url, **_kw: url)
    monkeypatch.setattr(provider_manager, "get_cached", lambda *_a, **_kw: None)
    monkeypatch.setattr(provider_manager, "reserve_quota", lambda *_a, **_kw: object())
    monkeypatch.setattr(provider_manager, "finalize_reservation", lambda *_a, **_kw: None)
    monkeypatch.setattr(provider_manager, "put_cached", lambda *_a, **_kw: None)

    pw_called = {"count": 0}
    http_called = {"count": 0}
    monkeypatch.setattr(
        "app.services.providers.crawl._crawl_with_playwright",
        lambda *_a, **_kw: (
            pw_called.__setitem__("count", pw_called["count"] + 1),
            CrawledPage(url="https://blocked.example", final_url="https://blocked.example", status_code=403, title="", text="", provider="playwright", page_status="BLOCKED"),
        )[1],
    )

    # Case 3: When ENABLE_PLAYWRIGHT=false, normal HTML stays on HTTP path
    monkeypatch.setenv("ENABLE_PLAYWRIGHT", "false")
    monkeypatch.setenv("ENABLE_CRAWL4AI", "false")
    get_settings.cache_clear()
    normal_page = extract_page_signals("https://normal.example", "https://normal.example/", 200, _HYDRATED_HTML, provider="http_crawler")
    monkeypatch.setattr(
        "app.services.providers.crawl._fetch_http_network",
        lambda *_a, **_kw: (http_called.__setitem__("count", http_called["count"] + 1), (normal_page, 10, None))[1],
    )
    res_normal = fetch_page(stub, "https://normal.example")
    assert res_normal is not None and res_normal.provider == "http_crawler"
    assert pw_called["count"] == 0

    # Case 4: When ENABLE_PLAYWRIGHT=true, Playwright runs first and stops immediately on 403/BLOCKED without calling HTTP fallback
    monkeypatch.setenv("ENABLE_PLAYWRIGHT", "true")
    get_settings.cache_clear()
    http_called["count"] = 0
    res_blocked = fetch_page(stub, "https://blocked.example")
    assert res_blocked is not None and res_blocked.status_code == 403 and res_blocked.page_status == "BLOCKED"
    assert pw_called["count"] == 1
    assert http_called["count"] == 0

    get_settings.cache_clear()


def test_pilot_case5_empty_render_and_timeout_stay_unsuccessful_and_uncached(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stub = _StubSession()
    logged: list[tuple[str, bool, str | None]] = []
    cached: list[str] = []

    monkeypatch.setenv("ENABLE_PLAYWRIGHT", "true")
    monkeypatch.setenv("ENABLE_CRAWL4AI", "false")
    get_settings.cache_clear()

    monkeypatch.setattr("app.services.providers.crawl._is_allowed_by_robots", lambda *_a, **_kw: True)
    monkeypatch.setattr("app.services.providers.crawl.validate_url_ssrf", lambda url, **_kw: url)
    monkeypatch.setattr("app.services.providers.crawl.validate_browser_request_url", lambda url, **_kw: url)
    monkeypatch.setattr(provider_manager, "get_cached", lambda *_a, **_kw: None)
    monkeypatch.setattr(provider_manager, "reserve_quota", lambda *_a, **_kw: object())
    monkeypatch.setattr(
        provider_manager,
        "finalize_reservation",
        lambda _db, _res, *, provider, success, error=None, **_kw: logged.append((provider, success, error)),
    )
    monkeypatch.setattr("app.services.providers.crawl.provider_manager.put_cached", lambda _db, _ns, key, *_a, **_kw: cached.append(key))

    js_shell = extract_page_signals("https://empty-spa.example", "https://empty-spa.example/", 200, _JS_SHELL_HTML, provider="http_crawler")
    monkeypatch.setattr("app.services.providers.crawl._fetch_http_network", lambda *_a, **_kw: (js_shell, 12, None))

    # 5a: Shell never finishes rendering -> wait_for_function times out -> JS_REQUIRED -> logged False, not cached
    _install_fake_playwright(monkeypatch, rendered_html=_JS_SHELL_HTML, raise_on_wait=True)
    res_empty = fetch_page(stub, "https://empty-spa.example")
    assert res_empty is not None and res_empty.page_status == "JS_REQUIRED"
    assert ("playwright", False, "HTTP 200 (JS_REQUIRED)") in logged
    assert cached == []

    # 5b: goto times out -> logged False, not cached
    logged.clear()
    _install_fake_playwright(monkeypatch, rendered_html="", raise_on_goto=TimeoutError("Navigation timeout"))
    res_timeout = fetch_page(stub, "https://empty-spa.example")
    assert res_timeout is not None and res_timeout.provider == "http_crawler"
    assert any(prov == "playwright" and ok is False and "Navigation timeout" in (err or "") for prov, ok, err in logged)
    assert cached == []
    get_settings.cache_clear()
