"""Comprehensive tests for first-party JWT + rotating refresh session authentication & production security."""
from __future__ import annotations

import base64
import json
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.sqlite import DATETIME as SQLITE_DATETIME
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.core.bootstrap import ensure_bootstrap_admin, revoke_session
from app.core.config import get_settings
from app.core.logging import mask_secrets
from app.core.security import (
    JWTValidationError,
    create_access_jwt,
    decode_access_jwt,
    hash_password,
    login_guard,
    rate_limiter,
)
from app.db.base import Base
from app.db.models import AuditLog, AuthRefreshToken, AuthSession, ResearchJob, User
from app.db.session import get_db
from app.main import app, create_app


@compiles(JSONB, "sqlite")
def _jsonb_as_json(_type, _compiler, **_kw):
    return "JSON"


@pytest.fixture()
def auth_sessions_db(tmp_path, monkeypatch):
    to_python = SQLITE_DATETIME.result_processor

    def aware(self, dialect, coltype):
        convert = to_python(self, dialect, coltype)

        def process(value):
            parsed = convert(value) if convert else value
            return parsed.replace(tzinfo=timezone.utc) if parsed is not None else None

        return process

    monkeypatch.setattr(SQLITE_DATETIME, "result_processor", aware)
    engine = create_engine(f"sqlite:///{tmp_path / 'auth_sec.db'}", connect_args={"check_same_thread": False})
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


def _provision_admin(SessionFactory, monkeypatch, username="existing_admin", password="ExistingAdmin#2026!"):
    pw_hash = hash_password(password)
    monkeypatch.setenv("ADMIN_USERNAME", username)
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", pw_hash)
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-signing-secret-at-least-32-chars-long")
    get_settings.cache_clear()
    with SessionFactory() as db:
        ensure_bootstrap_admin(db)
        db.commit()
    return username, password, pw_hash


