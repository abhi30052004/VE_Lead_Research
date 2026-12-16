from __future__ import annotations

import re
import urllib.parse
import uuid
from datetime import datetime, timedelta, timezone
from typing import Callable

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import (
    JWTValidationError,
    decode_access_jwt,
    hash_token,
    rate_limiter,
    role_satisfies,
    scope_satisfies,
    verify_csrf_token,
)
from app.db.models import AccessToken, AuthSession, Lead, ResearchJob, User
from app.db.session import get_db

SESSION_COOKIE_NAME = "ve_session"
REFRESH_COOKIE_NAME = "ve_refresh"

# Writing last_used_at on every request doubled the database trips of each page.
LAST_USED_WRITE_INTERVAL = timedelta(minutes=5)


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def get_request_id(request: Request) -> str:
    return getattr(request.state, "request_id", "-")


def resolve_access_token(db: Session, raw_token: str) -> tuple[AccessToken, User]:
    """Return the live token and its active user, or raise 401. Shared by the HTTP API and stdio MCP."""
    row = db.execute(
        select(AccessToken, User)
        .outerjoin(User, User.id == AccessToken.user_id)
        .where(AccessToken.token_hash == hash_token(raw_token))
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid authentication token")
    token_row, user = row
    if token_row.revoked_at is not None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication token has been revoked")
    if token_row.expires_at is not None and _as_utc(token_row.expires_at) < datetime.now(timezone.utc):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication token has expired")
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User account inactive")
    return token_row, user


def resolve_jwt_session(db: Session, raw_jwt: str) -> tuple[AuthSession, User, dict]:
    """Verify an HS256 JWT access token and confirm its backing AuthSession is active and unrevoked."""
    try:
        claims = decode_access_jwt(raw_jwt)
    except JWTValidationError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc

    try:
        session_id = uuid.UUID(str(claims["sid"]))
        user_id = uuid.UUID(str(claims["sub"]))
    except (ValueError, KeyError) as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid access token claims") from exc

    row = db.execute(
        select(AuthSession, User)
        .join(User, User.id == AuthSession.user_id)
        .where(AuthSession.id == session_id, AuthSession.user_id == user_id)
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid session")
    session_row, user = row
    if session_row.revoked_at is not None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session has been revoked")
    if _as_utc(session_row.expires_at) <= datetime.now(timezone.utc):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session has expired")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User account inactive")
    if claims.get("role") != user.role:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session role mismatch")
    return session_row, user, claims


def ensure_scope(scopes: list[str] | None, required: str) -> None:
    if not scope_satisfies(scopes, required):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"Token lacks required scope '{required}'")


def _origin_is_trusted(origin: str, req_host: str) -> bool:
    cleaned = origin.strip().rstrip("/")
    if not cleaned:
        return True
    settings = get_settings()
    if cleaned in settings.cors_origins_list:
        return True
    regex = settings.cors_origin_regex.strip()
    if regex and re.fullmatch(regex, cleaned):
        return True
    origin_host = (urllib.parse.urlparse(cleaned).netloc or "").lower()
    return bool(req_host and origin_host == req_host)


def is_origin_allowed(request: Request) -> bool:
    """Validate Origin (or Referer when Origin is absent) against CORS allowlist and request Host."""
    req_host = (request.headers.get("host") or "").strip().lower()
    origin = (request.headers.get("origin") or "").strip()
    if origin:
        return _origin_is_trusted(origin, req_host)
    referer = (request.headers.get("referer") or "").strip()
    if referer:
        parsed = urllib.parse.urlparse(referer)
        if parsed.scheme and parsed.netloc:
            return _origin_is_trusted(f"{parsed.scheme}://{parsed.netloc}", req_host)
    sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if sec_fetch_site == "cross-site":
        return False
    return True


def _is_origin_allowed(request: Request) -> bool:
    return is_origin_allowed(request)


def extract_request_token(
    request: Request,
    authorization: str | None = None,
    x_api_key: str | None = None,
) -> tuple[str | None, bool]:
    """Return (raw_token, authenticated_via_cookie)."""
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip(), False
    if x_api_key:
        return x_api_key.strip(), False
    cookie_token = request.cookies.get(SESSION_COOKIE_NAME)
    if cookie_token:
        return cookie_token.strip(), True
    return None, False


def is_jwt_format(raw_token: str) -> bool:
    return bool(raw_token) and not raw_token.startswith("ve_pat_") and raw_token.count(".") == 2


