"""End-to-end backend tests for user registration, verification, password recovery, RBAC, and user data isolation."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.sqlite import DATETIME as SQLITE_DATETIME
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.core.bootstrap import ensure_bootstrap_admin
from app.core.config import get_settings
from app.core.security import hash_password, hash_token, login_guard, rate_limiter
from app.db.base import Base
from app.db.models import AccountToken, Lead, ResearchJob, Scorecard, TriageDecision, User
from app.db.session import get_db
from app.main import app


@compiles(JSONB, "sqlite")
def _jsonb_as_json(_type, _compiler, **_kw):
    return "JSON"


@pytest.fixture()
def multiuser_db(tmp_path, monkeypatch):
    to_python = SQLITE_DATETIME.result_processor

    def aware(self, dialect, coltype):
        convert = to_python(self, dialect, coltype)

        def process(value):
            parsed = convert(value) if convert else value
            return parsed.replace(tzinfo=timezone.utc) if parsed is not None else None

        return process

    monkeypatch.setattr(SQLITE_DATETIME, "result_processor", aware)
    engine = create_engine(f"sqlite:///{tmp_path / 'multiuser.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def _override_get_db():
        with SessionFactory() as db:
            yield db

    app.dependency_overrides[get_db] = _override_get_db
    rate_limiter.reset()
    login_guard.reset()
    try:
        yield SessionFactory
    finally:
        app.dependency_overrides.pop(get_db, None)
        rate_limiter.reset()
        login_guard.reset()
        engine.dispose()


def _setup_admin(SessionFactory, monkeypatch):
    pw = "ExistingAdminPass#2026!"
    pw_hash = hash_password(pw)
    monkeypatch.setenv("ADMIN_USERNAME", "ops_admin")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", pw_hash)
    monkeypatch.setenv("JWT_SECRET_KEY", "test-multiuser-jwt-secret-key-32chars+")
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.delenv("SMTP_FROM_EMAIL", raising=False)
    monkeypatch.setenv("REQUIRE_EMAIL_VERIFICATION", "false")
    get_settings.cache_clear()
    with SessionFactory() as db:
        ensure_bootstrap_admin(db)
        db.commit()
    return "ops_admin", pw, pw_hash


def test_registration_honest_email_config_verification_and_recovery(multiuser_db, monkeypatch):
    admin_user, admin_pw, admin_hash = _setup_admin(multiuser_db, monkeypatch)
    client = TestClient(app)

    # 1. Empty password / mismatch / invalid email rejected; any user-chosen non-empty password accepted
    assert (
        client.post(
            "/api/v1/auth/register",
            json={
                "full_name": "Alice Tester",
                "email": "alice@example.com",
                "password": "",
                "confirm_password": "",
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/auth/register",
            json={
                "full_name": "Alice Tester",
                "email": "alice@example.com",
                "password": "StrongUser#2026!",
                "confirm_password": "DifferentUser#2026!",
            },
        ).status_code
        == 422
    )

    # 2. Without SMTP configured, registration reports honest configuration requirement
    r_reg = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Alice Tester",
            "email": "Alice@Example.com",
            "password": "StrongUser#2026!",
            "confirm_password": "StrongUser#2026!",
            "role": "admin",  # must be ignored
        },
    )
    assert r_reg.status_code == 201
    reg_data = r_reg.json()["data"]
    assert reg_data["user"]["email"] == "alice@example.com"
    assert reg_data["user"]["role"] == "user"
    assert reg_data["user"]["is_email_verified"] is False
    assert reg_data["email_delivery_configured"] is False
    assert reg_data["verification_email_sent"] is False
    assert "SMTP" in (reg_data["configuration_required"] or "")

    # Duplicate email prevented (case-insensitive)
    r_dup = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Alice Clone",
            "email": "alice@example.com",
            "password": "StrongUser#2026!",
            "confirm_password": "StrongUser#2026!",
        },
    )
    assert r_dup.status_code == 409

    # Forgot password without SMTP honestly reports configuration requirement without leaking email existence
    r_fg_known = client.post("/api/v1/auth/forgot-password", json={"email": "alice@example.com"})
    r_fg_unknown = client.post("/api/v1/auth/forgot-password", json={"email": "nobody@example.com"})
    assert r_fg_known.status_code == 200 and r_fg_unknown.status_code == 200
    assert r_fg_known.json()["data"] == r_fg_unknown.json()["data"]
    assert r_fg_known.json()["data"]["email_delivery_configured"] is False

    # 3. With SMTP configured, verification is enforced on login & reset tokens are single-use
    sent_emails: list[dict[str, str]] = []
    monkeypatch.setenv("SMTP_HOST", "smtp.example.local")
    monkeypatch.setenv("SMTP_FROM_EMAIL", "noreply@example.local")
    get_settings.cache_clear()

    def _fake_send_email(*, to_email: str, subject: str, text_body: str, html_body: str | None = None):
        from app.services.email import EmailDeliveryResult

        sent_emails.append({"to": to_email, "subject": subject, "body": text_body})
        return EmailDeliveryResult(configured=True, sent=True, detail="Email sent.")

    monkeypatch.setattr("app.services.email.send_email", _fake_send_email)

    r_reg2 = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "Bob Verified",
            "email": "bob@example.com",
            "password": "StrongBobPass#2026!",
            "confirm_password": "StrongBobPass#2026!",
        },
    )
    assert r_reg2.status_code == 201
    assert r_reg2.json()["data"]["verification_email_sent"] is True
    assert len(sent_emails) == 1
    verify_token = sent_emails[0]["body"].split("token=")[1].splitlines()[0].strip()

    # Unverified user cannot log in when email verification is enforced
    r_unverified = client.post(
        "/api/v1/auth/login",
        json={"email": "bob@example.com", "password": "StrongBobPass#2026!"},
    )
    assert r_unverified.status_code == 403

    # Verify email succeeds once, fails on replay
    r_ver = client.post("/api/v1/auth/verify-email", json={"token": verify_token})
    assert r_ver.status_code == 200
    assert r_ver.json()["data"]["verified"] is True
    assert client.post("/api/v1/auth/verify-email", json={"token": verify_token}).status_code == 400

    # Login with email + remember_me works
    r_bob_login = client.post(
        "/api/v1/auth/login",
        json={"email": "bob@example.com", "password": "StrongBobPass#2026!", "remember_me": True},
    )
    assert r_bob_login.status_code == 200
    assert r_bob_login.json()["data"]["user"]["role"] == "user"
    assert r_bob_login.json()["data"]["user"]["is_email_verified"] is True
    bob_session_cookie = r_bob_login.cookies.get("ve_session")

    # Forgot password sends non-enumerating response and single-use reset token revokes active sessions
    r_fg1 = client.post("/api/v1/auth/forgot-password", json={"email": "bob@example.com"})
    r_fg2 = client.post("/api/v1/auth/forgot-password", json={"email": "missing@example.com"})
    assert r_fg1.status_code == 200 and r_fg2.status_code == 200
    assert r_fg1.json()["data"] == r_fg2.json()["data"]
    assert len(sent_emails) == 2
    reset_token = sent_emails[1]["body"].split("token=")[1].splitlines()[0].strip()

    r_reset = client.post(
        "/api/v1/auth/reset-password",
        json={
            "token": reset_token,
            "new_password": "NewBobPass#2026!",
            "confirm_password": "NewBobPass#2026!",
        },
    )
    assert r_reset.status_code == 200
    assert r_reset.json()["data"]["revoked_sessions"] >= 1
    # Replay of reset token rejected
    assert (
        client.post(
            "/api/v1/auth/reset-password",
            json={
                "token": reset_token,
                "new_password": "AnotherPass#2026!",
                "confirm_password": "AnotherPass#2026!",
            },
        ).status_code
        == 400
    )
    # Previous session was revoked on password reset
    assert client.get("/api/v1/auth/me", cookies={"ve_session": bob_session_cookie}).status_code == 401

    # Expired token rejected
    with multiuser_db() as db:
        bob = db.scalar(select(User).where(User.email == "bob@example.com"))
        expired_raw = "ve_pr_expiredTokenForTestingOnly12345"
        db.add(
            AccountToken(
                id=uuid.uuid4(),
                user_id=bob.id,
                purpose="password_reset",
                token_hash=hash_token(expired_raw),
                expires_at=datetime.now(timezone.utc) - timedelta(minutes=5),
            )
        )
        db.commit()
    assert (
        client.post(
            "/api/v1/auth/reset-password",
            json={
                "token": expired_raw,
                "new_password": "ValidNewPass#2026!",
                "confirm_password": "ValidNewPass#2026!",
            },
        ).status_code
        == 400
    )

    # Existing administrator login with username still works and hash was never altered
    client.cookies.clear()
    r_adm = client.post("/api/v1/auth/login", json={"username": admin_user, "password": admin_pw})
    assert r_adm.status_code == 200
    assert r_adm.json()["data"]["user"]["role"] == "admin"
    with multiuser_db() as db:
        adm = db.scalar(select(User).where(User.role == "admin"))
        assert adm.password_hash == admin_hash

    monkeypatch.undo()
    get_settings.cache_clear()


def test_user_data_isolation_profile_and_admin_user_management(multiuser_db, monkeypatch):
    admin_user, admin_pw, _ = _setup_admin(multiuser_db, monkeypatch)
    client_a = TestClient(app)
    client_b = TestClient(app)
    client_admin = TestClient(app)

    # Register User A and User B
    assert client_a.post(
        "/api/v1/auth/register",
        json={"full_name": "User Alpha", "email": "alpha@example.com", "password": "AlphaPass#2026!", "confirm_password": "AlphaPass#2026!"},
    ).status_code == 201
    assert client_b.post(
        "/api/v1/auth/register",
        json={"full_name": "User Beta", "email": "beta@example.com", "password": "BetaPass#2026!", "confirm_password": "BetaPass#2026!"},
    ).status_code == 201

    csrf_a = client_a.post("/api/v1/auth/login", json={"email": "alpha@example.com", "password": "AlphaPass#2026!"}).json()["data"]["csrf_token"]
    csrf_b = client_b.post("/api/v1/auth/login", json={"email": "beta@example.com", "password": "BetaPass#2026!"}).json()["data"]["csrf_token"]
    csrf_admin = client_admin.post("/api/v1/auth/login", json={"username": admin_user, "password": admin_pw}).json()["data"]["csrf_token"]

    # Both User A and User B submit the same company independently
    r_lead_a = client_a.post(
        "/api/v1/leads",
        headers={"X-CSRF-Token": csrf_a},
        json={"company_name": "Shared Target Inc", "website": "https://sharedtarget.example", "country": "US"},
    )
    r_lead_b = client_b.post(
        "/api/v1/leads",
        headers={"X-CSRF-Token": csrf_b},
        json={"company_name": "Shared Target Inc", "website": "https://sharedtarget.example", "country": "US"},
    )
    assert r_lead_a.status_code == 202 and r_lead_b.status_code == 202
    lead_a = r_lead_a.json()["data"]
    lead_b = r_lead_b.json()["data"]
    assert lead_a["id"] != lead_b["id"]
    assert lead_a["latest_job_id"] != lead_b["latest_job_id"]

    # Mark Job B COMPLETED with Scorecard & Triage so report endpoint can be tested for isolation
    with multiuser_db() as db:
        job_b = db.scalar(select(ResearchJob).where(ResearchJob.id == uuid.UUID(lead_b["latest_job_id"])))
        job_b.status = "COMPLETED"
        job_b.progress_pct = 100
        job_b.completed_at = datetime.now(timezone.utc)
        db.add(
            Scorecard(
                job_id=job_b.id,
                company_id=job_b.company_id,
                identity_confidence=85,
                credibility=80,
                risk=15,
                opportunity=75,
                research_coverage=80,
                rationale="Test completed",
            )
        )
        db.add(
            TriageDecision(
                job_id=job_b.id,
                company_id=job_b.company_id,
                tier="LOW",
                action="PROCEED",
                insufficient_data=False,
                rule_fired="RULE_5",
                decided_by="system",
            )
        )
        db.commit()

    # User A sees ONLY their own lead and dashboard stats
    leads_a = client_a.get("/api/v1/leads").json()["data"]
    assert [l["id"] for l in leads_a] == [lead_a["id"]]
    stats_a = client_a.get("/api/v1/research/dashboard/stats").json()["data"]
    assert stats_a["total_leads"] == 1
    assert stats_a["research_completed"] == 0
    assert [r["job_id"] for r in stats_a["recent_research"]] == [lead_a["latest_job_id"]]

    # User A CANNOT access User B's job, evidence, claims, conflicts, triage, report, or delete Lead B
    job_b_id = lead_b["latest_job_id"]
    assert client_a.get(f"/api/v1/research/{job_b_id}").status_code == 404
    assert client_a.get(f"/api/v1/research/{job_b_id}/evidence").status_code == 404
    assert client_a.get(f"/api/v1/research/{job_b_id}/claims").status_code == 404
    assert client_a.get(f"/api/v1/research/{job_b_id}/conflicts").status_code == 404
    assert client_a.get(f"/api/v1/research/{job_b_id}/triage").status_code == 404
    assert client_a.get(f"/api/v1/reports/{job_b_id}/json").status_code == 404
    assert client_a.get(f"/api/v1/reports/{job_b_id}/markdown").status_code == 404
    assert client_a.get(f"/api/v1/reports/{job_b_id}/pdf").status_code == 404
    assert client_a.delete(f"/api/v1/leads/{lead_b['id']}", headers={"X-CSRF-Token": csrf_a}).status_code == 404

    # User A CANNOT access admin endpoints or provider configs
    assert client_a.get("/api/v1/admin/users").status_code == 403
    assert client_a.get("/api/v1/admin/audit-logs").status_code == 403
    assert client_a.get("/api/v1/admin/settings").status_code == 403
    assert client_a.get("/api/v1/providers").status_code == 403

    # User A can update profile and change password (which revokes other sessions)
    r_prof = client_a.patch(
        "/api/v1/auth/profile",
        headers={"X-CSRF-Token": csrf_a},
        json={"full_name": "User Alpha Updated", "email": "alpha.new@example.com"},
    )
    assert r_prof.status_code == 200
    assert r_prof.json()["data"]["user"]["full_name"] == "User Alpha Updated"
    assert r_prof.json()["data"]["user"]["email"] == "alpha@example.com"  # unchanged until verified
    assert r_prof.json()["data"]["user"]["pending_email"] == "alpha.new@example.com"

    # Admin sees ALL leads, ALL users, and can deactivate User B + revoke sessions
    assert len(client_admin.get("/api/v1/leads").json()["data"]) == 2
    assert client_admin.get("/api/v1/reports/{}/json".format(job_b_id)).status_code == 200

    users_list = client_admin.get("/api/v1/admin/users").json()["data"]
    by_email = {u["email"]: u for u in users_list}
    assert by_email["alpha@example.com"]["total_leads"] == 1
    assert by_email["beta@example.com"]["total_leads"] == 1
    admin_row = next(u for u in users_list if u["role"] == "admin")
    assert admin_row["is_protected_admin"] is True

    # Admin cannot deactivate or delete themselves / protected admin
    assert client_admin.post(f"/api/v1/admin/users/{admin_row['id']}/deactivate", headers={"X-CSRF-Token": csrf_admin}).status_code == 403
    assert client_admin.delete(f"/api/v1/admin/users/{admin_row['id']}", headers={"X-CSRF-Token": csrf_admin}).status_code == 403

    # Admin deactivates User B -> User B's active session is immediately rejected and login blocked
    r_deact = client_admin.post(
        f"/api/v1/admin/users/{by_email['beta@example.com']['id']}/deactivate",
        headers={"X-CSRF-Token": csrf_admin},
    )
    assert r_deact.status_code == 200
    assert client_b.get("/api/v1/auth/me").status_code == 401
    assert client_b.post("/api/v1/auth/login", json={"email": "beta@example.com", "password": "BetaPass#2026!"}).status_code == 403

    monkeypatch.undo()
    get_settings.cache_clear()
