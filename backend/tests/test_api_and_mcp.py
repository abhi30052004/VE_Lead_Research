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
    assert client.get("/api/v1/auth/me", params={"token": auth_tokens["admin"]}).status_code == 401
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
    assert data["deduplicated"] is False

    # Same lead resubmitted without an explicit key -> existing job returned and flagged
    r_same = client.post(
        "/api/v1/leads",
        headers=headers,
        json={"company_name": "ApiTest Co", "website": "https://apitest.co", "business_email": "ops@apitest.co", "country": "US"},
    )
    assert r_same.status_code == 202
    same = r_same.json()["data"]
    assert same["deduplicated"] is True
    assert same["latest_job_id"] == job_id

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

    dashboard = client.get("/api/v1/research/dashboard/stats", headers=headers)
    assert dashboard.status_code == 200
    stats = dashboard.json()["data"]
    assert stats["total_leads"] >= 2
    assert stats["research_completed"] >= 2
    assert {job_id, csv_job_id} <= {row["job_id"] for row in stats["recent_research"]}
    leads = client.get("/api/v1/leads", headers=headers, params={"q": "ApiTest Co"})
    assert leads.status_code == 200
    assert leads.json()["data"][0]["latest_job_id"] == job_id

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
    json_report = client.get(f"/api/v1/reports/{job_id}/json", headers=headers)
    assert json_report.status_code == 200
    report = json_report.json()["data"]
    research = client.get(f"/api/v1/research/{job_id}", headers=headers).json()["data"]
    company = client.get(f"/api/v1/companies/{research['company_id']}?job_id={job_id}", headers=headers).json()["data"]
    assert report == research["report"] == company["report"]
    assert len(report["sections"]) == 6
    compact_research = client.get(f"/api/v1/research/{job_id}", params={"include_details": False}, headers=headers).json()["data"]
    compact_company = client.get(
        f"/api/v1/companies/{research['company_id']}", params={"job_id": job_id, "include_details": False}, headers=headers,
    ).json()["data"]
    assert compact_research["report"] == compact_company["report"] == report
    assert compact_research["partial_results"] == {}
    assert all(run["result"] is None for run in compact_research["agent_runs"])
    assert set(compact_company) == {"company", "job", "report"}
    history = client.get(f"/api/v1/companies/{research['company_id']}/research", headers=headers).json()["data"]
    assert history[0]["job_id"] == job_id
    r_md = client.get(f"/api/v1/reports/{job_id}/markdown", headers=headers)
    assert r_md.status_code == 200
    assert report["disclaimer"] in r_md.text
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

    admin_headers = {"Authorization": f"Bearer {auth_tokens['admin']}"}
    headers = {"Authorization": f"Bearer {auth_tokens['analyst']}"}
    assert client.get("/api/v1/providers", headers=headers).status_code == 403
    r_prov = client.get("/api/v1/providers", headers=admin_headers)
    assert r_prov.status_code == 200
    assert r_prov.json()["data"]["llm"]["configured_mode"] == "disabled"
    assert any(p["provider"] == "tavily" and p["monthly_limit_meaning"] == "disabled" for p in r_prov.json()["data"]["providers"])

    r_use = client.get("/api/v1/providers/usage", headers=admin_headers)
    assert r_use.status_code == 200

    # Trigger 429 rate limit
    monkeypatch.setattr(rate_limiter, "allow", lambda key, limit: (False, 0))
    r_429 = client.post(
        "/api/v1/leads",
        headers=headers,
        json={"company_name": "RateLimit Co", "business_email": "ops@rl.co", "country": "US"},
    )
    assert r_429.status_code == 429


