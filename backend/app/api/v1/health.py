from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.api.v1.deps import get_request_id, require_role
from app.core.config import get_settings
from app.db.models import Claim, Company, Evidence, Lead, OutboxEvent, Report, ResearchJob, SourceFetch, User
from app.db.session import check_database_readiness, get_db, run_with_db_retry
from app.schemas.common import ok_response
from app.services.orchestrator.outbox import check_redis_endpoint

router = APIRouter(prefix="/health", tags=["health"])


REQUIRED_CELERY_TASKS = ("ve.run_research_job", "ve.dispatch_outbox", "ve.cleanup_retention", "ve.ping")


def _collect_queue_diagnostics(db: Session) -> dict:
    db_details = check_database_readiness()
    db_ok = bool(db_details["ok"])
    outbox_pending = 0
    outbox_failed = 0
    failed_dispatch_attempts = 0
    oldest_pending_age_seconds: float | None = None
    last_dispatched_at_iso: str | None = None
    waiting_for_worker = 0

    if db_ok:
        try:
            def _query_outbox_metrics() -> tuple[int, int, int, datetime | None, datetime | None, int]:
                db.execute(text("SELECT 1"))
                p = int(db.scalar(select(func.count(OutboxEvent.id)).where(OutboxEvent.delivery_status == "PENDING")) or 0)
                f = int(db.scalar(select(func.count(OutboxEvent.id)).where(OutboxEvent.delivery_status == "FAILED")) or 0)
                fda = int(
                    db.scalar(
                        select(func.coalesce(func.sum(OutboxEvent.attempts), 0)).where(
                            OutboxEvent.event_type == "RESEARCH_JOB_CREATED",
                            OutboxEvent.delivery_status.in_(["PENDING", "FAILED"]),
                        )
                    )
                    or 0
                )
                op = db.scalar(
                    select(func.min(OutboxEvent.created_at)).where(OutboxEvent.delivery_status.in_(["PENDING", "FAILED"]))
                )
                ld = db.scalar(
                    select(func.max(OutboxEvent.dispatched_at)).where(
                        OutboxEvent.delivery_status.in_(["DISPATCHED", "DELIVERED"])
                    )
                )
                wfw = int(
                    db.scalar(
                        select(func.count(ResearchJob.id)).where(ResearchJob.status.in_(["QUEUED", "DISPATCHED"]))
                    )
                    or 0
                )
                return p, f, fda, op, ld, wfw

            (
                outbox_pending,
                outbox_failed,
                failed_dispatch_attempts,
                oldest_pending,
                last_dispatched,
                waiting_for_worker,
            ), _ = run_with_db_retry(_query_outbox_metrics)
            if oldest_pending is not None:
                if oldest_pending.tzinfo is None:
                    oldest_pending = oldest_pending.replace(tzinfo=timezone.utc)
                oldest_pending_age_seconds = max(0.0, round((datetime.now(timezone.utc) - oldest_pending).total_seconds(), 1))
            if last_dispatched is not None:
                if last_dispatched.tzinfo is None:
                    last_dispatched = last_dispatched.replace(tzinfo=timezone.utc)
                last_dispatched_at_iso = last_dispatched.isoformat()
        except Exception:
            db_ok = False
            db_details["ok"] = False

    settings = get_settings()
    if settings.celery_task_always_eager:
        redis_ok, redis_detail = True, "Skipped (eager local mode)"
        broker_ok, broker_detail = True, "Eager mode (in-process)"
        backend_ok, backend_detail = True, "Eager mode (in-process)"
    else:
        redis_ok, redis_detail = check_redis_endpoint(settings.redis_url, timeout=0.6)
        broker_ok, broker_detail = check_redis_endpoint(settings.celery_broker_url, timeout=0.6)
        backend_ok, backend_detail = check_redis_endpoint(settings.celery_result_backend, timeout=0.6)

    worker_info: dict = {
        "ok": False,
        "workers": [],
        "active_tasks": 0,
        "reserved_tasks": 0,
        "registered_tasks": [],
        "required_tasks_registered": None,
        "detail": "Broker unavailable",
    }
    if settings.celery_task_always_eager:
        worker_info = {
            "ok": True,
            "workers": ["eager"],
            "active_tasks": 0,
            "reserved_tasks": 0,
            "registered_tasks": list(REQUIRED_CELERY_TASKS),
            "required_tasks_registered": True,
            "detail": "Eager mode",
        }
    elif broker_ok:
        try:
            from app.workers.celery_app import celery_app

            insp = celery_app.control.inspect(timeout=0.6)
            ping = insp.ping() or {}
            worker_names = sorted(ping.keys())
            active_tasks = 0
            reserved_tasks = 0
            registered_tasks: list[str] = []
            required_tasks_registered: bool | None = None
            worker_ok = len(worker_names) > 0
            detail_msg = f"{len(worker_names)} worker(s) online" if worker_names else "No active Celery workers responding"

            if worker_names:
                active = insp.active() or {}
                reserved = insp.reserved() or {}
                active_tasks = sum(len(v or []) for v in active.values())
                reserved_tasks = sum(len(v or []) for v in reserved.values())
                registered_fn = getattr(insp, "registered", None)
                registered_map = (registered_fn() or {}) if callable(registered_fn) else {}
                if registered_map:
                    seen_tasks: set[str] = set()
                    for task_list in registered_map.values():
                        for tname in (task_list or []):
                            seen_tasks.add(str(tname))
                    registered_tasks = sorted(seen_tasks)
                    required_tasks_registered = all(t in seen_tasks for t in REQUIRED_CELERY_TASKS)
                    if "ve.run_research_job" not in seen_tasks:
                        worker_ok = False
                        detail_msg = "Online worker(s) missing required task ve.run_research_job"

            worker_info = {
                "ok": worker_ok,
                "workers": worker_names,
                "active_tasks": active_tasks,
                "reserved_tasks": reserved_tasks,
                "registered_tasks": registered_tasks,
                "required_tasks_registered": required_tasks_registered,
                "detail": detail_msg,
            }
        except Exception as exc:
            worker_info = {
                "ok": False,
                "workers": [],
                "active_tasks": 0,
                "reserved_tasks": 0,
                "registered_tasks": [],
                "required_tasks_registered": False,
                "detail": f"{type(exc).__name__}: {str(exc)[:160]}",
            }

    queue_healthy = settings.celery_task_always_eager or (broker_ok and worker_info["ok"])
    research_ready = db_ok and queue_healthy
    overall_status = "healthy" if research_ready else ("degraded" if db_ok else "unhealthy")
    warnings: list[str] = []
    if not db_ok:
        warnings.append(db_details.get("error") or "Neon PostgreSQL database is unreachable.")
    if not db_details.get("direct_configured"):
        warnings.append("DIRECT_DATABASE_URL is not configured for Alembic migrations.")
    if settings.app_env == "production" and not settings.webhook_hmac_secret.strip():
        warnings.append("Production webhook HMAC secret is missing or using an insecure placeholder.")
    if settings.app_env == "production" and not settings.celery_task_always_eager:
        if not settings.celery_broker_url.strip():
            warnings.append("Production environment is missing a managed Redis URL (localhost fallback disabled).")
        elif settings.uses_local_redis:
            warnings.append("Production environment is configured with localhost Redis URL.")
    if not broker_ok and not settings.celery_task_always_eager:
        warnings.append(f"Celery broker unreachable ({broker_detail}).")
    elif not worker_info["ok"]:
        warnings.append(worker_info["detail"])

    return {
        "status": overall_status,
        "ready": db_ok,
        "research_ready": research_ready,
        "queue_healthy": queue_healthy,
        "database": db_ok,
        "database_details": db_details,
        "redis": redis_ok,
        "redis_detail": redis_detail,
        "broker": {"ok": broker_ok, "detail": broker_detail},
        "result_backend": {"ok": backend_ok, "detail": backend_detail},
        "worker": worker_info,
        "outbox": {
            "pending": outbox_pending,
            "failed": outbox_failed,
            "oldest_pending_age_seconds": oldest_pending_age_seconds,
            "last_dispatched_at": last_dispatched_at_iso,
            "failed_dispatch_attempts": failed_dispatch_attempts,
            "waiting_for_worker": waiting_for_worker,
        },
        "warnings": warnings,
    }


