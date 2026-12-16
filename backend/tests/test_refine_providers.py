from unittest.mock import Mock
import httpx
import pytest
from app.services.providers import knowledge, search, sec


def claim(value):
    return [{"mainsnak": {"datavalue": {"value": value}}}]


def entity(name="Example Systems", site="https://example-systems.test", kind="Q783794"):
    return {"labels": {"en": {"value": name}}, "descriptions": {"en": {"value": "Software company"}},
            "claims": {"P31": claim({"id": kind}), "P856": claim(site), "P452": claim({"id": "Q7397"})},
            "sitelinks": {"enwiki": {"title": name}}}


def test_wikidata_rejects_first_wrong_entity_and_keeps_reasons(monkeypatch):
    responses = iter([{"search": [{"id": "Q1"}, {"id": "Q2"}]},
                      {"entities": {"Q1": entity("Unrelated"), "Q2": entity()}}])
    monkeypatch.setattr(knowledge, "public_json", lambda *a, **k: next(responses))
    result = knowledge.discover_company(None, "Example Systems")
    assert result["selected"]["qid"] == "Q2"
    assert result["candidates"][0]["reasons"] == ["Name/alias does not match submitted company"]


@pytest.mark.parametrize("entities", [{"Q1": entity(), "Q2": entity()}, {"Q1": entity(kind="Q5")}])
def test_wikidata_withholds_ambiguous_or_noncompany_matches(monkeypatch, entities):
    responses = iter([{"search": [{"id": q} for q in entities]}, {"entities": entities}])
    monkeypatch.setattr(knowledge, "public_json", lambda *a, **k: next(responses))
    assert knowledge.discover_company(None, "Example Systems")["selected"] is None


def test_wikipedia_requires_matching_qid(monkeypatch):
    monkeypatch.setattr(knowledge, "public_json", lambda *a, **k: {"query": {"pages": {"1": {
        "title": "Wrong company", "extract": "Wrong facts", "pageprops": {"wikibase_item": "Q999"}}}}})
    assert knowledge.wikipedia_description(None, {"qid": "Q2", "wikipedia_title": "Example Systems"}) is None


def test_financial_period_selection_excludes_quarter_in_annual_filing():
    raw = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": [
        {"val": 100, "start": "2025-01-01", "end": "2025-12-31", "form": "10-K", "filed": "2026-02-01"},
        {"val": 40, "start": "2025-10-01", "end": "2025-12-31", "form": "10-K", "filed": "2026-02-01"}]}}}}}
    assert sec.financial_metrics(raw)["revenue"]["value"] == 100


def test_sec_rejects_placeholder_contact():
    assert not sec.authorized_user_agent("Research research@example.com")
    assert not sec.authorized_user_agent("")


@pytest.mark.parametrize("paygo,remaining,expected", [(0, 10, True), (10, 10, False), (None, 10, False), (0, 0, False)])
def test_tavily_account_guard(monkeypatch, paygo, remaining, expected):
    client = Mock()
    client.__enter__ = Mock(return_value=client)
    client.__exit__ = Mock(return_value=False)
    client.get.return_value = httpx.Response(200, request=httpx.Request("GET", "https://api.tavily.com/usage"), json={
        "account": {"current_plan": "Researcher", "plan_limit": remaining, "plan_usage": 0, "paygo_limit": paygo, "paygo_usage": 0},
        "key": {"usage": 0, "limit": None}})
    monkeypatch.setattr(httpx, "Client", lambda **k: client)
    assert search.verify_tavily_free_account("test-key") is expected


@pytest.mark.parametrize("confirmed,limit,usage,remaining,plan,expected", [
    (False, None, 0, 10, "Researcher", False),
    (True, None, 0, 10, "Researcher", True),
    (True, 100, 0, 10, "Researcher", False),
    (True, None, 1, 10, "Researcher", False),
    (True, None, 0, 0, "Researcher", False),
    (True, None, 0, 10, "Paid", False),
])
def test_explicit_paygo_confirmation_only_allows_null_free_account(monkeypatch, confirmed, limit, usage, remaining, plan, expected):
    from types import SimpleNamespace
    monkeypatch.setattr(search, "get_settings", lambda: SimpleNamespace(tavily_paygo_disabled_confirmed=confirmed))
    client = Mock()
    client.__enter__ = Mock(return_value=client)
    client.__exit__ = Mock(return_value=False)
    client.get.return_value = httpx.Response(200, request=httpx.Request("GET", "https://api.tavily.com/usage"), json={
        "account": {"current_plan": plan, "plan_limit": remaining, "plan_usage": 0, "paygo_limit": limit, "paygo_usage": usage},
        "key": {"usage": 0, "limit": None}})
    monkeypatch.setattr(httpx, "Client", lambda **k: client)
    assert search.verify_tavily_free_account("test-key") is expected