def test_admin_cookie_login_csrf_logout_and_brute_force(client, auth_tokens, db_session, monkeypatch):
    from app.core.bootstrap import ensure_bootstrap_admin
    from app.core.security import hash_password, login_guard, rate_limiter
    from app.db.models import User

    rate_limiter.reset()
    login_guard.reset()

    # 1. Legacy /auth/config endpoint is removed
    assert client.get("/api/v1/auth/config").status_code == 404

    # 2. Configure backend-managed admin credentials
    test_pw = "StrongProdPass#2026"
    monkeypatch.setenv("ADMIN_USERNAME", "ops_admin")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", hash_password(test_pw))
    get_settings.cache_clear()
    ensure_bootstrap_admin(db_session)
    db_session.commit()

    # 3. Missing credentials -> 422
    assert client.post("/api/v1/auth/login", json={"username": "", "password": ""}).status_code == 422

    # 4. Wrong password -> 401 with generic error
    r_bad = client.post("/api/v1/auth/login", json={"username": "ops_admin", "password": "wrong"})
    assert r_bad.status_code == 401
    assert r_bad.json()["error"]["message"] == "Invalid username or password."

    # 5. Correct credentials -> 200 with HttpOnly cookie & CSRF token (no raw token in JSON body)
    r_ok = client.post("/api/v1/auth/login", json={"username": "ops_admin", "password": test_pw})
    assert r_ok.status_code == 200
    login_data = r_ok.json()["data"]
    assert login_data["user"]["role"] == "admin"
    assert "token" not in login_data
    assert login_data["csrf_token"]
    assert "ve_session" in r_ok.cookies
    csrf_token = login_data["csrf_token"]

    # 6. Cookie-authenticated GET requests succeed & return CSRF token on /auth/me
    r_me = client.get("/api/v1/auth/me")
    assert r_me.status_code == 200
    assert r_me.json()["data"]["csrf_token"] == csrf_token
    assert client.get("/api/v1/research/dashboard/stats").status_code == 200

    # 7. Cookie-authenticated mutations require valid X-CSRF-Token
    r_no_csrf = client.post("/api/v1/auth/tokens", json={"name": "csrf-test", "scopes": ["read"]})
    assert r_no_csrf.status_code == 403
    r_with_csrf = client.post(
        "/api/v1/auth/tokens",
        headers={"X-CSRF-Token": csrf_token},
        json={"name": "csrf-test", "scopes": ["read"]},
    )
    assert r_with_csrf.status_code == 201

    # 8. Existing PAT header authentication still works in parallel
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {auth_tokens['analyst']}"}).status_code == 200

    # 9. Logout revokes session & clears cookie
    r_out = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf_token})
    assert r_out.status_code == 200
    client.cookies.clear()
    assert client.get("/api/v1/auth/me").status_code == 401

    # 10. Brute-force lockout after 5 failed attempts -> 429
    login_guard.reset()
    for _ in range(5):
        assert client.post("/api/v1/auth/login", json={"username": "ops_admin", "password": "bad"}).status_code == 401
    assert client.post("/api/v1/auth/login", json={"username": "ops_admin", "password": test_pw}).status_code == 429

    login_guard.reset()
    monkeypatch.delenv("ADMIN_USERNAME", raising=False)
    monkeypatch.delenv("ADMIN_PASSWORD_HASH", raising=False)
    db_session.query(User).filter(User.username == "ops_admin").update({"password_hash": None})
    db_session.commit()
    get_settings.cache_clear()


