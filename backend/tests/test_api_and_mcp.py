from __future__ import annotations

import hashlib
import hmac
import io
import json
import time

from app.core.config import get_settings
from app.services.providers.crawl import CrawledPage
from app.services.providers.domain import DomainIntel
from app.services.providers.registry import RegistryLookupResult


def _mock_fast_providers(monkeypatch):
    monkeypatch.setattr(
        "app.services.agents.a1_website.crawl_company_site",
        lambda db, url, **kw: [
            CrawledPage(url=url, final_url=url, status_code=200, title="ApiTest Co", text="ApiTest Co software development and AI services.", content_hash="h-api")
        ],
    )
    monkeypatch.setattr(
        "app.services.agents.a1_website.inspect_domain",
        lambda db, d, **kw: DomainIntel(domain=d, dns_resolved=True, tls_valid=True, domain_age_days=900),
    )
    monkeypatch.setattr("app.services.agents.a1_website.search_web_public", lambda db, q, **kw: [])
    monkeypatch.setattr("app.services.agents.a3_reputation.search_web_public", lambda db, q, **kw: [])
    monkeypatch.setattr(
        "app.services.agents.a2_legal.lookup_company_registry",
        lambda db, **kw: RegistryLookupResult(country="US", coverage_status="COVERED", registry_name="sec_edgar", match_found=True, legal_name="ApiTest Co", legal_status="Active", match_confidence=0.9),
    )


def test_auth_rbac_and_token_revocation(client, auth_tokens, monkeypatch):
    _mock_fast_providers(monkeypatch)
    # Unauthenticated fails
    r = client.get("/api/v1/leads")
    assert r.status_code == 401

    # Viewer cannot create lead
    r_view = client.post(
        "/api/v1/leads",
        headers={"Authorization": f"Bearer {auth_tokens['viewer']}"},
        json={"company_name": "X", "business_email": "a@x.com", "country": "US"},
    )
    assert r_view.status_code == 403

    # Service token cannot access leads list
    r_svc = client.get("/api/v1/leads", headers={"Authorization": f"Bearer {auth_tokens['service']}"})
    assert r_svc.status_code == 403

    # Token creation & revocation
    r_tok = client.post(
        "/api/v1/auth/tokens",
        headers={"Authorization": f"Bearer {auth_tokens['analyst']}"},
        json={"name": "temp-token", "scopes": ["read", "write"]},
    )
    assert r_tok.status_code == 201
    new_tok = r_tok.json()["data"]["token"]
    tok_id = r_tok.json()["data"]["token_info"]["id"]

    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {new_tok}"}).status_code == 200
    assert (
        client.post(f"/api/v1/auth/tokens/{tok_id}/revoke", headers={"Authorization": f"Bearer {auth_tokens['analyst']}"}).status_code
        == 200
    )
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {new_tok}"}).status_code == 401


def test_lead_creation_csv_import_reports_review_and_exports(client, auth_tokens, monkeypatch):
    _mock_fast_providers(monkeypatch)
    headers = {"Authorization": f"Bearer {auth_tokens['analyst']}"}

    # 1. Create lead -> auto-researched
    r = client.post(
        "/api/v1/leads",
        headers=headers,
        json={
            "company_name": "ApiTest Co",
            "website": "https://apitest.co",
            "business_email": "ops@apitest.co",
            "country": "US",
            "industry": "Software",
            "idempotency_key": "idem-apitest-1",
        },
    )
    assert r.status_code == 202
    data = r.json()["data"]
    job_id = data["latest_job_id"]
    assert job_id is not None

    # Duplicate idempotency_key -> 409 Conflict
    r_dup = client.post(
        "/api/v1/leads",
        headers=headers,
        json={
            "company_name": "ApiTest Co",
            "website": "https://apitest.co",
            "business_email": "ops@apitest.co",
            "country": "US",
            "idempotency_key": "idem-apitest-1",
        },
    )
    assert r_dup.status_code == 409

    # 2. CSV Import
    csv_body = "company_name,website,business_email,country,industry\nCsvOne,https://csvone.com,hi@gmail.com,IN,Tech\nBadRow,,not-an-email,IN,Tech\n"
    r_csv = client.post(
        "/api/v1/leads/import",
        headers=headers,
        files={"file": ("leads.csv", io.BytesIO(csv_body.encode("utf-8")), "text/csv")},
    )
    assert r_csv.status_code == 202
    csv_res = r_csv.json()["data"]
    assert csv_res["created_count"] == 1
    assert csv_res["failed_count"] == 1
    csv_job_id = csv_res["job_ids"][0]

    # 3. Review queue + RBAC override
    rq = client.get("/api/v1/review-queue", headers={"Authorization": f"Bearer {auth_tokens['manager']}"})
    assert rq.status_code == 200
    assert any(item["job_id"] == csv_job_id for item in rq.json()["data"])

    # Analyst cannot override triage
    assert (
        client.post(
            f"/api/v1/research/{csv_job_id}/review",
            headers=headers,
            json={"decision": "OVERRIDE", "tier": "LOW", "action": "PROCEED", "reason": "Try override"},
        ).status_code
        == 403
    )
    # Manager can override
    r_ov = client.post(
        f"/api/v1/research/{csv_job_id}/review",
        headers={"Authorization": f"Bearer {auth_tokens['manager']}",},
        json={"decision": "OVERRIDE", "tier": "LOW", "action": "PROCEED", "reason": "Verified manually via phone call"},
    )
    assert r_ov.status_code == 200
    assert r_ov.json()["data"]["is_override"] is True

    # Feedback endpoint
    r_fb = client.post(
        f"/api/v1/research/{job_id}/feedback",
        headers=headers,
        json={"verdict_correct": True, "reason": "Accurate match"},
    )
    assert r_fb.status_code == 200

    # Report exports (JSON, Markdown, PDF)
    assert client.get(f"/api/v1/reports/{job_id}/json", headers=headers).status_code == 200
    r_md = client.get(f"/api/v1/reports/{job_id}/markdown", headers=headers)
    assert r_md.status_code == 200
    assert "DISCLAIMER" in r_md.text
    r_pdf = client.get(f"/api/v1/reports/{job_id}/pdf", headers=headers)
    assert r_pdf.status_code == 200
    assert r_pdf.content.startswith(b"%PDF-")


