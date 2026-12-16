from __future__ import annotations

import secrets
import urllib.parse
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.api.v1.deps import (
    REFRESH_COOKIE_NAME,
    SESSION_COOKIE_NAME,
    _as_utc,
    enforce_rate_limit,
    ensure_scope,
    extract_request_token,
    get_current_user,
    get_request_id,
    is_jwt_format,
    is_origin_allowed,
    require_role,
    resolve_access_token,
    resolve_jwt_session,
)
from app.core.bootstrap import revoke_session, revoke_user_sessions
from app.core.config import get_settings
from app.core.security import (
    DUMMY_PASSWORD_HASH,
    compute_csrf_token,
    create_access_jwt,
    generate_token,
    hash_password,
    hash_token,
    login_guard,
    verify_csrf_token,
    verify_password,
)
from app.db.models import AccessToken, AccountToken, AuditLog, AuthRefreshToken, AuthSession, User
from app.db.session import get_db
from app.schemas.auth import (
    ChangePasswordRequest,
    ForgotPasswordRequest,
    LoginRequest,
    LoginResponse,
    PasswordRotateRequest,
    ProfileUpdateRequest,
    RegisterRequest,
    ResendVerificationRequest,
    ResetPasswordRequest,
    SessionListItem,
    TokenCreatedResponse,
    TokenCreateRequest,
    TokenListItem,
    UserInfo,
    VerifyEmailRequest,
)
from app.schemas.common import error_response, ok_response
from app.services.email import send_password_reset_email, send_verification_email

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


def _refresh_cookie_path() -> str:
    prefix = get_settings().api_v1_prefix.rstrip("/")
    return f"{prefix}/auth"


def _set_auth_cookies(
    response: Response,
    request: Request,
    *,
    access_jwt: str,
    access_max_age: int,
    refresh_token: str,
    refresh_max_age: int | None,
) -> None:
    is_https, samesite = _cookie_security_params(request)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=access_jwt,
        max_age=max(1, access_max_age),
        httponly=True,
        secure=is_https,
        samesite=samesite,
        path="/",
    )
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=refresh_token,
        max_age=max(1, refresh_max_age) if refresh_max_age is not None else None,
        httponly=True,
        secure=is_https,
        samesite=samesite,
        path=_refresh_cookie_path(),
    )


def _clear_auth_cookies(response: Response, request: Request) -> None:
    is_https, samesite = _cookie_security_params(request)
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        secure=is_https,
        httponly=True,
        samesite=samesite,
    )
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        path=_refresh_cookie_path(),
        secure=is_https,
        httponly=True,
        samesite=samesite,
    )


def _client_ip(request: Request) -> str:
    forwarded_for = request.headers.get("x-forwarded-for", "")
    return forwarded_for.split(",")[0].strip() if forwarded_for else (request.client.host if request.client else "unknown")


def _validate_refresh_request_origin(request: Request) -> None:
    if not is_origin_allowed(request):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Cross-origin refresh request rejected")
    content_type = (request.headers.get("content-type") or "").lower()
    if any(ct in content_type for ct in ("application/x-www-form-urlencoded", "multipart/form-data", "text/plain")):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Unsupported refresh content type")
    if (request.headers.get("sec-fetch-mode") or "").strip().lower() == "navigate":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Navigation refresh request rejected")


def _user_info(user: User, *, csrf_token: str | None = None) -> UserInfo:
    return UserInfo(
        id=user.id,
        username=user.username,
        email=user.email,
        pending_email=user.pending_email,
        full_name=user.full_name,
        role=user.role,
        is_active=user.is_active,
        is_email_verified=bool(user.is_email_verified),
        created_at=user.created_at,
        last_login_at=user.last_login_at,
        csrf_token=csrf_token,
    )