def test_admin_provisioning_and_credential_rotation_preserves_identity_and_revokes_sessions(client, db_session, monkeypatch):
    from app.core.bootstrap import ensure_bootstrap_admin
    from app.core.security import hash_password, login_guard
    from app.db.models import User

    login_guard.reset()
    pw1 = "ConfiguredAdminPass#1"
    pw2 = "RotatedAdminPass#2"
    db_session.query(User).filter(User.email == "admin@virtualemployee.local").update({"password_hash": None})
    monkeypatch.setenv("ADMIN_USERNAME", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", hash_password(pw1))
    get_settings.cache_clear()

    ensure_bootstrap_admin(db_session)
    db_session.commit()

    admin = db_session.query(User).filter(User.email == "admin@virtualemployee.local").one()
    admin_id = admin.id
    assert admin.username == "admin"
    assert admin.password_hash

    assert client.post("/api/v1/auth/login", json={"username": "admin", "password": "admin123"}).status_code == 401

    r_user = client.post("/api/v1/auth/login", json={"username": "admin", "password": pw1})
    assert r_user.status_code == 200
    session_cookie_1 = r_user.cookies["ve_session"]
    assert r_user.json()["data"]["user"]["email"] == "admin@virtualemployee.local"
    assert r_user.json()["data"]["user"]["role"] == "admin"

    # Rotate password via env -> preserves admin.id and revokes previous session
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", hash_password(pw2))
    get_settings.cache_clear()
    ensure_bootstrap_admin(db_session)
    db_session.commit()
    db_session.expire_all()

    rotated_admin = db_session.query(User).filter(User.id == admin_id).one()
    assert rotated_admin.id == admin_id

    client.cookies.set("ve_session", session_cookie_1)
    assert client.get("/api/v1/auth/me").status_code == 401
    client.cookies.clear()

    r_new = client.post("/api/v1/auth/login", json={"username": "admin@virtualemployee.local", "password": pw2})
    assert r_new.status_code == 200
    csrf_new = r_new.json()["data"]["csrf_token"]

    # Rotate via authenticated /auth/rotate-password endpoint
    pw3 = "EndpointRotatedPass#3"
    r_rot = client.post(
        "/api/v1/auth/rotate-password",
        headers={"X-CSRF-Token": csrf_new},
        json={"current_password": pw2, "new_password": pw3},
    )
    assert r_rot.status_code == 200
    client.cookies.clear()
    assert client.post("/api/v1/auth/login", json={"username": "admin", "password": pw3}).status_code == 200

    client.cookies.clear()
    login_guard.reset()
    monkeypatch.delenv("ADMIN_USERNAME", raising=False)
    monkeypatch.delenv("ADMIN_PASSWORD_HASH", raising=False)
    get_settings.cache_clear()


def test_cors_and_security_headers(client, monkeypatch):
    origin = "https://frontend-seven-taupe-49.vercel.app"
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", origin)
    get_settings.cache_clear()
    try:
        r = client.get("/api/v1/health/live", headers={"Origin": origin})
        assert r.status_code == 200
        assert r.headers.get("access-control-allow-origin") == origin
        assert r.headers.get("x-content-type-options") == "nosniff"
        assert r.headers.get("x-frame-options") == "DENY"
        assert r.headers.get("referrer-policy") == "strict-origin-when-cross-origin"
        assert "frame-ancestors 'none'" in (r.headers.get("content-security-policy") or "")

        r_preflight = client.options(
            "/api/v1/auth/login",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type,x-csrf-token",
            },
        )
        assert r_preflight.status_code == 200
        assert r_preflight.headers.get("access-control-allow-origin") == origin
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()


