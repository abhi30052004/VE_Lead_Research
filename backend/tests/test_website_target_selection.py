from __future__ import annotations

from app.schemas.research import EntityResolutionResult, WebsiteValidation
from app.services.agents.a1_website import _homepage_url, _unfetched_pointer_site
from app.services.providers import domain as domain_mod


def _er(*validations: WebsiteValidation) -> EntityResolutionResult:
    return EntityResolutionResult(status="UNRESOLVED", website_validations=list(validations))


def test_subdomain_search_hit_maps_to_registered_homepage() -> None:
    assert _homepage_url("https://info.tcs.com/") == "https://tcs.com"
    assert _homepage_url("https://careers.example.co.uk/jobs") == "https://example.co.uk"
    # Apex and www hosts are kept as found
    assert _homepage_url("https://www.tcs.com/") == "https://www.tcs.com/"
    assert _homepage_url("https://tcs.com/about") == "https://tcs.com/about"


def test_blocked_knowledge_base_site_is_reused() -> None:
    er = _er(WebsiteValidation(url="https://www.tcs.com/", registered_domain="tcs.com", sources=["wikidata"],
                               fetched=False, reason="Page unreachable, non-2xx or empty"))
    assert _unfetched_pointer_site(er) == "https://www.tcs.com/"


def test_fetched_but_rejected_or_search_only_sites_are_not_reused() -> None:
    rejected = WebsiteValidation(url="https://other.com", registered_domain="other.com", sources=["wikidata"],
                                 fetched=True, reason="Company name not present on page")
    search_only = WebsiteValidation(url="https://guess.com", registered_domain="guess.com", sources=["search"])
    assert _unfetched_pointer_site(_er(rejected, search_only)) is None
    assert _unfetched_pointer_site(None) is None


def test_rdap_queries_registered_domain_not_subdomain(monkeypatch) -> None:
    requested: list[str] = []

    class _Resp:
        status_code = 404

        def json(self):
            return {}

    class _Client:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url, *a, **k):
            requested.append(url)
            return _Resp()

    monkeypatch.setattr(domain_mod, "resolve_public_addresses", lambda *a, **k: (_ for _ in ()).throw(OSError()))
    monkeypatch.setattr(domain_mod.dns.resolver, "resolve", lambda *a, **k: (_ for _ in ()).throw(OSError()))
    monkeypatch.setattr(domain_mod.httpx, "Client", _Client)
    monkeypatch.setattr(domain_mod, "validate_url_ssrf", lambda *a, **k: None)
    monkeypatch.setattr(domain_mod, "get_settings", lambda: type("S", (), {"enable_google_public_dns": False})())
    domain_mod.inspect_domain_network("info.tcs.com", 2, None)
    assert requested and all(u.endswith("/domain/tcs.com") for u in requested), requested