def _issue_account_token(
    db: Session,
    *,
    user_id: uuid.UUID,
    purpose: str,
    prefix: str,
    ttl: timedelta,
    target_email: str | None = None,
) -> str:
    now = datetime.now(timezone.utc)
    db.execute(
        update(AccountToken)
        .where(AccountToken.user_id == user_id, AccountToken.purpose == purpose, AccountToken.used_at.is_(None))
        .values(used_at=now)
    )
    raw, token_hash = generate_token(prefix=prefix)
    db.add(
        AccountToken(
            id=uuid.uuid4(),
            user_id=user_id,
            purpose=purpose,
            token_hash=token_hash,
            target_email=target_email,
            expires_at=now + ttl,
        )
    )
    db.flush()
    return raw


def _scopes_for_role(role: str) -> list[str]:
    if role == "admin":
        return ["read", "write", "admin", "mcp:read", "mcp:write"]
    if role == "viewer":
        return ["read"]
    return ["read", "write"]


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register_user(
    body: RegisterRequest,
    request: Request,
    _rl: None = Depends(enforce_rate_limit("auth_register", get_settings().rate_limit_register_per_min)),
    db: Session = Depends(get_db),
):
    """Public registration endpoint: always creates an account with the standard 'user' role."""
    settings = get_settings()
    req_id = get_request_id(request)
    email = body.email
    existing = db.scalar(
        select(User).where((func.lower(User.email) == email) | (func.lower(User.username) == email))
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email address already exists.",
        )

    user = User(
        id=uuid.uuid4(),
        username=None,
        email=email,
        full_name=body.full_name,
        password_hash=hash_password(body.password),
        role="user",
        is_active=True,
        is_email_verified=False,
    )
    db.add(user)
    db.flush()

    raw_verify_token = _issue_account_token(
        db,
        user_id=user.id,
        purpose="email_verification",
        prefix="ve_ev_",
        ttl=timedelta(hours=settings.email_verification_ttl_hours),
        target_email=email,
    )
    db.add(
        AuditLog(
            user_id=user.id,
            actor=email,
            action="USER_REGISTERED",
            target_type="user",
            target_id=str(user.id),
            detail={"client_ip": _client_ip(request), "role": "user"},
            request_id=req_id,
        )
    )
    db.commit()

    delivery = send_verification_email(to_email=email, full_name=user.full_name, token=raw_verify_token)
    if not delivery.configured:
        message = "Account created successfully. You can sign in now."
    elif not delivery.sent:
        message = f"Account created, but verification email delivery failed: {delivery.detail}"
    else:
        message = "Account created. Please check your email to verify your address before signing in."

    return ok_response(
        {
            "user": _user_info(user).model_dump(mode="json"),
            "email_delivery_configured": delivery.configured,
            "verification_email_sent": delivery.sent,
            "configuration_required": None if delivery.configured else delivery.detail,
            "message": message,
        },
        request_id=req_id,
    )


@router.post("/verify-email")
def verify_email(
    body: VerifyEmailRequest,
    request: Request,
    db: Session = Depends(get_db),
):
    """Consume a single-use expiring verification token for registration or email change."""
    req_id = get_request_id(request)
    now = datetime.now(timezone.utc)
    tok = db.scalar(
        select(AccountToken)
        .where(
            AccountToken.token_hash == hash_token(body.token.strip()),
            AccountToken.purpose.in_(["email_verification", "email_change"]),
        )
        .with_for_update()
    )
    if tok is None or tok.used_at is not None or _as_utc(tok.expires_at) <= now:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Verification token is invalid, already used, or has expired.",
        )

    user = db.scalar(select(User).where(User.id == tok.user_id).with_for_update())
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="User account is unavailable.")

    if tok.purpose == "email_change":
        target = (tok.target_email or "").strip().lower()
        if not target:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing target email.")
        conflict = db.scalar(select(User).where(func.lower(User.email) == target, User.id != user.id))
        if conflict is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This email address is already in use.")
        user.email = target
        user.pending_email = None

    tok.used_at = now
    user.is_email_verified = True
    user.email_verified_at = now
    db.add(
        AuditLog(
            user_id=user.id,
            actor=user.email,
            action="EMAIL_VERIFIED",
            target_type="user",
            target_id=str(user.id),
            detail={"purpose": tok.purpose},
            request_id=req_id,
        )
    )
    db.commit()
    return ok_response(
        {"verified": True, "email": user.email, "purpose": tok.purpose},
        request_id=req_id,
    )