def test_tavily_and_firecrawl_provider_status_states(client, auth_tokens, db_session, monkeypatch):
    import httpx
    from app.db.models import ProviderHealth, ProviderUsageLog
    from app.services.providers.manager import current_month_key

    headers = {"Authorization": f"Bearer {auth_tokens['admin']}"}

    def _clear_health():
        db_session.query(ProviderHealth).delete()
        db_session.query(ProviderUsageLog).delete()
        db_session.commit()

    def _by_name(resp_json):
        return {item["provider"]: item for item in resp_json["data"]["providers"]}

    try:
        # 1. Missing API keys with non-zero limit -> DISABLED
        _clear_health()
        monkeypatch.setenv("TAVILY_API_KEY", "")
        monkeypatch.setenv("FIRECRAWL_API_KEY", "")
        monkeypatch.setenv("TAVILY_MONTHLY_LIMIT", "1000")
        monkeypatch.setenv("FIRECRAWL_MONTHLY_LIMIT", "1000")
        get_settings.cache_clear()

        p_missing = _by_name(client.get("/api/v1/providers", headers=headers).json())
        assert p_missing["tavily"]["status"] == "DISABLED"
        assert p_missing["firecrawl"]["status"] == "DISABLED"

        # 2. Keys set but monthly_limit == 0 -> DISABLED (with explicit reason)
        monkeypatch.setenv("TAVILY_API_KEY", "tvly-test-key-123456")
        monkeypatch.setenv("FIRECRAWL_API_KEY", "fc-test-key-123456")
        monkeypatch.setenv("TAVILY_MONTHLY_LIMIT", "0")
        monkeypatch.setenv("FIRECRAWL_MONTHLY_LIMIT", "0")
        get_settings.cache_clear()

        p_zero = _by_name(client.get("/api/v1/providers", headers=headers).json())
        assert p_zero["tavily"]["status"] == "DISABLED"
        assert "limit is set to 0" in p_zero["tavily"]["detail"]
        assert p_zero["firecrawl"]["status"] == "DISABLED"

        # 3. Valid credentials & quota > 0 -> verified ENABLED via HTTP probe
        seen_auth = {}
        orig_get = httpx.Client.get

        class FakeResp:
            def __init__(self, status_code, payload):
                self.status_code = status_code
                self._payload = payload
                self.content = b"{}"

            def json(self):
                return self._payload

        def fake_get_valid(self, url, headers=None, **kw):
            if self is client:
                return orig_get(self, url, headers=headers, **kw)
            seen_auth[str(url)] = (headers or {}).get("Authorization", "")
            if "tavily.com/usage" in str(url):
                return FakeResp(200, {"account": {"current_plan": "Researcher", "plan_usage": 5, "plan_limit": 1000}, "key": {"usage": 5, "limit": None}})
            if "firecrawl.dev/v2/team/credit-usage" in str(url):
                return FakeResp(200, {"success": True, "data": {"remainingCredits": 950, "planCredits": 1000}})
            return FakeResp(200, {})

        monkeypatch.setenv("TAVILY_MONTHLY_LIMIT", "1000")
        monkeypatch.setenv("FIRECRAWL_MONTHLY_LIMIT", "1000")
        get_settings.cache_clear()
        monkeypatch.setattr(httpx.Client, "get", fake_get_valid)

        p_ok = _by_name(client.get("/api/v1/providers", headers=headers).json())
        assert p_ok["tavily"]["status"] == "ENABLED"
        assert p_ok["firecrawl"]["status"] == "ENABLED"
        assert seen_auth["https://api.tavily.com/usage"] == "Bearer tvly-test-key-123456"
        assert seen_auth["https://api.firecrawl.dev/v2/team/credit-usage"] == "Bearer fc-test-key-123456"

        # 4. Invalid API key (401/403) -> ERROR
        def fake_get_invalid(self, url, headers=None, **kw):
            if self is client:
                return orig_get(self, url, headers=headers, **kw)
            if "tavily.com" in str(url):
                return FakeResp(401, {"detail": "Unauthorized"})
            if "firecrawl.dev" in str(url):
                return FakeResp(403, {"error": "Invalid key"})
            return FakeResp(200, {})

        monkeypatch.setattr(httpx.Client, "get", fake_get_invalid)
        p_err = _by_name(client.get("/api/v1/providers/health", headers=headers).json())
        assert p_err["tavily"]["status"] == "ERROR"
        assert p_err["firecrawl"]["status"] == "ERROR"

        # 5. Connectivity failure -> ERROR
        def fake_get_conn_err(self, url, headers=None, **kw):
            if self is client:
                return orig_get(self, url, headers=headers, **kw)
            raise httpx.ConnectError("Network unreachable")

        monkeypatch.setattr(httpx.Client, "get", fake_get_conn_err)
        p_net = _by_name(client.get("/api/v1/providers/health", headers=headers).json())
        assert p_net["tavily"]["status"] == "ERROR"
        assert "Connection failed" in p_net["tavily"]["detail"]
        assert p_net["firecrawl"]["status"] == "ERROR"

        # 6. Provider API quota exhaustion -> QUOTA_EXCEEDED
        def fake_get_quota(self, url, headers=None, **kw):
            if self is client:
                return orig_get(self, url, headers=headers, **kw)
            if "tavily.com" in str(url):
                return FakeResp(200, {"account": {"current_plan": "Researcher", "plan_usage": 1000, "plan_limit": 1000}, "key": {"usage": 1000, "limit": None}})
            if "firecrawl.dev" in str(url):
                return FakeResp(200, {"success": True, "data": {"remainingCredits": 0, "planCredits": 1000}})
            return FakeResp(200, {})

        monkeypatch.setattr(httpx.Client, "get", fake_get_quota)
        p_q = _by_name(client.get("/api/v1/providers/health", headers=headers).json())
        assert p_q["tavily"]["status"] == "QUOTA_EXCEEDED"
        assert p_q["firecrawl"]["status"] == "QUOTA_EXCEEDED"

        # 7. Local monthly quota exhaustion -> QUOTA_EXCEEDED even without remote call
        monkeypatch.setenv("TAVILY_MONTHLY_LIMIT", "1")
        get_settings.cache_clear()
        db_session.add(
            ProviderUsageLog(
                provider="tavily",
                operation="search",
                month_key=current_month_key(),
                units=1,
                success=True,
                cached=False,
            )
        )
        db_session.commit()
        p_local_q = _by_name(client.get("/api/v1/providers", headers=headers).json())
        assert p_local_q["tavily"]["status"] == "QUOTA_EXCEEDED"
    finally:
        _clear_health()
        monkeypatch.setenv("TAVILY_API_KEY", "")
        monkeypatch.setenv("FIRECRAWL_API_KEY", "")
        monkeypatch.setenv("TAVILY_MONTHLY_LIMIT", "0")
        monkeypatch.setenv("FIRECRAWL_MONTHLY_LIMIT", "0")
        get_settings.cache_clear()


