from __future__ import annotations

import urllib.parse
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.deps import (
    SESSION_COOKIE_NAME,
    authenticate_token,
    enforce_rate_limit,
    ensure_scope,
    extract_request_token,
    get_current_user,
    get_request_id,
    require_role,
)
from app.core.bootstrap import revoke_user_sessions
from app.core.config import get_settings
from app.core.security import (
    DUMMY_PASSWORD_HASH,
    compute_csrf_token,
    generate_token,
    hash_password,
    hash_token,
    login_guard,
    verify_password,
)
from app.db.models import AccessToken, AuditLog, User
from app.db.session import get_db
from app.schemas.auth import (
    LoginRequest,
    LoginResponse,
    PasswordRotateRequest,
    TokenCreatedResponse,
    TokenCreateRequest,
    TokenListItem,
    UserInfo,
)
from app.schemas.common import ok_response

router = APIRouter(prefix="/auth", tags=["auth"])


def _cookie_security_params(request: Request) -> tuple[bool, str]:
    settings = get_settings()
    forwarded_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    is_https = settings.app_env == "production" or request.url.scheme == "https" or forwarded_proto == "https"
    origin = (request.headers.get("origin") or "").strip()
    req_host = (request.headers.get("host") or "").strip().lower()
    origin_host = (urllib.parse.urlparse(origin).netloc or "").lower() if origin else ""
    is_cross_origin = bool(origin_host and req_host and origin_host != req_host)
    samesite = "none" if (is_https and is_cross_origin) else "lax"
    return is_https, samesite


def _set_session_cookie(response: Response, request: Request, raw_token: str, max_age_seconds: int) -> None:
    is_https, samesite = _cookie_security_params(request)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=raw_token,
        max_age=max_age_seconds,
        httponly=True,
        secure=is_https,
        samesite=samesite,
        path="/",
    )


def _clear_session_cookie(response: Response, request: Request) -> None:
    is_https, samesite = _cookie_security_params(request)
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        secure=is_https,
        httponly=True,
        samesite=samesite,
    )


@router.post("/login")
def login_user(
    body: LoginRequest,
    request: Request,
    response: Response,
    _rl: None = Depends(enforce_rate_limit("auth_login", get_settings().rate_limit_login_per_min)),
    db: Session = Depends(get_db),
):
    """Authenticate a database user with Argon2id verification and issue an HttpOnly session cookie."""
    settings = get_settings()
    req_id = get_request_id(request)
    identifier = body.username.strip()
    forwarded_for = request.headers.get("x-forwarded-for", "")
    client_ip = forwarded_for.split(",")[0].strip() if forwarded_for else (request.client.host if request.client else "unknown")
    guard_key = f"{client_ip}:{identifier.lower()}"

    if login_guard.is_locked(guard_key):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Please try again later.",
        )

    user = db.scalar(select(User).where(User.username == identifier))
    if user is None:
        user = db.scalar(select(User).where(User.email == identifier))

    if user is not None and user.is_active and user.password_hash:
        authenticated = verify_password(body.password, user.password_hash)
    else:
        # Equalize response timing so valid usernames cannot be enumerated.
        verify_password(body.password, DUMMY_PASSWORD_HASH)
        authenticated = False

    if not authenticated or user is None or not user.is_active:
        login_guard.record_failure(guard_key)
        db.add(
            AuditLog(
                user_id=user.id if user is not None else None,
                actor=identifier[:120],
                action="LOGIN_FAILED",
                target_type="auth",
                target_id=identifier[:120],
                detail={"client_ip": client_ip},
                request_id=req_id,
            )
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
        )

    login_guard.clear(guard_key)

    raw_token, token_hash = generate_token()
    ttl_hours = settings.session_ttl_hours
    expires_at = datetime.now(timezone.utc) + timedelta(hours=ttl_hours)
    token_row = AccessToken(
        id=uuid.uuid4(),
        user_id=user.id,
        name=f"session-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}",
        token_hash=token_hash,
        scopes=["read", "write", "admin", "mcp:read", "mcp:write"] if user.role == "admin" else ["read", "write"],
        expires_at=expires_at,
    )
    db.add(token_row)
    db.add(
        AuditLog(
            user_id=user.id,
            actor=user.email,
            action="LOGIN_SUCCESS",
            target_type="access_token",
            target_id=str(token_row.id),
            detail={"client_ip": client_ip},
            request_id=req_id,
        )
    )
    db.commit()

    csrf_token = compute_csrf_token(token_row.token_hash, str(token_row.id))
    _set_session_cookie(response, request, raw_token, max_age_seconds=ttl_hours * 3600)

    payload = LoginResponse(
        expires_at=expires_at,
        csrf_token=csrf_token,
        user=UserInfo(
            id=user.id,
            email=user.email,
            full_name=user.full_name,
            role=user.role,
            is_active=user.is_active,
            csrf_token=csrf_token,
        ),
    ).model_dump(mode="json")
    return ok_response(payload, request_id=req_id)