@router.post("/resend-verification")
def resend_verification(
    body: ResendVerificationRequest,
    request: Request,
    _rl: None = Depends(enforce_rate_limit("auth_verify_resend", get_settings().rate_limit_recovery_per_min)),
    db: Session = Depends(get_db),
):
    """Send a fresh single-use verification email without revealing account existence."""
    settings = get_settings()
    req_id = get_request_id(request)
    if not settings.email_delivery_configured:
        return ok_response(
            {
                "email_delivery_configured": False,
                "sent": False,
                "message": "Email delivery is not configured on the server (set SMTP_HOST and SMTP_FROM_EMAIL).",
            },
            request_id=req_id,
        )

    user = db.scalar(select(User).where(func.lower(User.email) == body.email))
    if user is not None and user.is_active and not user.is_email_verified:
        raw_tok = _issue_account_token(
            db,
            user_id=user.id,
            purpose="email_verification",
            prefix="ve_ev_",
            ttl=timedelta(hours=settings.email_verification_ttl_hours),
            target_email=user.email,
        )
        db.commit()
        send_verification_email(to_email=user.email, full_name=user.full_name, token=raw_tok)
    return ok_response(
        {
            "email_delivery_configured": True,
            "sent": True,
            "message": "If an unverified account exists for that email, a verification link has been sent.",
        },
        request_id=req_id,
    )


@router.post("/forgot-password")
def forgot_password(
    body: ForgotPasswordRequest,
    request: Request,
    _rl: None = Depends(enforce_rate_limit("auth_forgot_password", get_settings().rate_limit_recovery_per_min)),
    db: Session = Depends(get_db),
):
    """Initiate password recovery without disclosing whether the email is registered."""
    settings = get_settings()
    req_id = get_request_id(request)
    if not settings.email_delivery_configured:
        return ok_response(
            {
                "email_delivery_configured": False,
                "sent": False,
                "message": (
                    "Password reset email could not be sent because SMTP email delivery is not configured "
                    "(set SMTP_HOST and SMTP_FROM_EMAIL)."
                ),
            },
            request_id=req_id,
        )

    user = db.scalar(select(User).where(func.lower(User.email) == body.email))
    if user is not None and user.is_active and user.password_hash:
        raw_reset = _issue_account_token(
            db,
            user_id=user.id,
            purpose="password_reset",
            prefix="ve_pr_",
            ttl=timedelta(minutes=settings.password_reset_ttl_minutes),
            target_email=user.email,
        )
        db.add(
            AuditLog(
                user_id=user.id,
                actor=user.email,
                action="PASSWORD_RESET_REQUESTED",
                target_type="user",
                target_id=str(user.id),
                detail={"client_ip": _client_ip(request)},
                request_id=req_id,
            )
        )
        db.commit()
        send_password_reset_email(to_email=user.email, full_name=user.full_name, token=raw_reset)

    return ok_response(
        {
            "email_delivery_configured": True,
            "sent": True,
            "message": "If an account exists for that email address, a password reset link has been sent.",
        },
        request_id=req_id,
    )