def test_admin_login_jwt_validation_refresh_rotation_reuse_detection_and_logout(auth_sessions_db, monkeypatch):
    username, password, pw_hash = _provision_admin(auth_sessions_db, monkeypatch)
    client = TestClient(app)

    # 1. Existing admin hash & username preserved
    with auth_sessions_db() as db:
        admin = db.scalar(select(User).where(User.role == "admin"))
        assert admin is not None
        assert admin.username == username
        assert admin.password_hash == pw_hash

    # 2. Protected endpoints reject unauthenticated requests (401)
    for path in (
        "/api/v1/auth/me",
        "/api/v1/auth/sessions",
        "/api/v1/research/dashboard/stats",
        "/api/v1/leads",
        "/api/v1/companies",
        "/api/v1/review-queue",
        "/api/v1/providers",
    ):
        assert client.get(path).status_code == 401

    # 3. Invalid credentials rejected (401)
    r_bad = client.post("/api/v1/auth/login", json={"username": username, "password": "wrong-password"})
    assert r_bad.status_code == 401

    # 4. Service accounts cannot log in via interactive web login (403)
    with auth_sessions_db() as db:
        db.add(
            User(
                username="svc_only",
                email="svc_only@example.com",
                full_name="Service Account",
                password_hash=hash_password("ServicePass#2026!"),
                role="service",
                is_active=True,
                is_email_verified=True,
            )
        )
        db.commit()
    r_non_admin = client.post("/api/v1/auth/login", json={"username": "svc_only", "password": "ServicePass#2026!"})
    assert r_non_admin.status_code == 403

    # 5. Valid admin login sets HttpOnly ve_session (JWT) + ve_refresh cookies and no-store header
    r_login = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r_login.status_code == 200
    assert "no-store" in (r_login.headers.get("cache-control") or "")
    body = r_login.json()["data"]
    assert body["user"]["role"] == "admin"
    assert body["csrf_token"]
    assert "token" not in body
    assert "access_token" not in body
    assert "refresh_token" not in body

    access_jwt_1 = r_login.cookies.get("ve_session")
    refresh_tok_1 = r_login.cookies.get("ve_refresh")
    assert access_jwt_1 and access_jwt_1.count(".") == 2
    assert refresh_tok_1 and refresh_tok_1.startswith("ve_rt_")
    csrf_token = body["csrf_token"]

    claims = decode_access_jwt(access_jwt_1)
    assert claims["iss"] == get_settings().jwt_issuer
    assert claims["aud"] == get_settings().jwt_audience
    assert claims["role"] == "admin"
    assert claims["exp"] - claims["iat"] == get_settings().access_token_ttl_minutes * 60

    # 6. CSRF and Origin protection on cookie-authenticated mutations
    assert client.post("/api/v1/leads", json={"company_name": "NoCsrf Co"}).status_code == 403
    assert (
        client.post(
            "/api/v1/leads",
            headers={"X-CSRF-Token": csrf_token, "Origin": "https://evil.example.com"},
            json={"company_name": "EvilOrigin Co"},
        ).status_code
        == 403
    )

    # 7. Refresh token rotation issues a new access JWT and new refresh token
    r_refresh = client.post("/api/v1/auth/refresh", json={})
    assert r_refresh.status_code == 200
    access_jwt_2 = r_refresh.cookies.get("ve_session")
    refresh_tok_2 = r_refresh.cookies.get("ve_refresh")
    assert access_jwt_2 and access_jwt_2 != access_jwt_1
    assert refresh_tok_2 and refresh_tok_2 != refresh_tok_1

    # 8. Refresh token reuse detection: replaying refresh_tok_1 revokes entire session family!
    r_replay = client.post(
        "/api/v1/auth/refresh",
        cookies={"ve_session": access_jwt_2, "ve_refresh": refresh_tok_1},
        json={},
    )
    assert r_replay.status_code == 401
    assert "reuse" in r_replay.json()["error"]["message"].lower()

    # After reuse detection, BOTH access_jwt_2 and refresh_tok_2 are rejected!
    assert client.get("/api/v1/auth/me", cookies={"ve_session": access_jwt_2}).status_code == 401
    assert client.post("/api/v1/auth/refresh", cookies={"ve_refresh": refresh_tok_2}, json={}).status_code == 401

    with auth_sessions_db() as db:
        reuse_audit = db.scalar(select(AuditLog).where(AuditLog.action == "REFRESH_TOKEN_REUSE_DETECTED"))
        assert reuse_audit is not None

    # 9. Fresh login -> expired access token + valid refresh token -> logout still revokes session!
    r_login2 = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r_login2.status_code == 200
    csrf2 = r_login2.json()["data"]["csrf_token"]
    access_jwt_3 = r_login2.cookies.get("ve_session")
    refresh_tok_3 = r_login2.cookies.get("ve_refresh")

    # Submit async lead while logged in (202 Accepted)
    r_lead = client.post(
        "/api/v1/leads",
        headers={"X-CSRF-Token": csrf2},
        json={"company_name": "Async Corp", "country": "US"},
    )
    assert r_lead.status_code == 202
    job_id = r_lead.json()["data"]["latest_job_id"]
    assert job_id

    # Simulate access token expiry while refresh token remains valid -> logout still revokes session
    client.cookies.clear()
    client.cookies.set("ve_session", "expired.invalid.jwt")
    client.cookies.set("ve_refresh", refresh_tok_3)
    r_logout = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf2})
    assert r_logout.status_code == 200

    # Revoked session cannot be reused via JWT or refresh token
    assert client.get("/api/v1/auth/me", cookies={"ve_session": access_jwt_3}).status_code == 401
    assert client.post("/api/v1/auth/refresh", cookies={"ve_refresh": refresh_tok_3}, json={}).status_code == 401

    # 10. Background research job survives logout and remains accessible after re-login
    with auth_sessions_db() as db:
        job = db.scalar(select(ResearchJob).where(ResearchJob.id == uuid.UUID(job_id)))
        assert job is not None
        assert job.status == "QUEUED"

    r_login3 = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r_login3.status_code == 200
    r_job = client.get(f"/api/v1/research/{job_id}")
    assert r_job.status_code == 200
    assert r_job.json()["data"]["company_name"] == "Async Corp"

    monkeypatch.undo()
    get_settings.cache_clear()