def authenticate_token(
    request: Request,
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> User:
    raw_token, via_cookie = extract_request_token(request, authorization=authorization, x_api_key=x_api_key)
    if not raw_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing authentication token")

    now = datetime.now(timezone.utc)
    if is_jwt_format(raw_token):
        session_row, user, claims = resolve_jwt_session(db, raw_token)
        if via_cookie and request.method not in ("GET", "HEAD", "OPTIONS"):
            if not is_origin_allowed(request):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Cross-origin request rejected")
            csrf_header = request.headers.get("X-CSRF-Token")
            if not verify_csrf_token(session_row.csrf_secret, str(session_row.id), csrf_header):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid or missing CSRF token")

        write_last_used = (
            session_row.last_used_at is None or now - _as_utc(session_row.last_used_at) > LAST_USED_WRITE_INTERVAL
        )
        if write_last_used:
            session_row.last_used_at = now
        if write_last_used or request.method in ("GET", "HEAD"):
            db.commit()

        request.state.auth_user_id = str(user.id)
        request.state.auth_session_id = str(session_row.id)
        request.state.auth_csrf_secret = session_row.csrf_secret
        request.state.auth_token_id = None
        request.state.auth_token_hash = None
        request.state.auth_via_cookie = via_cookie
        request.state.auth_scopes = list(claims.get("scopes") or session_row.scopes or [])
        return user

    token_row, user = resolve_access_token(db, raw_token)
    if via_cookie and request.method not in ("GET", "HEAD", "OPTIONS"):
        if not is_origin_allowed(request):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Cross-origin request rejected")
        csrf_header = request.headers.get("X-CSRF-Token")
        if not verify_csrf_token(token_row.token_hash, str(token_row.id), csrf_header):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid or missing CSRF token")

    write_last_used = token_row.last_used_at is None or now - _as_utc(token_row.last_used_at) > LAST_USED_WRITE_INTERVAL
    if write_last_used:
        token_row.last_used_at = now
    # On GET this also hands the connection back at no cost, so a long progress stream does not hold one.
    if write_last_used or request.method in ("GET", "HEAD"):
        db.commit()
    request.state.auth_user_id = str(user.id)
    request.state.auth_session_id = None
    request.state.auth_csrf_secret = None
    request.state.auth_token_id = str(token_row.id)
    request.state.auth_token_hash = token_row.token_hash
    request.state.auth_via_cookie = via_cookie
    request.state.auth_scopes = list(token_row.scopes or [])
    return user


def get_current_user(request: Request, user: User = Depends(authenticate_token)) -> User:
    """Authenticated user whose token may read (GET/HEAD) or write (everything else) the REST API."""
    ensure_scope(request.state.auth_scopes, "read" if request.method in ("GET", "HEAD", "OPTIONS") else "write")
    return user


def require_role(required_role: str) -> Callable[..., User]:
    def _dep(request: Request, user: User = Depends(get_current_user)) -> User:
        if not role_satisfies(user.role, required_role):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{user.role}' lacks required permission '{required_role}'",
            )
        if required_role == "admin":
            ensure_scope(request.state.auth_scopes, "admin")
        return user

    return _dep


def can_access_all_records(user: User) -> bool:
    """Administrators (and manager role tokens) can view all records; standard users see only their own."""
    return user.role in ("admin", "manager")


def get_authorized_lead(db: Session, lead_id: uuid.UUID, user: User) -> Lead:
    lead = db.scalar(select(Lead).where(Lead.id == lead_id))
    if lead is None or (not can_access_all_records(user) and lead.created_by_user_id != user.id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Lead not found")
    return lead


def get_authorized_job(db: Session, job_id: uuid.UUID, user: User, *, for_update: bool = False) -> ResearchJob:
    stmt = select(ResearchJob).where(ResearchJob.id == job_id)
    if for_update:
        stmt = stmt.with_for_update()
    job = db.scalar(stmt)
    if job is None or (not can_access_all_records(user) and job.created_by_user_id != user.id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Research job not found")
    return job


def enforce_rate_limit(bucket: str, limit_per_min: int) -> Callable[..., None]:
    def _dep(request: Request) -> None:
        actor = getattr(request.state, "auth_user_id", None) or (request.client.host if request.client else "unknown")
        allowed, _ = rate_limiter.allow(f"{bucket}:{actor}", limit_per_min)
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Rate limit exceeded for {bucket}",
            )

    return _dep
