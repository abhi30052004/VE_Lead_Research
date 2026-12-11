from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.api.v1.deps import get_request_id
from app.core.config import get_settings
from app.db.models import OutboxEvent
from app.db.session import get_db
from app.schemas.common import ok_response
from app.services.orchestrator.outbox import check_redis_endpoint

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live")
def liveness(request: Request):
    return ok_response({"status": "alive"}, request_id=get_request_id(request))


@router.get("/ready")
def readiness(request: Request, response: Response, db: Session = Depends(get_db)):
    db_ok = False
    outbox_pending = 0
    outbox_failed = 0
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
        outbox_pending = int(
            db.scalar(select(func.count(OutboxEvent.id)).where(OutboxEvent.delivery_status == "PENDING")) or 0
        )
        outbox_failed = int(
            db.scalar(select(func.count(OutboxEvent.id)).where(OutboxEvent.delivery_status == "FAILED")) or 0
        )
    except Exception:
        db_ok = False

    settings = get_settings()
    redis_ok, redis_detail = check_redis_endpoint(settings.redis_url, timeout=0.6)
    broker_ok, broker_detail = check_redis_endpoint(settings.celery_broker_url, timeout=0.6)
    backend_ok, backend_detail = check_redis_endpoint(settings.celery_result_backend, timeout=0.6)

    worker_info: dict = {"ok": False, "workers": [], "active_tasks": 0, "reserved_tasks": 0, "detail": "Broker unavailable"}
    if settings.celery_task_always_eager:
        worker_info = {"ok": True, "workers": ["eager"], "active_tasks": 0, "reserved_tasks": 0, "detail": "Eager mode"}
    elif broker_ok:
        try:
            from app.workers.celery_app import celery_app

            insp = celery_app.control.inspect(timeout=0.6)
            ping = insp.ping() or {}
            active = insp.active() or {}
            reserved = insp.reserved() or {}
            worker_names = sorted(ping.keys())
            worker_info = {
                "ok": len(worker_names) > 0,
                "workers": worker_names,
                "active_tasks": sum(len(v or []) for v in active.values()),
                "reserved_tasks": sum(len(v or []) for v in reserved.values()),
                "detail": f"{len(worker_names)} worker(s) online" if worker_names else "No active Celery workers responding",
            }
        except Exception as exc:
            worker_info = {
                "ok": False,
                "workers": [],
                "active_tasks": 0,
                "reserved_tasks": 0,
                "detail": f"{type(exc).__name__}: {str(exc)[:160]}",
            }

    ready = db_ok
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ok_response(
        {
            "ready": ready,
            "research_ready": db_ok and (settings.celery_task_always_eager or (broker_ok and worker_info["ok"])),
            "database": db_ok,
            "redis": redis_ok,
            "redis_detail": redis_detail,
            "broker": {"ok": broker_ok, "detail": broker_detail},
            "result_backend": {"ok": backend_ok, "detail": backend_detail},
            "worker": worker_info,
            "outbox": {"pending": outbox_pending, "failed": outbox_failed},
        },
        request_id=get_request_id(request),
    )