@router.post("/logout")
def logout_current_session(
    request: Request,
    response: Response,
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
    user: User = Depends(authenticate_token),  # any valid session/token may revoke itself
    db: Session = Depends(get_db),
):
    """Revoke the active session cookie or bearer/API token and clear the session cookie."""
    raw_token, _ = extract_request_token(request, authorization=authorization, x_api_key=x_api_key)
    if raw_token:
        row = db.scalar(select(AccessToken).where(AccessToken.token_hash == hash_token(raw_token)))
        if row is not None and row.revoked_at is None:
            row.revoked_at = datetime.now(timezone.utc)
            db.add(
                AuditLog(
                    user_id=user.id,
                    actor=user.email,
                    action="LOGOUT",
                    target_type="access_token",
                    target_id=str(row.id),
                    detail={},
                    request_id=get_request_id(request),
                )
            )
            db.commit()
    _clear_session_cookie(response, request)
    return ok_response({"logged_out": True}, request_id=get_request_id(request))


@router.post("/rotate-password")
def rotate_own_password(
    body: PasswordRotateRequest,
    request: Request,
    user: User = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    """Verify current password, rotate to a new Argon2id hash, and revoke other active sessions."""
    if not user.password_hash or not verify_password(body.current_password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Current password is invalid.")

    user.password_hash = hash_password(body.new_password)
    current_token_id = uuid.UUID(request.state.auth_token_id) if getattr(request.state, "auth_token_id", None) else None
    revoked = revoke_user_sessions(db, user.id, keep_token_id=current_token_id, include_bootstrap=False)
    db.add(
        AuditLog(
            user_id=user.id,
            actor=user.email,
            action="ADMIN_CREDENTIALS_ROTATED",
            target_type="user",
            target_id=str(user.id),
            detail={"revoked_sessions": revoked},
            request_id=get_request_id(request),
        )
    )
    db.commit()
    return ok_response({"rotated": True, "revoked_sessions": revoked}, request_id=get_request_id(request))


@router.get("/me")
def get_me(request: Request, user: User = Depends(get_current_user)):
    token_hash = getattr(request.state, "auth_token_hash", None)
    token_id = getattr(request.state, "auth_token_id", None)
    csrf_token = compute_csrf_token(token_hash, token_id) if token_hash and token_id else None
    data = UserInfo(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        is_active=user.is_active,
        csrf_token=csrf_token,
    ).model_dump(mode="json")
    return ok_response(data, request_id=get_request_id(request))


@router.get("/tokens")
def list_tokens(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rows = list(
        db.scalars(
            select(AccessToken)
            .where(AccessToken.user_id == user.id)
            .order_by(AccessToken.created_at.desc())
        ).all()
    )
    items = [
        TokenListItem(
            id=r.id,
            name=r.name,
            scopes=r.scopes,
            expires_at=r.expires_at,
            revoked_at=r.revoked_at,
            last_used_at=r.last_used_at,
            created_at=r.created_at,
        ).model_dump(mode="json")
        for r in rows
    ]
    return ok_response(items, request_id=get_request_id(request))


@router.post("/tokens", status_code=status.HTTP_201_CREATED)
def create_token(
    body: TokenCreateRequest,
    request: Request,
    user: User = Depends(require_role("analyst")),
    db: Session = Depends(get_db),
):
    if "admin" in body.scopes:
        if user.role != "admin":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only an admin can create a token with the 'admin' scope")
        ensure_scope(request.state.auth_scopes, "admin")
    raw_token, token_hash = generate_token()
    expires_at = datetime.now(timezone.utc) + timedelta(hours=body.expires_in_hours or 720)
    row = AccessToken(
        user_id=user.id,
        name=body.name,
        token_hash=token_hash,
        scopes=body.scopes,
        expires_at=expires_at,
    )
    db.add(row)
    db.flush()
    db.add(
        AuditLog(
            user_id=user.id,
            actor=user.email,
            action="TOKEN_CREATED",
            target_type="access_token",
            target_id=str(row.id),
            detail={"name": body.name, "scopes": body.scopes},
            request_id=get_request_id(request),
        )
    )
    db.commit()
    payload = TokenCreatedResponse(
        token=raw_token,
        token_info=TokenListItem(
            id=row.id,
            name=row.name,
            scopes=row.scopes,
            expires_at=row.expires_at,
            revoked_at=row.revoked_at,
            last_used_at=row.last_used_at,
            created_at=row.created_at,
        ),
    ).model_dump(mode="json")
    return ok_response(payload, request_id=get_request_id(request))


@router.post("/tokens/{token_id}/revoke")
def revoke_token(
    token_id: uuid.UUID,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    row = db.scalar(select(AccessToken).where(AccessToken.id == token_id))
    if row is None or (row.user_id != user.id and user.role != "admin"):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Token not found")
    if row.user_id != user.id:
        ensure_scope(request.state.auth_scopes, "admin")
    row.revoked_at = datetime.now(timezone.utc)
    db.add(
        AuditLog(
            user_id=user.id,
            actor=user.email,
            action="TOKEN_REVOKED",
            target_type="access_token",
            target_id=str(row.id),
            detail={},
            request_id=get_request_id(request),
        )
    )
    db.commit()
    return ok_response({"revoked": True, "token_id": str(token_id)}, request_id=get_request_id(request))