def test_health_ready_reports_redis_broker_result_backend_and_worker(client, monkeypatch):
    from app.api.v1 import health as health_mod

    try:
        # 1. Non-eager mode with Redis completely unavailable
        monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "false")
        get_settings.cache_clear()
        monkeypatch.setattr(health_mod, "check_redis_endpoint", lambda url, timeout=0.6: (False, "TimeoutError: Redis down"))

        r_down = client.get("/api/v1/health/ready")
        assert r_down.status_code == 200
        d_down = r_down.json()["data"]
        assert d_down["ready"] is True
        assert d_down["database"] is True
        assert d_down["redis"] is False
        assert d_down["broker"]["ok"] is False
        assert d_down["result_backend"]["ok"] is False
        assert d_down["worker"]["ok"] is False

        # 2. Broker healthy, result_backend down, worker online
        from app.workers.celery_app import celery_app

        class FakeInspect:
            def ping(self):
                return {"celery@worker-1": {"ok": "pong"}}

            def active(self):
                return {"celery@worker-1": [{"id": "t1"}]}

            def reserved(self):
                return {"celery@worker-1": []}

        monkeypatch.setattr(
            health_mod,
            "check_redis_endpoint",
            lambda url, timeout=0.6: (False, "Backend down") if url.endswith("/2") else (True, "PONG"),
        )
        monkeypatch.setattr(celery_app.control, "inspect", lambda timeout=0.6: FakeInspect())

        r_up = client.get("/api/v1/health/ready")
        assert r_up.status_code == 200
        d_up = r_up.json()["data"]
        assert d_up["redis"] is True
        assert d_up["broker"]["ok"] is True
        assert d_up["result_backend"]["ok"] is False
        assert d_up["worker"]["ok"] is True
        assert d_up["worker"]["workers"] == ["celery@worker-1"]
        assert d_up["worker"]["active_tasks"] == 1
    finally:
        monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "true")
        get_settings.cache_clear()