@router.post("/reset-password")
def reset_password(
    body: ResetPasswordRequest,
    request: Request,
    _rl: None = Depends(enforce_rate_limit("auth_reset_password", 10)),
    db: Session = Depends(get_db),
):
    """Consume a single-use password reset token, update Argon2id hash, and revoke active sessions."""
    req_id = get_request_id(request)
    now = datetime.now(timezone.utc)
    tok = db.scalar(
        select(AccountToken)
        .where(
            AccountToken.token_hash == hash_token(body.token.strip()),
            AccountToken.purpose == "password_reset",
        )
        .with_for_update()
    )
    if tok is None or tok.used_at is not None or _as_utc(tok.expires_at) <= now:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password reset token is invalid, already used, or has expired.",
        )

    user = db.scalar(select(User).where(User.id == tok.user_id).with_for_update())
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="User account is unavailable.")

    tok.used_at = now
    user.password_hash = hash_password(body.new_password)
    if not user.is_email_verified:
        user.is_email_verified = True
        user.email_verified_at = now
    revoked = revoke_user_sessions(db, user.id, include_bootstrap=False, reason="password_reset")
    db.add(
        AuditLog(
            user_id=user.id,
            actor=user.email,
            action="PASSWORD_RESET_COMPLETED",
            target_type="user",
            target_id=str(user.id),
            detail={"revoked_sessions": revoked, "client_ip": _client_ip(request)},
            request_id=req_id,
        )
    )
    db.commit()
    return ok_response(
        {"reset": True, "revoked_sessions": revoked},
        request_id=req_id,
    )


@router.post("/login")
def login_user(
    body: LoginRequest,
    request: Request,
    response: Response,
    _rl: None = Depends(enforce_rate_limit("auth_login", get_settings().rate_limit_login_per_min)),
    db: Session = Depends(get_db),
):
    """Authenticate an administrator or registered user with Argon2id verification and issue HttpOnly cookies."""
    settings = get_settings()
    req_id = get_request_id(request)
    identifier = body.username.strip()
    lower_identifier = identifier.lower()
    client_ip = _client_ip(request)
    guard_key = f"{client_ip}:{lower_identifier}"

    if login_guard.is_locked(guard_key):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Please try again later.",
        )

    user = db.scalar(select(User).where(func.lower(User.email) == lower_identifier))
    if user is None:
        user = db.scalar(select(User).where(User.username == identifier))

    if user is not None and user.password_hash:
        authenticated = verify_password(body.password, user.password_hash)
    else:
        # Equalize response timing so valid accounts cannot be enumerated.
        verify_password(body.password, DUMMY_PASSWORD_HASH)
        authenticated = False

    if not authenticated or user is None:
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
            detail="Invalid email/username or password.",
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account has been deactivated. Contact an administrator.",
        )

    if user.role == "service":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Service accounts cannot sign in interactively.",
        )

    if settings.email_verification_enforced and user.role != "admin" and not user.is_email_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Please verify your email address before signing in.",
        )

    login_guard.clear(guard_key)

    now = datetime.now(timezone.utc)
    access_ttl_seconds = settings.access_token_ttl_minutes * 60
    refresh_ttl_seconds = (
        settings.refresh_token_ttl_days * 86400
        if body.remember_me
        else settings.session_ttl_hours * 3600
    )
    access_expires_at = now + timedelta(seconds=access_ttl_seconds)
    session_expires_at = now + timedelta(seconds=refresh_ttl_seconds)

    session_id = uuid.uuid4()
    csrf_secret = secrets.token_hex(32)
    scopes = _scopes_for_role(user.role)
    session_row = AuthSession(
        id=session_id,
        user_id=user.id,
        csrf_secret=csrf_secret,
        scopes=scopes,
        expires_at=session_expires_at,
        last_used_at=now,
        ip_address=client_ip[:64],
        user_agent=(request.headers.get("user-agent") or "")[:255] or None,
    )
    raw_refresh, refresh_hash = generate_token(prefix="ve_rt_")
    refresh_row = AuthRefreshToken(
        id=uuid.uuid4(),
        session_id=session_id,
        token_hash=refresh_hash,
        expires_at=session_expires_at,
    )
    access_jwt, _, _ = create_access_jwt(
        user_id=user.id,
        session_id=session_id,
        role=user.role,
        scopes=scopes,
        ttl_seconds=access_ttl_seconds,
    )

    user.last_login_at = now
    db.add(session_row)
    db.flush()
    db.add(refresh_row)
    db.add(
        AuditLog(
            user_id=user.id,
            actor=user.email,
            action="LOGIN_SUCCESS",
            target_type="auth_session",
            target_id=str(session_id),
            detail={"client_ip": client_ip, "remember_me": body.remember_me},
            request_id=req_id,
        )
    )
    db.commit()

    csrf_token = compute_csrf_token(csrf_secret, str(session_id))
    _set_auth_cookies(
        response,
        request,
        access_jwt=access_jwt,
        access_max_age=access_ttl_seconds,
        refresh_token=raw_refresh,
        refresh_max_age=refresh_ttl_seconds if body.remember_me else None,
    )

    payload = LoginResponse(
        expires_at=access_expires_at,
        refresh_expires_at=session_expires_at,
        remember_me=body.remember_me,
        csrf_token=csrf_token,
        user=_user_info(user, csrf_token=csrf_token),
    ).model_dump(mode="json")
    return ok_response(payload, request_id=req_id)


