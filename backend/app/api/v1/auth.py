from __future__ import annotations

import hmac
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.deps import authenticate_token, enforce_rate_limit, ensure_scope, get_current_user, get_request_id, require_role
from app.core.config import get_settings
from app.core.security import generate_token, hash_token, login_guard, verify_password
from app.db.models import AccessToken, AuditLog, User
from app.db.session import get_db
from app.schemas.auth import (
    AuthConfigResponse,
    LoginRequest,
    LoginResponse,
    TokenCreatedResponse,
    TokenCreateRequest,
    TokenListItem,
    UserInfo,
)
from app.schemas.common import ok_response

router = APIRouter(prefix="/auth", tags=["auth"])


@router.get("/config")
def get_auth_config(request: Request):
    """Public auth capability endpoint; never exposes passwords, hashes, or prod admin credentials."""
    settings = get_settings()
    enabled = settings.demo_login_enabled
    data = AuthConfigResponse(
        demo_mode=enabled,
        demo_username=settings.demo_admin_username if enabled else None,
        app_env=settings.app_env,
    ).model_dump(mode="json")
    return ok_response(data, request_id=get_request_id(request))


@router.post("/login")
def login_user(
    body: LoginRequest,
    request: Request,
    _rl: None = Depends(enforce_rate_limit("auth_login", get_settings().rate_limit_login_per_min)),
    db: Session = Depends(get_db),
):
    """Authenticate a database user (or configured demo admin) with Argon2id verification and issue a PAT session token."""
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

    authenticated = False
    if user is not None and user.is_active and user.password_hash:
        authenticated = verify_password(body.password, user.password_hash)

    if not authenticated and settings.demo_login_enabled:
        user_ok = hmac.compare_digest(identifier, settings.demo_admin_username)
        pass_ok = verify_password(body.password, settings.demo_admin_password_hash)
        if user_ok and pass_ok:
            authenticated = True
            if user is None:
                demo_email = f"{settings.demo_admin_username}@virtualemployee.local"
                user = db.scalar(select(User).where(User.email == demo_email))
                if user is None:
                    user = User(
                        username=settings.demo_admin_username,
                        email=demo_email,
                        full_name="Demo Administrator",
                        password_hash=settings.demo_admin_password_hash,
                        role="admin",
                        is_active=True,
                    )
                    db.add(user)
                    db.flush()
                elif user.role != "admin":
                    user.role = "admin"
                    db.flush()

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
    expires_at = datetime.now(timezone.utc) + timedelta(hours=settings.access_token_default_ttl_hours)
    token_row = AccessToken(
        user_id=user.id,
        name=f"session-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}",
        token_hash=token_hash,
        scopes=["read", "write", "admin", "mcp:read", "mcp:write"] if user.role == "admin" else ["read", "write"],
        expires_at=expires_at,
    )
    db.add(token_row)
    db.flush()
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

    payload = LoginResponse(
        token=raw_token,
        expires_at=expires_at,
        user=UserInfo(
            id=user.id,
            email=user.email,
            full_name=user.full_name,
            role=user.role,
            is_active=user.is_active,
        ),
    ).model_dump(mode="json")
    return ok_response(payload, request_id=req_id)


@router.post("/logout")
def logout_current_session(
    request: Request,
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
    user: User = Depends(authenticate_token),  # any valid token may revoke itself
    db: Session = Depends(get_db),
):
    """Revoke the active bearer/API token for the current session."""
    raw_token: str | None = None
    if authorization and authorization.lower().startswith("bearer "):
        raw_token = authorization[7:].strip()
    elif x_api_key:
        raw_token = x_api_key.strip()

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
    return ok_response({"logged_out": True}, request_id=get_request_id(request))


@router.get("/me")
def get_me(request: Request, user: User = Depends(get_current_user)):
    data = UserInfo(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        is_active=user.is_active,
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
    return ok_response({"revoked": True, "id": str(row.id)}, request_id=get_request_id(request))
