from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Callable

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_token, rate_limiter, role_satisfies, scope_satisfies
from app.db.models import AccessToken, User
from app.db.session import get_db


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


def ensure_scope(scopes: list[str] | None, required: str) -> None:
    if not scope_satisfies(scopes, required):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"Token lacks required scope '{required}'")


def authenticate_token(
    request: Request,
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> User:
    raw_token: str | None = None
    if authorization and authorization.lower().startswith("bearer "):
        raw_token = authorization[7:].strip()
    elif x_api_key:
        raw_token = x_api_key.strip()
    if not raw_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing authentication token")

    token_row, user = resolve_access_token(db, raw_token)
    now = datetime.now(timezone.utc)
    write_last_used = token_row.last_used_at is None or now - _as_utc(token_row.last_used_at) > LAST_USED_WRITE_INTERVAL
    if write_last_used:
        token_row.last_used_at = now
    # On GET this also hands the connection back at no cost, so a long progress stream does not hold one.
    if write_last_used or request.method in ("GET", "HEAD"):
        db.commit()
    request.state.auth_user_id = str(user.id)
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