@router.get("/live")
def liveness(request: Request):
    return ok_response({"status": "alive"}, request_id=get_request_id(request))


@router.get("/ready")
def readiness(request: Request, response: Response, db: Session = Depends(get_db)):
    data = _collect_queue_diagnostics(db)
    if not data["ready"]:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ok_response(data, request_id=get_request_id(request))


@router.get("/queue")
def queue_health(request: Request, response: Response, db: Session = Depends(get_db)):
    data = _collect_queue_diagnostics(db)
    if not data["queue_healthy"] or not data["database"]:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ok_response(data, request_id=get_request_id(request))


@router.get("/admin")
def admin_diagnostics(
    request: Request,
    _user: User = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    settings = get_settings()
    diag = _collect_queue_diagnostics(db)
    return ok_response(
        {
            **diag,
            "environment": settings.app_env,
            "eager_mode": settings.celery_task_always_eager,
            "endpoints": {
                "database": settings.mask_url(settings.database_url),
                "direct_database": settings.mask_url(settings.direct_database_url),
                "redis": settings.mask_url(settings.redis_url),
                "celery_broker": settings.mask_url(settings.celery_broker_url),
                "celery_result_backend": settings.mask_url(settings.celery_result_backend),
            },
        },
        request_id=get_request_id(request),
    )


@router.get("/db-usage")
def database_usage(
    request: Request,
    _user: User = Depends(require_role("viewer")),
    db: Session = Depends(get_db),
):
    """Report Neon PostgreSQL table row counts and retention policy configuration."""
    settings = get_settings()
    tables = {
        "companies": int(db.scalar(select(func.count(Company.id))) or 0),
        "leads": int(db.scalar(select(func.count(Lead.id))) or 0),
        "research_jobs": int(db.scalar(select(func.count(ResearchJob.id))) or 0),
        "evidence": int(db.scalar(select(func.count(Evidence.id))) or 0),
        "claims": int(db.scalar(select(func.count(Claim.id))) or 0),
        "reports": int(db.scalar(select(func.count(Report.id))) or 0),
        "source_fetches": int(db.scalar(select(func.count(SourceFetch.id))) or 0),
        "outbox_events": int(db.scalar(select(func.count(OutboxEvent.id))) or 0),
    }
    return ok_response(
        {
            "database_endpoint": settings.mask_url(settings.database_url),
            "tables": tables,
            "retention": {
                "raw_fetch_retention_days": settings.raw_fetch_retention_days,
                "research_history_retention_days": settings.research_history_retention_days,
            },
        },
        request_id=get_request_id(request),
    )