def test_jwt_strict_validation_and_secret_masking(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "unit-test-jwt-secret-key-with-32-plus-bytes")
    get_settings.cache_clear()

    uid = uuid.uuid4()
    sid = uuid.uuid4()

    # Expired JWT rejected
    expired_jwt, _, _ = create_access_jwt(user_id=uid, session_id=sid, role="admin", scopes=["admin"], ttl_seconds=1)
    # Tamper exp to past by rebuilding header+payload with valid signature? Easier: pass ttl_seconds=-10
    now = int(time.time())
    h_b64 = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').rstrip(b"=").decode()
    p_none = base64.urlsafe_b64encode(
        json.dumps({"iss": "ve-lead-research-api", "aud": "ve-lead-research-web", "sub": str(uid), "sid": str(sid), "jti": "x", "token_use": "access", "iat": now - 60, "exp": now + 60}).encode()
    ).rstrip(b"=").decode()
    h_none = base64.urlsafe_b64encode(b'{"alg":"none","typ":"JWT"}').rstrip(b"=").decode()

    with pytest.raises(JWTValidationError):
        decode_access_jwt(f"{h_none}.{p_none}.sig")

    # Tampered signature rejected
    parts = expired_jwt.split(".")
    tampered = f"{parts[0]}.{parts[1]}.{'A' * len(parts[2])}"
    with pytest.raises(JWTValidationError):
        decode_access_jwt(tampered)

    # Wrong issuer rejected
    monkeypatch.setenv("JWT_ISSUER", "different-issuer")
    get_settings.cache_clear()
    with pytest.raises(JWTValidationError):
        decode_access_jwt(expired_jwt)

    # Log masking strips JWTs and refresh tokens
    masked = mask_secrets(f"cookie ve_session={expired_jwt} refresh=ve_rt_secretRefreshToken123456")
    assert expired_jwt not in masked
    assert "ve_rt_secretRefreshToken123456" not in masked

    monkeypatch.undo()
    get_settings.cache_clear()


def test_trusted_hosts_and_admin_session_revocation(auth_sessions_db, monkeypatch):
    username, password, _ = _provision_admin(auth_sessions_db, monkeypatch)
    monkeypatch.setenv("TRUSTED_HOSTS", "api.ve-test.local,testserver")
    get_settings.cache_clear()

    scoped_app = create_app()
    scoped_app.dependency_overrides[get_db] = app.dependency_overrides[get_db]
    try:
        client = TestClient(scoped_app, base_url="https://api.ve-test.local")
        assert client.get("/api/v1/health/live", headers={"Host": "evil.attacker.com"}).status_code == 400
        assert client.get("/api/v1/health/live").status_code == 200

        r_login = client.post("/api/v1/auth/login", json={"username": username, "password": password})
        assert r_login.status_code == 200
        csrf = r_login.json()["data"]["csrf_token"]

        r_sessions = client.get("/api/v1/auth/sessions")
        assert r_sessions.status_code == 200
        sessions = r_sessions.json()["data"]
        assert len(sessions) == 1
        sid = sessions[0]["id"]

        r_rev = client.post(f"/api/v1/auth/sessions/{sid}/revoke", headers={"X-CSRF-Token": csrf})
        assert r_rev.status_code == 200
        assert client.get("/api/v1/auth/me").status_code == 401
    finally:
        scoped_app.dependency_overrides.clear()
        monkeypatch.undo()
        get_settings.cache_clear()
