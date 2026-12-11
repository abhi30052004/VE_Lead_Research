from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_token, rate_limiter, role_satisfies
from app.db.models import AccessToken, User
from app.db.session import get_db


def get_request_id(request: Request) -> str:
    return getattr(request.state, "request_id", "-")


def get_current_user(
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
    elif request.query_params.get("token"):
        # Allowed specifically for browser SSE EventSource connections that cannot set headers
        raw_token = request.query_params.get("token", "").strip()

    if not raw_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing authentication token")

    thash = hash_token(raw_token)
    token_row = db.scalar(select(AccessToken).where(AccessToken.token_hash == thash))
    if token_row is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid authentication token")
    if token_row.revoked_at is not None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication token has been revoked")

    now = datetime.now(timezone.utc)
    if token_row.expires_at is not None:
        exp = token_row.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp < now:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication token has expired")

    user = db.scalar(select(User).where(User.id == token_row.user_id))
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User account inactive")

    token_row.last_used_at = now
    db.commit()
    request.state.auth_user_id = str(user.id)
    return user


def require_role(required_role: str) -> Callable[..., User]:
    def _dep(user: User = Depends(get_current_user)) -> User:
        if not role_satisfies(user.role, required_role):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{user.role}' lacks required permission '{required_role}'",
            )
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