@router.post("/refresh")
def refresh_session(
    request: Request,
    response: Response,
    _rl: None = Depends(enforce_rate_limit("auth_refresh", 30)),
    db: Session = Depends(get_db),
):
    """Rotate the HttpOnly refresh token, detect token reuse, and issue a fresh 15-minute access JWT."""
    settings = get_settings()
    req_id = get_request_id(request)
    _validate_refresh_request_origin(request)

    raw_refresh = (request.cookies.get(REFRESH_COOKIE_NAME) or "").strip()
    if not raw_refresh:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing refresh token")

    refresh_row = db.scalar(
        select(AuthRefreshToken)
        .where(AuthRefreshToken.token_hash == hash_token(raw_refresh))
        .with_for_update()
    )
    if refresh_row is None:
        resp = JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content=error_response("HTTP_401", "Invalid refresh token", request_id=req_id),
        )
        _clear_auth_cookies(resp, request)
        return resp

    session_row = db.scalar(select(AuthSession).where(AuthSession.id == refresh_row.session_id).with_for_update())
    user = db.scalar(select(User).where(User.id == session_row.user_id)) if session_row is not None else None

    if refresh_row.used_at is not None or refresh_row.revoked_at is not None:
        if session_row is not None:
            revoke_session(db, session_row.id, reason="refresh_token_reuse_detected")
            db.add(
                AuditLog(
                    user_id=session_row.user_id,
                    actor=user.email if user is not None else str(session_row.user_id),
                    action="REFRESH_TOKEN_REUSE_DETECTED",
                    target_type="auth_session",
                    target_id=str(session_row.id),
                    detail={"client_ip": _client_ip(request), "reused_token_id": str(refresh_row.id)},
                    request_id=req_id,
                )
            )
            db.commit()
        resp = JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content=error_response("HTTP_401", "Refresh token reuse detected; session revoked", request_id=req_id),
        )
        _clear_auth_cookies(resp, request)
        return resp

    now = datetime.now(timezone.utc)
    if session_row is None or session_row.revoked_at is not None:
        resp = JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content=error_response("HTTP_401", "Session has been revoked", request_id=req_id),
        )
        _clear_auth_cookies(resp, request)
        return resp

    if _as_utc(refresh_row.expires_at) <= now or _as_utc(session_row.expires_at) <= now:
        resp = JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content=error_response("HTTP_401", "Refresh session has expired", request_id=req_id),
        )
        _clear_auth_cookies(resp, request)
        return resp

    if user is None or not user.is_active or user.role == "service":
        revoke_session(db, session_row.id, reason="user_inactive_or_unauthorized")
        db.commit()
        resp = JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content=error_response("HTTP_401", "User account inactive or unauthorized", request_id=req_id),
        )
        _clear_auth_cookies(resp, request)
        return resp

    provided_csrf = request.headers.get("X-CSRF-Token")
    if provided_csrf is not None and not verify_csrf_token(session_row.csrf_secret, str(session_row.id), provided_csrf):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid CSRF token")

    access_ttl_seconds = settings.access_token_ttl_minutes * 60
    access_expires_at = now + timedelta(seconds=access_ttl_seconds)
    session_expires_at = _as_utc(session_row.expires_at)
    remaining_refresh_seconds = max(1, int((session_expires_at - now).total_seconds()))

    new_raw_refresh, new_refresh_hash = generate_token(prefix="ve_rt_")
    new_refresh_id = uuid.uuid4()
    new_refresh_row = AuthRefreshToken(
        id=new_refresh_id,
        session_id=session_row.id,
        token_hash=new_refresh_hash,
        parent_id=refresh_row.id,
        expires_at=session_expires_at,
    )
    refresh_row.used_at = now
    refresh_row.replaced_by_id = new_refresh_id
    session_row.last_used_at = now

    access_jwt, _, _ = create_access_jwt(
        user_id=user.id,
        session_id=session_row.id,
        role=user.role,
        scopes=list(session_row.scopes or []),
        ttl_seconds=access_ttl_seconds,
    )

    db.add(new_refresh_row)
    db.add(
        AuditLog(
            user_id=user.id,
            actor=user.email,
            action="TOKEN_REFRESHED",
            target_type="auth_session",
            target_id=str(session_row.id),
            detail={"client_ip": _client_ip(request)},
            request_id=req_id,
        )
    )
    db.commit()

    csrf_token = compute_csrf_token(session_row.csrf_secret, str(session_row.id))
    _set_auth_cookies(
        response,
        request,
        access_jwt=access_jwt,
        access_max_age=access_ttl_seconds,
        refresh_token=new_raw_refresh,
        refresh_max_age=remaining_refresh_seconds,
    )

    payload = LoginResponse(
        expires_at=access_expires_at,
        refresh_expires_at=session_expires_at,
        csrf_token=csrf_token,
        user=_user_info(user, csrf_token=csrf_token),
    ).model_dump(mode="json")
    return ok_response(payload, request_id=req_id)