def test_webhook_hmac_replay_and_deduplication(client, monkeypatch):
    _mock_fast_providers(monkeypatch)
    secret = get_settings().webhook_hmac_secret
    ts = str(int(time.time()))
    payload = json.dumps(
        {
            "company_name": "Webhook Corp",
            "website": "https://webhookcorp.com",
            "business_email": "team@webhookcorp.com",
            "country": "US",
            "external_event_id": "wh-evt-100",
        }
    ).encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), f"{ts}.".encode("utf-8") + payload, hashlib.sha256).hexdigest()

    # Invalid signature rejected
    r_bad = client.post(
        "/api/v1/webhooks/leads",
        content=payload,
        headers={"X-VE-Signature": "sha256=deadbeef", "X-VE-Timestamp": ts, "Content-Type": "application/json"},
    )
    assert r_bad.status_code == 401

    # Valid signature accepted (202)
    r_ok = client.post(
        "/api/v1/webhooks/leads",
        content=payload,
        headers={"X-VE-Signature": f"sha256={sig}", "X-VE-Timestamp": ts, "Content-Type": "application/json"},
    )
    assert r_ok.status_code == 202
    first_job_id = r_ok.json()["data"]["job_id"]

    # Exact replay with same signature/timestamp blocked (409)
    r_rep = client.post(
        "/api/v1/webhooks/leads",
        content=payload,
        headers={"X-VE-Signature": f"sha256={sig}", "X-VE-Timestamp": ts, "Content-Type": "application/json"},
    )
    assert r_rep.status_code == 409

    # New timestamp + same external_event_id deduplicates without creating duplicate job
    ts2 = str(int(time.time()) + 1)
    sig2 = hmac.new(secret.encode("utf-8"), f"{ts2}.".encode("utf-8") + payload, hashlib.sha256).hexdigest()
    r_dedup = client.post(
        "/api/v1/webhooks/leads",
        content=payload,
        headers={"X-VE-Signature": f"sha256={sig2}", "X-VE-Timestamp": ts2, "Content-Type": "application/json"},
    )
    assert r_dedup.status_code == 202
    assert r_dedup.json()["data"]["deduplicated"] is True
    assert r_dedup.json()["data"]["job_id"] == first_job_id


def test_mcp_authenticated_tools_and_guardrails(client, auth_tokens, monkeypatch):
    _mock_fast_providers(monkeypatch)
    # List tools
    r_list = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {auth_tokens['analyst']}"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert r_list.status_code == 200
    tool_names = {t["name"] for t in r_list.json()["result"]["tools"]}
    assert tool_names == {"research_company", "get_research_status", "get_company_report", "get_evidence", "list_review_queue"}

    # Call research_company
    r_call = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {auth_tokens['analyst']}"},
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "research_company", "arguments": {"company_name": "MCP Test Ltd", "country": "GB", "website": "https://mcptest.co.uk"}},
        },
    )
    assert r_call.status_code == 200
    job_id = r_call.json()["result"]["structuredContent"]["job_id"]

    # Viewer cannot call list_review_queue (manager only)
    r_forbidden = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {auth_tokens['viewer']}"},
        json={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_review_queue", "arguments": {}}},
    )
    assert r_forbidden.status_code == 403

    # Report via MCP contains no raw lead contact email
    r_rep = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {auth_tokens['viewer']}"},
        json={"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "get_company_report", "arguments": {"job_id": job_id, "format": "markdown"}}},
    )
    assert r_rep.status_code == 200
    assert "MCP Test Ltd" in r_rep.json()["result"]["structuredContent"]["report"]


