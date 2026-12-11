from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.v1.deps import get_request_id, require_role
from app.db.models import ProviderHealth, ProviderUsageLog, SourceFetch, User
from app.db.session import get_db
from app.schemas.common import ok_response
from app.services.llm import llm_manager
from app.services.providers.manager import current_month_key, provider_manager

router = APIRouter(prefix="/providers", tags=["providers"])


@router.get("")
def list_providers(
    request: Request,
    _user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    providers = [
        "tavily",
        "searxng",
        "duckduckgo",
        "firecrawl",
        "http_crawler",
        "rdap_dns_tls",
        "companies_house",
        "sec_edgar",
        "gleif",
        "fca",
    ]
    items = []
    for p in providers:
        limit = provider_manager.get_monthly_limit(p)
        health = db.scalar(select(ProviderHealth).where(ProviderHealth.provider == p))
        items.append(
            {
                "provider": p,
                "configured": provider_manager.is_provider_configured(p),
                "monthly_limit": limit,
                "monthly_limit_meaning": "disabled" if limit == 0 else ("unlimited" if limit == -1 else f"{limit}/month"),
                "monthly_used": provider_manager.monthly_used(db, p),
                "status": health.status if health else ("DISABLED" if limit == 0 else "READY"),
                "detail": health.detail if health else "",
                "checked_at": health.checked_at.isoformat() if health else None,
            }
        )
    return ok_response(
        {"providers": items, "llm": llm_manager.status_summary()},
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
        {"providers": results, "llm": llm_manager.status_summary()},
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
        )
        .where(ProviderUsageLog.month_key == mk)
        .group_by(ProviderUsageLog.provider)
    ).all()
    cache_total = db.scalar(select(func.count(SourceFetch.id))) or 0
    now = datetime.now(timezone.utc)
    cache_active = db.scalar(select(func.count(SourceFetch.id)).where(SourceFetch.expires_at >= now)) or 0

    usage = [
        {
            "provider": prov,
            "month": mk,
            "total_calls": int(calls),
            "billable_units": int(units),
            "monthly_limit": provider_manager.get_monthly_limit(prov),
        }
        for prov, calls, units in rows
    ]
    return ok_response(
        {
            "month": mk,
            "usage": usage,
            "cache": {"total_entries": int(cache_total), "active_entries": int(cache_active)},
            "llm": llm_manager.status_summary(),
        },
        request_id=get_request_id(request),
    )