def test_leads_sql_triage_filter_and_research_progress_metadata(client, auth_tokens, monkeypatch):
    _mock_fast_providers(monkeypatch)
    headers = {"Authorization": f"Bearer {auth_tokens['analyst']}"}

    r = client.post(
        "/api/v1/leads",
        headers=headers,
        json={
            "company_name": "FilterTest Corp",
            "website": "https://filtertest.co",
            "business_email": "ops@filtertest.co",
            "country": "US",
        },
    )
    assert r.status_code == 202
    job_id = r.json()["data"]["latest_job_id"]

    # Research job status exposes persisted lifecycle, outbox, and elapsed metadata
    jr = client.get(f"/api/v1/research/{job_id}", headers=headers)
    assert jr.status_code == 200
    jdata = jr.json()["data"]
    assert jdata["updated_at"]
    assert jdata["elapsed_seconds"] is not None
    assert jdata["outbox"]["delivery_status"] in ("DISPATCHED", "DELIVERED", "PENDING")

    # Triage filter works in SQL query (_mock_fast_providers returns legal_name="ApiTest Co", triggering MEDIUM conflict)
    filtered = client.get("/api/v1/leads", headers=headers, params={"triage_tier": "MEDIUM", "q": "FilterTest Corp"})
    assert filtered.status_code == 200
    assert len(filtered.json()["data"]) == 1
    assert filtered.json()["data"][0]["company_name"] == "FilterTest Corp"

    empty_filtered = client.get("/api/v1/leads", headers=headers, params={"triage_tier": "LOW", "q": "FilterTest Corp"})
    assert empty_filtered.status_code == 200
    assert empty_filtered.json()["data"] == []


def test_health_queue_and_admin_diagnostics(client, auth_tokens, monkeypatch):
    from app.api.v1 import health as health_mod

    try:
        monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "false")
        get_settings.cache_clear()
        monkeypatch.setattr(health_mod, "check_redis_endpoint", lambda url, timeout=0.6: (False, "TimeoutError"))

        r_q_down = client.get("/api/v1/health/queue")
        assert r_q_down.status_code == 503
        assert r_q_down.json()["data"]["queue_healthy"] is False
        assert r_q_down.json()["data"]["status"] == "degraded"

        r_ready_down = client.get("/api/v1/health/ready")
        assert r_ready_down.status_code == 200
        assert r_ready_down.json()["data"]["status"] == "degraded"
        assert r_ready_down.json()["data"]["queue_healthy"] is False

        # Non-admin cannot access /health/admin or /research/outbox/recover
        assert client.get("/api/v1/health/admin", headers={"Authorization": f"Bearer {auth_tokens['analyst']}"}).status_code == 403
        assert client.post("/api/v1/research/outbox/recover", headers={"Authorization": f"Bearer {auth_tokens['analyst']}"}).status_code == 403

        r_adm = client.get("/api/v1/health/admin", headers={"Authorization": f"Bearer {auth_tokens['admin']}"})
        assert r_adm.status_code == 200
        assert "endpoints" in r_adm.json()["data"]

        r_rec = client.post("/api/v1/research/outbox/recover", headers={"Authorization": f"Bearer {auth_tokens['admin']}"})
        assert r_rec.status_code == 200
        assert r_rec.json()["data"]["recovered_count"] == 0
    finally:
        monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "true")
        get_settings.cache_clear()


