from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.v1.deps import get_request_id, require_role
from app.core.bootstrap import revoke_user_sessions
from app.core.config import get_settings
from app.db.models import AuditLog, AuthSession, Lead, ResearchJob, User
from app.db.session import get_db
from app.schemas.common import ok_response

router = APIRouter(prefix="/admin", tags=["admin"])


def _primary_admin_id(db: Session) -> uuid.UUID | None:
    return db.scalar(select(User.id).where(User.role == "admin").order_by(User.created_at.asc()).limit(1))


def _is_protected_admin(user: User, primary_admin_id: uuid.UUID | None, current_admin_id: uuid.UUID) -> bool:
    return user.role == "admin" and (user.id == primary_admin_id or user.id == current_admin_id)


@router.get("/users")
def list_users(
    request: Request,
    admin: User = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    """List all registered users and administrators with lead counts, session counts, and verification status."""
    now = datetime.now(timezone.utc)
    primary_id = _primary_admin_id(db)

    lead_counts = dict(
        db.execute(
            select(Lead.created_by_user_id, func.count(Lead.id))
            .where(Lead.created_by_user_id.is_not(None))
            .group_by(Lead.created_by_user_id)
        ).all()
    )
    job_counts = dict(
        db.execute(
            select(ResearchJob.created_by_user_id, func.count(ResearchJob.id))
            .where(ResearchJob.created_by_user_id.is_not(None))
            .group_by(ResearchJob.created_by_user_id)
        ).all()
    )
    active_sessions = dict(
        db.execute(
            select(AuthSession.user_id, func.count(AuthSession.id))
            .where(AuthSession.revoked_at.is_(None), AuthSession.expires_at > now)
            .group_by(AuthSession.user_id)
        ).all()
    )

    users = list(db.scalars(select(User).order_by(User.created_at.asc())).all())
    items = [
        {
            "id": str(u.id),
            "username": u.username,
            "email": u.email,
            "pending_email": u.pending_email,
            "full_name": u.full_name,
            "role": u.role,
            "is_active": u.is_active,
            "is_email_verified": bool(u.is_email_verified),
            "email_verified_at": u.email_verified_at.isoformat() if u.email_verified_at else None,
            "created_at": u.created_at.isoformat(),
            "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
            "total_leads": int(lead_counts.get(u.id, 0)),
            "total_research_jobs": int(job_counts.get(u.id, 0)),
            "active_sessions": int(active_sessions.get(u.id, 0)),
            "is_protected_admin": _is_protected_admin(u, primary_id, admin.id),
        }
        for u in users
    ]
    return ok_response(items, request_id=get_request_id(request), meta={"count": len(items)})


@router.post("/users/{user_id}/activate")
def activate_user(
    user_id: uuid.UUID,
    request: Request,
    admin: User = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    target = db.scalar(select(User).where(User.id == user_id))
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    target.is_active = True
    db.add(
        AuditLog(
            user_id=admin.id,
            actor=admin.email,
            action="USER_ACTIVATED",
            target_type="user",
            target_id=str(target.id),
            detail={"target_email": target.email},
            request_id=get_request_id(request),
        )
    )
    db.commit()
    return ok_response({"id": str(target.id), "is_active": True}, request_id=get_request_id(request))


@router.post("/users/{user_id}/deactivate")
def deactivate_user(
    user_id: uuid.UUID,
    request: Request,
    admin: User = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    target = db.scalar(select(User).where(User.id == user_id))
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    primary_id = _primary_admin_id(db)
    if _is_protected_admin(target, primary_id, admin.id) or target.role == "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator accounts are protected from deactivation.",
        )

    target.is_active = False
    revoked = revoke_user_sessions(db, target.id, include_bootstrap=True, reason="admin_deactivated_user")
    db.add(
        AuditLog(
            user_id=admin.id,
            actor=admin.email,
            action="USER_DEACTIVATED",
            target_type="user",
            target_id=str(target.id),
            detail={"target_email": target.email, "revoked_sessions": revoked},
            request_id=get_request_id(request),
        )
    )
    db.commit()
    return ok_response(
        {"id": str(target.id), "is_active": False, "revoked_sessions": revoked},
        request_id=get_request_id(request),
    )


@router.post("/users/{user_id}/verify-email")
def admin_verify_user_email(
    user_id: uuid.UUID,
    request: Request,
    admin: User = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    target = db.scalar(select(User).where(User.id == user_id))
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    now = datetime.now(timezone.utc)
    target.is_email_verified = True
    if target.email_verified_at is None:
        target.email_verified_at = now
    db.add(
        AuditLog(
            user_id=admin.id,
            actor=admin.email,
            action="ADMIN_VERIFIED_USER_EMAIL",
            target_type="user",
            target_id=str(target.id),
            detail={"target_email": target.email},
            request_id=get_request_id(request),
        )
    )
    db.commit()
    return ok_response({"id": str(target.id), "is_email_verified": True}, request_id=get_request_id(request))


@router.post("/users/{user_id}/revoke-sessions")
def admin_revoke_user_sessions(
    user_id: uuid.UUID,
    request: Request,
    admin: User = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    target = db.scalar(select(User).where(User.id == user_id))
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    keep_session_id = (
        uuid.UUID(request.state.auth_session_id)
        if target.id == admin.id and getattr(request.state, "auth_session_id", None)
        else None
    )
    keep_token_id = (
        uuid.UUID(request.state.auth_token_id)
        if target.id == admin.id and getattr(request.state, "auth_token_id", None)
        else None
    )
    revoked = revoke_user_sessions(
        db,
        target.id,
        keep_token_id=keep_token_id,
        keep_session_id=keep_session_id,
        include_bootstrap=False,
        reason="admin_revoked_user_sessions",
    )
    db.add(
        AuditLog(
            user_id=admin.id,
            actor=admin.email,
            action="ADMIN_REVOKED_USER_SESSIONS",
            target_type="user",
            target_id=str(target.id),
            detail={"target_email": target.email, "revoked_sessions": revoked},
            request_id=get_request_id(request),
        )
    )
    db.commit()
    return ok_response(
        {"id": str(target.id), "revoked_sessions": revoked},
        request_id=get_request_id(request),
    )


@router.delete("/users/{user_id}")
def delete_user(
    user_id: uuid.UUID,
    request: Request,
    admin: User = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    target = db.scalar(select(User).where(User.id == user_id))
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    primary_id = _primary_admin_id(db)
    if _is_protected_admin(target, primary_id, admin.id) or target.role == "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator accounts are protected from deletion.",
        )

    target_email = target.email
    db.add(
        AuditLog(
            user_id=admin.id,
            actor=admin.email,
            action="USER_DELETED",
            target_type="user",
            target_id=str(target.id),
            detail={"target_email": target_email},
            request_id=get_request_id(request),
        )
    )
    db.delete(target)
    db.commit()
    return ok_response({"deleted": True, "id": str(user_id)}, request_id=get_request_id(request))


@router.get("/audit-logs")
def list_audit_logs(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    action: str | None = Query(default=None),
    _admin: User = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    stmt = select(AuditLog).order_by(AuditLog.created_at.desc())
    if action:
        stmt = stmt.where(AuditLog.action == action.strip())
    rows = list(db.scalars(stmt.limit(limit)).all())
    items = [
        {
            "id": str(r.id),
            "user_id": str(r.user_id) if r.user_id else None,
            "actor": r.actor,
            "action": r.action,
            "target_type": r.target_type,
            "target_id": r.target_id,
            "detail": r.detail,
            "request_id": r.request_id,
            "created_at": r.created_at.isoformat(),
        }
        for r in rows
    ]
    return ok_response(items, request_id=get_request_id(request), meta={"count": len(items)})


@router.get("/settings")
def get_admin_settings(
    request: Request,
    _admin: User = Depends(require_role("admin")),
):
    """Return sanitized application security, session, email, and policy settings (no secrets)."""
    settings = get_settings()
    return ok_response(
        {
            "app_name": settings.app_name,
            "app_env": settings.app_env,
            "access_token_ttl_minutes": settings.access_token_ttl_minutes,
            "refresh_token_ttl_days": settings.refresh_token_ttl_days,
            "session_ttl_hours": settings.session_ttl_hours,
            "email_delivery_configured": settings.email_delivery_configured,
            "email_verification_enforced": settings.email_verification_enforced,
            "smtp_host": settings.smtp_host or None,
            "smtp_port": settings.smtp_port,
            "smtp_from_email": settings.smtp_from_email or None,
            "frontend_base_url": settings.frontend_base_url,
            "cors_allowed_origins": settings.cors_origins_list,
            "trusted_hosts": settings.trusted_hosts_list,
            "rate_limits": {
                "login_per_min": settings.rate_limit_login_per_min,
                "register_per_min": settings.rate_limit_register_per_min,
                "recovery_per_min": settings.rate_limit_recovery_per_min,
                "research_per_min": settings.rate_limit_research_per_min,
            },
            "free_only_mode": settings.free_only_mode,
            "allow_paid_providers": settings.allow_paid_providers,
        },
        request_id=get_request_id(request),
    )