@router.post("/logout")
def logout_current_session(
    request: Request,
    response: Response,
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    """Revoke the active session (JWT + refresh family) or bearer/API token and clear auth cookies."""
    req_id = get_request_id(request)
    raw_token, via_cookie = extract_request_token(request, authorization=authorization, x_api_key=x_api_key)

    if raw_token and not via_cookie:
        if is_jwt_format(raw_token):
            session_row, user, _ = resolve_jwt_session(db, raw_token)
            revoke_session(db, session_row.id, reason="logout")
            db.add(
                AuditLog(
                    user_id=user.id,
                    actor=user.email,
                    action="LOGOUT",
                    target_type="auth_session",
                    target_id=str(session_row.id),
                    detail={},
                    request_id=req_id,
                )
            )
            db.commit()
        else:
            token_row, user = resolve_access_token(db, raw_token)
            token_row.revoked_at = datetime.now(timezone.utc)
            db.add(
                AuditLog(
                    user_id=user.id,
                    actor=user.email,
                    action="LOGOUT",
                    target_type="access_token",
                    target_id=str(token_row.id),
                    detail={},
                    request_id=req_id,
                )
            )
            db.commit()
        _clear_auth_cookies(response, request)
        return ok_response({"logged_out": True}, request_id=req_id)

    if not is_origin_allowed(request):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Cross-origin request rejected")

    revoked_via_session = False
    if raw_token and via_cookie:
        if is_jwt_format(raw_token):
            try:
                session_row, user, _ = resolve_jwt_session(db, raw_token)
            except HTTPException:
                session_row = None
                user = None
            if session_row is not None and user is not None:
                csrf_header = request.headers.get("X-CSRF-Token")
                if not verify_csrf_token(session_row.csrf_secret, str(session_row.id), csrf_header):
                    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid or missing CSRF token")
                revoke_session(db, session_row.id, reason="logout")
                db.add(
                    AuditLog(
                        user_id=user.id,
                        actor=user.email,
                        action="LOGOUT",
                        target_type="auth_session",
                        target_id=str(session_row.id),
                        detail={},
                        request_id=req_id,
                    )
                )
                db.commit()
                revoked_via_session = True
        else:
            token_row, user = resolve_access_token(db, raw_token)
            csrf_header = request.headers.get("X-CSRF-Token")
            if not verify_csrf_token(token_row.token_hash, str(token_row.id), csrf_header):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid or missing CSRF token")
            token_row.revoked_at = datetime.now(timezone.utc)
            db.add(
                AuditLog(
                    user_id=user.id,
                    actor=user.email,
                    action="LOGOUT",
                    target_type="access_token",
                    target_id=str(token_row.id),
                    detail={},
                    request_id=req_id,
                )
            )
            db.commit()
            revoked_via_session = True

    if not revoked_via_session:
        raw_refresh = (request.cookies.get(REFRESH_COOKIE_NAME) or "").strip()
        if raw_refresh:
            rt = db.scalar(select(AuthRefreshToken).where(AuthRefreshToken.token_hash == hash_token(raw_refresh)))
            if rt is not None:
                sess = db.scalar(select(AuthSession).where(AuthSession.id == rt.session_id))
                if sess is not None:
                    provided_csrf = request.headers.get("X-CSRF-Token")
                    if provided_csrf is not None and not verify_csrf_token(sess.csrf_secret, str(sess.id), provided_csrf):
                        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid CSRF token")
                    user = db.scalar(select(User).where(User.id == sess.user_id))
                    revoke_session(db, sess.id, reason="logout")
                    db.add(
                        AuditLog(
                            user_id=sess.user_id,
                            actor=user.email if user is not None else str(sess.user_id),
                            action="LOGOUT",
                            target_type="auth_session",
                            target_id=str(sess.id),
                            detail={},
                            request_id=req_id,
                        )
                    )
                    db.commit()
                    revoked_via_session = True

    if not revoked_via_session:
        _clear_auth_cookies(response, request)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing authentication token")

    _clear_auth_cookies(response, request)
    return ok_response({"logged_out": True}, request_id=req_id)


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
    current_session_id = uuid.UUID(request.state.auth_session_id) if getattr(request.state, "auth_session_id", None) else None
    revoked = revoke_user_sessions(
        db,
        user.id,
        keep_token_id=current_token_id,
        keep_session_id=current_session_id,
        include_bootstrap=False,
    )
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
    session_id = getattr(request.state, "auth_session_id", None)
    csrf_secret = getattr(request.state, "auth_csrf_secret", None)
    token_hash = getattr(request.state, "auth_token_hash", None)
    token_id = getattr(request.state, "auth_token_id", None)
    if csrf_secret and session_id:
        csrf_token = compute_csrf_token(csrf_secret, session_id)
    elif token_hash and token_id:
        csrf_token = compute_csrf_token(token_hash, token_id)
    else:
        csrf_token = None
    data = _user_info(user, csrf_token=csrf_token).model_dump(mode="json")
    return ok_response(data, request_id=get_request_id(request))


@router.patch("/profile")
def update_profile(
    body: ProfileUpdateRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Update authenticated user's full name and initiate verified email-address change."""
    settings = get_settings()
    req_id = get_request_id(request)
    email_change_pending = False
    delivery_configured = settings.email_delivery_configured
    verification_sent = False
    message = "Profile updated."

    if body.full_name is not None and body.full_name != user.full_name:
        user.full_name = body.full_name

    if body.email is not None and body.email != user.email.lower():
        conflict = db.scalar(select(User).where(func.lower(User.email) == body.email, User.id != user.id))
        if conflict is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An account with this email address already exists.")
        user.pending_email = body.email
        email_change_pending = True
        raw_tok = _issue_account_token(
            db,
            user_id=user.id,
            purpose="email_change",
            prefix="ve_ev_",
            ttl=timedelta(hours=settings.email_verification_ttl_hours),
            target_email=body.email,
        )
        db.flush()
        delivery = send_verification_email(
            to_email=body.email,
            full_name=user.full_name,
            token=raw_tok,
            is_email_change=True,
        )
        delivery_configured = delivery.configured
        verification_sent = delivery.sent
        if not delivery.configured:
            message = (
                "Profile saved. Email change is pending verification, but SMTP email delivery is not configured "
                "(set SMTP_HOST and SMTP_FROM_EMAIL)."
            )
        elif not delivery.sent:
            message = f"Profile saved, but verification email failed: {delivery.detail}"
        else:
            message = f"Profile saved. Verification email sent to {body.email}."

    db.add(
        AuditLog(
            user_id=user.id,
            actor=user.email,
            action="PROFILE_UPDATED",
            target_type="user",
            target_id=str(user.id),
            detail={"email_change_pending": email_change_pending},
            request_id=req_id,
        )
    )
    db.commit()
    return ok_response(
        {
            "user": _user_info(user).model_dump(mode="json"),
            "email_change_pending": email_change_pending,
            "email_delivery_configured": delivery_configured,
            "verification_email_sent": verification_sent,
            "message": message,
        },
        request_id=req_id,
    )


@router.post("/change-password")
def change_own_password(
    body: ChangePasswordRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Verify current password for any authenticated user, update Argon2id hash, and revoke other sessions."""
    req_id = get_request_id(request)
    if not user.password_hash or not verify_password(body.current_password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Current password is invalid.")

    user.password_hash = hash_password(body.new_password)
    current_token_id = uuid.UUID(request.state.auth_token_id) if getattr(request.state, "auth_token_id", None) else None
    current_session_id = uuid.UUID(request.state.auth_session_id) if getattr(request.state, "auth_session_id", None) else None
    revoked = revoke_user_sessions(
        db,
        user.id,
        keep_token_id=current_token_id,
        keep_session_id=current_session_id,
        include_bootstrap=False,
        reason="password_changed",
    )
    db.add(
        AuditLog(
            user_id=user.id,
            actor=user.email,
            action="PASSWORD_CHANGED",
            target_type="user",
            target_id=str(user.id),
            detail={"revoked_sessions": revoked},
            request_id=req_id,
        )
    )
    db.commit()
    return ok_response({"changed": True, "revoked_sessions": revoked}, request_id=req_id)


@router.get("/sessions")
def list_sessions(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rows = list(
        db.scalars(
            select(AuthSession)
            .where(AuthSession.user_id == user.id)
            .order_by(AuthSession.created_at.desc())
            .limit(50)
        ).all()
    )
    items = [
        SessionListItem(
            id=r.id,
            expires_at=r.expires_at,
            revoked_at=r.revoked_at,
            revocation_reason=r.revocation_reason,
            last_used_at=r.last_used_at,
            ip_address=r.ip_address,
            created_at=r.created_at,
        ).model_dump(mode="json")
        for r in rows
    ]
    return ok_response(items, request_id=get_request_id(request))


@router.post("/sessions/{session_id}/revoke")
def revoke_auth_session(
    session_id: uuid.UUID,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    stmt = select(AuthSession).where(AuthSession.id == session_id)
    if user.role != "admin":
        stmt = stmt.where(AuthSession.user_id == user.id)
    row = db.scalar(stmt)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    revoke_session(db, row.id, reason="admin_revoked" if row.user_id != user.id else "user_revoked")
    db.add(
        AuditLog(
            user_id=user.id,
            actor=user.email,
            action="SESSION_REVOKED",
            target_type="auth_session",
            target_id=str(row.id),
            detail={},
            request_id=get_request_id(request),
        )
    )
    db.commit()
    return ok_response({"revoked": True, "session_id": str(session_id)}, request_id=get_request_id(request))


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