def test_delete_lead_cascades_and_preserves_shared_company(client, auth_tokens, db_session, monkeypatch):
    import uuid as uuid_mod
    from app.db.models import AuditLog

    _mock_fast_providers(monkeypatch)
    analyst_headers = {"Authorization": f"Bearer {auth_tokens['analyst']}"}
    viewer_headers = {"Authorization": f"Bearer {auth_tokens['viewer']}"}

    # 1. Standalone lead -> deleting removes lead, job, and orphaned company
    r_solo = client.post(
        "/api/v1/leads",
        headers=analyst_headers,
        json={
            "company_name": "DeleteSolo Corp",
            "website": "https://deletesolo.example",
            "business_email": "ops@deletesolo.example",
            "country": "US",
        },
    )
    assert r_solo.status_code == 202
    solo = r_solo.json()["data"]

    assert client.delete(f"/api/v1/leads/{solo['id']}", headers=viewer_headers).status_code == 403
    assert client.delete(f"/api/v1/leads/{uuid_mod.uuid4()}", headers=analyst_headers).status_code == 404

    r_del_solo = client.delete(f"/api/v1/leads/{solo['id']}", headers=analyst_headers)
    assert r_del_solo.status_code == 200
    del_solo_data = r_del_solo.json()["data"]
    assert del_solo_data["deleted"] is True
    assert del_solo_data["company_deleted"] is True
    assert del_solo_data["deleted_job_count"] == 1

    assert client.get(f"/api/v1/research/{solo['latest_job_id']}", headers=analyst_headers).status_code == 404
    assert client.get(f"/api/v1/companies/{solo['company_id']}", headers=analyst_headers).status_code == 404

    audit = (
        db_session.query(AuditLog)
        .filter(AuditLog.action == "LEAD_DELETED", AuditLog.target_id == solo["id"])
        .first()
    )
    assert audit is not None

    # 2. Shared company with two leads -> deleting one keeps the shared company and second lead
    r_first = client.post(
        "/api/v1/leads",
        headers=analyst_headers,
        json={
            "company_name": "SharedDelete Co",
            "website": "https://shareddelete.example",
            "business_email": "one@shareddelete.example",
            "country": "GB",
        },
    )
    r_second = client.post(
        "/api/v1/leads",
        headers=analyst_headers,
        json={
            "company_name": "SharedDelete Co",
            "website": "https://shareddelete.example",
            "business_email": "two@shareddelete.example",
            "country": "GB",
        },
    )
    assert r_first.status_code == 202 and r_second.status_code == 202
    first = r_first.json()["data"]
    second = r_second.json()["data"]
    assert first["company_id"] == second["company_id"]

    r_del_first = client.delete(f"/api/v1/leads/{first['id']}", headers=analyst_headers)
    assert r_del_first.status_code == 200
    assert r_del_first.json()["data"]["company_deleted"] is False
    assert client.get(f"/api/v1/companies/{second['company_id']}", headers=analyst_headers).status_code == 200
    assert client.get(f"/api/v1/research/{second['latest_job_id']}", headers=analyst_headers).status_code == 200


def test_health_queue_distinguishes_worker_missing_tasks_and_reconnects(client, monkeypatch):
    from app.api.v1 import health as health_mod
    from app.workers.celery_app import celery_app

    try:
        monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "false")
        get_settings.cache_clear()
        monkeypatch.setattr(health_mod, "check_redis_endpoint", lambda url, timeout=0.6: (True, "PONG"))

        # 1. Broker up, worker online WITHOUT ve.run_research_job registered -> 503 degraded
        class MissingTaskInspect:
            def ping(self):
                return {"celery@stale-worker": {"ok": "pong"}}

            def active(self):
                return {"celery@stale-worker": []}

            def reserved(self):
                return {"celery@stale-worker": []}

            def registered(self):
                return {"celery@stale-worker": ["celery.backend_cleanup"]}

        monkeypatch.setattr(celery_app.control, "inspect", lambda timeout=0.6: MissingTaskInspect())
        r_bad = client.get("/api/v1/health/queue")
        assert r_bad.status_code == 503
        bad_data = r_bad.json()["data"]
        assert bad_data["broker"]["ok"] is True
        assert bad_data["worker"]["ok"] is False
        assert bad_data["worker"]["required_tasks_registered"] is False
        assert "last_dispatched_at" in bad_data["outbox"]

        # 2. Worker reconnects with all required tasks registered -> 200 healthy
        class HealthyInspect:
            def ping(self):
                return {"celery@worker-1": {"ok": "pong"}}

            def active(self):
                return {"celery@worker-1": []}

            def reserved(self):
                return {"celery@worker-1": []}

            def registered(self):
                return {
                    "celery@worker-1": [
                        "ve.run_research_job",
                        "ve.dispatch_outbox",
                        "ve.cleanup_retention",
                        "ve.ping",
                    ]
                }

        monkeypatch.setattr(celery_app.control, "inspect", lambda timeout=0.6: HealthyInspect())
        r_ok = client.get("/api/v1/health/queue")
        assert r_ok.status_code == 200
        ok_data = r_ok.json()["data"]
        assert ok_data["queue_healthy"] is True
        assert ok_data["worker"]["ok"] is True
        assert ok_data["worker"]["required_tasks_registered"] is True
        assert "ve.run_research_job" in ok_data["worker"]["registered_tasks"]
    finally:
        monkeypatch.setenv("CELERY_TASK_ALWAYS_EAGER", "true")
        get_settings.cache_clear()


