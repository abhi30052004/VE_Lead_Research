from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.v1.deps import get_request_id
from app.core.config import get_settings
from app.db.session import get_db
from app.schemas.common import ok_response

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live")
def liveness(request: Request):
    return ok_response({"status": "alive"}, request_id=get_request_id(request))


@router.get("/ready")
def readiness(request: Request, response: Response, db: Session = Depends(get_db)):
    db_ok = False
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False

    redis_ok = False
    settings = get_settings()
    try:
        import redis

        r = redis.Redis.from_url(settings.redis_url, socket_connect_timeout=0.5, socket_timeout=0.5)
        r.ping()
        redis_ok = True
    except Exception:
        redis_ok = False

    ready = db_ok
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ok_response(
        {"ready": ready, "database": db_ok, "redis": redis_ok},
        request_id=get_request_id(request),
    )
