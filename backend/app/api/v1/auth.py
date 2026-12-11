from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.deps import get_current_user, get_request_id, require_role
from app.core.security import generate_token
from app.db.models import AccessToken, AuditLog, User
from app.db.session import get_db
from app.schemas.auth import TokenCreatedResponse, TokenCreateRequest, TokenListItem, UserInfo
from app.schemas.common import ok_response

router = APIRouter(prefix="/auth", tags=["auth"])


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