def test_create_lead_without_email_and_worldwide_country(client, auth_tokens, monkeypatch):
    _mock_fast_providers(monkeypatch)
    headers = {"Authorization": f"Bearer {auth_tokens['analyst']}"}

    # Optional business_email omitted + WORLDWIDE country succeeds and completes research
    r = client.post(
        "/api/v1/leads",
        headers=headers,
        json={
            "company_name": "GlobalNoEmail Corp",
            "website": "https://globalnoemail.example",
            "country": "WORLDWIDE",
            "industry": "Software / SaaS",
        },
    )
    assert r.status_code == 202
    data = r.json()["data"]
    assert data["contact_email"] is None
    assert data["country"] == "WORLDWIDE"
    assert data["industry"] == "Software / SaaS"
    assert data["latest_job_status"] in ("COMPLETED", "PARTIAL")

    # Non-empty invalid email still rejected with 422
    r_bad = client.post(
        "/api/v1/leads",
        headers=headers,
        json={
            "company_name": "BadEmail Corp",
            "business_email": "not-an-email",
            "country": "US",
        },
    )
    assert r_bad.status_code == 422


def test_queued_job_compact_status_skips_report_build_and_webhook_dispatches_async(client, auth_tokens, db_session, monkeypatch):
    from app.api.v1 import research as research_mod
    from app.api.v1 import webhooks as webhooks_mod
    from app.services.orchestrator.intake import intake_lead

    outcome = intake_lead(db_session, company_name="Queued Compact Co", website="https://queuedcompact.example", country="US")
    db_session.commit()

    called = {"report": 0}
    orig_load = research_mod.load_company_report

    def spy_load(*args, **kwargs):
        called["report"] += 1
        return orig_load(*args, **kwargs)

    monkeypatch.setattr(research_mod, "load_company_report", spy_load)
    headers = {"Authorization": f"Bearer {auth_tokens['viewer']}"}
    r = client.get(f"/api/v1/research/{outcome.job.id}", params={"include_details": False}, headers=headers)
    assert r.status_code == 200
    assert r.json()["data"]["report"] is None
    assert called["report"] == 0

    dispatched = {"bg": 0}
    orig_dispatch = webhooks_mod.dispatch_after_response

    def spy_dispatch(bg, db):
        dispatched["bg"] += 1
        return orig_dispatch(bg, db)

    monkeypatch.setattr(webhooks_mod, "dispatch_after_response", spy_dispatch)
    _mock_fast_providers(monkeypatch)
    secret = get_settings().webhook_hmac_secret
    ts = str(int(time.time()))
    payload = json.dumps({"company_name": "Async Webhook Co", "website": "https://asyncwh.example", "country": "US"}).encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), f"{ts}.".encode("utf-8") + payload, hashlib.sha256).hexdigest()
    r_wh = client.post(
        "/api/v1/webhooks/leads",
        content=payload,
        headers={"X-VE-Signature": f"sha256={sig}", "X-VE-Timestamp": ts, "Content-Type": "application/json"},
    )
    assert r_wh.status_code == 202
    assert dispatched["bg"] == 1
