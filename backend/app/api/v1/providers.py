from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.api.v1.deps import get_request_id, require_role
from app.core.config import get_settings
from app.db.models import ProviderUsageLog, SourceFetch, User
from app.db.session import get_db
from app.schemas.common import ok_response
from app.services.llm import llm_manager
from app.services.providers.manager import current_month_key, provider_manager

router = APIRouter(prefix="/providers", tags=["providers"])


def _policy_summary() -> dict[str, object]:
    settings = get_settings()
    return {
        "free_only_mode": settings.free_only_mode,
        "allow_paid_providers": settings.allow_paid_providers,
        "max_paid_api_cost_usd": settings.max_paid_api_cost_usd,
    }


@router.get("")
def list_providers(
    request: Request,
    _user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    items = provider_manager.get_all_providers_status(db, force_probe=False)
    db.commit()
    return ok_response(
        {"providers": items, "llm": llm_manager.status_summary(), "policy": _policy_summary()},
        request_id=get_request_id(request),
    )


@router.get("/health")
def get_providers_health(
    request: Request,
    _user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    results = provider_manager.probe_all_health(db)
    db.commit()
    return ok_response(
        {"providers": results, "llm": llm_manager.status_summary(), "policy": _policy_summary()},
        request_id=get_request_id(request),
    )


@router.get("/usage")
def get_providers_usage(
    request: Request,
    _user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    mk = current_month_key()
    rows = db.execute(
        select(
            ProviderUsageLog.provider,
            func.count(ProviderUsageLog.id),
            func.coalesce(func.sum(ProviderUsageLog.units), 0),
            func.coalesce(func.sum(case((ProviderUsageLog.cached.is_(True), 1), else_=0)), 0),
            func.coalesce(func.sum(case((ProviderUsageLog.cached.is_(False), 1), else_=0)), 0),
        )
        .where(ProviderUsageLog.month_key == mk)
        .group_by(ProviderUsageLog.provider)
    ).all()
    cache_total = db.scalar(select(func.count(SourceFetch.id))) or 0
    now = datetime.now(timezone.utc)
    cache_active = db.scalar(select(func.count(SourceFetch.id)).where(SourceFetch.expires_at >= now)) or 0
    total_hits_month = sum(int(cache_hits) for _, _, _, cache_hits, _ in rows)

    usage = []
    for prov, calls, units, cache_hits, live_calls in rows:
        m_limit = provider_manager.get_monthly_limit(prov)
        m_used = provider_manager.monthly_used(db, prov, mk)
        usage.append(
            {
                "provider": prov,
                "month": mk,
                "total_calls": int(calls),
                "live_calls": int(live_calls),
                "cache_hits": int(cache_hits),
                "billable_units": int(units),
                "monthly_limit": m_limit,
                "monthly_remaining": max(0, m_limit - m_used) if m_limit > 0 else None,
            }
        )
    return ok_response(
        {
            "month": mk,
            "usage": usage,
            "cache": {
                "total_entries": int(cache_total),
                "active_entries": int(cache_active),
                "total_hits_month": int(total_hits_month),
            },
            "llm": llm_manager.status_summary(),
            "policy": _policy_summary(),
        },
        request_id=get_request_id(request),
    )