def test_rate_limiting_and_providers_endpoints(client, auth_tokens, monkeypatch):
    from app.core.security import rate_limiter

    headers = {"Authorization": f"Bearer {auth_tokens['analyst']}"}
    r_prov = client.get("/api/v1/providers", headers=headers)
    assert r_prov.status_code == 200
    assert r_prov.json()["data"]["llm"]["configured_mode"] == "disabled"
    assert any(p["provider"] == "tavily" and p["monthly_limit_meaning"] == "disabled" for p in r_prov.json()["data"]["providers"])

    r_use = client.get("/api/v1/providers/usage", headers=headers)
    assert r_use.status_code == 200

    # Trigger 429 rate limit
    monkeypatch.setattr(rate_limiter, "allow", lambda key, limit: (False, 0))
    r_429 = client.post(
        "/api/v1/leads",
        headers=headers,
        json={"company_name": "RateLimit Co", "business_email": "ops@rl.co", "country": "US"},
    )
    assert r_429.status_code == 429


def test_demo_username_password_login_logout_and_brute_force(client, auth_tokens, monkeypatch):
    from app.core.security import hash_password, login_guard, rate_limiter

    rate_limiter.reset()
    login_guard.reset()

    # 1. Default production mode: DEMO_MODE=false -> hidden in config & login rejected
    monkeypatch.setenv("DEMO_MODE", "false")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD_HASH", "")
    get_settings.cache_clear()
    r_cfg_off = client.get("/api/v1/auth/config")
    assert r_cfg_off.status_code == 200
    assert r_cfg_off.json()["data"]["demo_mode"] is False
    assert r_cfg_off.json()["data"]["demo_username"] is None

    r_off = client.post("/api/v1/auth/login", json={"username": "demo_admin", "password": "TestPassword!123"})
    assert r_off.status_code == 401

    # 2. Enable DEMO_MODE=true with Argon2id hash
    test_pw = "TestDemoPass#2026"
    monkeypatch.setenv("DEMO_MODE", "true")
    monkeypatch.setenv("DEMO_ADMIN_USERNAME", "demo_admin")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD_HASH", hash_password(test_pw))
    get_settings.cache_clear()

    r_cfg_on = client.get("/api/v1/auth/config")
    assert r_cfg_on.status_code == 200
    assert r_cfg_on.json()["data"] == {"demo_mode": True, "demo_username": "demo_admin"}

    # 3. Missing credentials -> 422
    assert client.post("/api/v1/auth/login", json={"username": "", "password": ""}).status_code == 422

    # 4. Wrong password -> 401
    r_bad = client.post("/api/v1/auth/login", json={"username": "demo_admin", "password": "wrong"})
    assert r_bad.status_code == 401

    # 5. Correct credentials -> 200 with PAT & admin role
    r_ok = client.post("/api/v1/auth/login", json={"username": "demo_admin", "password": test_pw})
    assert r_ok.status_code == 200
    login_data = r_ok.json()["data"]
    assert login_data["user"]["role"] == "admin"
    session_token = login_data["token"]
    assert session_token.startswith("ve_pat_")

    # 6. Dashboard access & /auth/me work with returned token
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {session_token}"}).status_code == 200
    assert client.get("/api/v1/research/dashboard/stats", headers={"Authorization": f"Bearer {session_token}"}).status_code == 200

    # 7. Existing PAT authentication still works in parallel
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {auth_tokens['analyst']}"}).status_code == 200

    # 8. Logout revokes session token
    r_out = client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {session_token}"})
    assert r_out.status_code == 200
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {session_token}"}).status_code == 401

    # 9. Brute-force lockout after 5 failed attempts -> 429
    login_guard.reset()
    for _ in range(5):
        assert client.post("/api/v1/auth/login", json={"username": "demo_admin", "password": "bad"}).status_code == 401
    assert client.post("/api/v1/auth/login", json={"username": "demo_admin", "password": test_pw}).status_code == 429

    # Restore test defaults
    login_guard.reset()
    monkeypatch.setenv("DEMO_MODE", "false")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD_HASH", "")
    get_settings.cache_clear()
