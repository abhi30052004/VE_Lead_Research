from __future__ import annotations

from celery import Celery

from app.core.config import get_settings

settings = get_settings()

celery_app = Celery(
    "ve_lead_research",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["app.workers.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_always_eager=settings.celery_task_always_eager,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    # Neon PostgreSQL stores all job state; result store failures must never block or poison dispatch.
    task_ignore_result=True,
    task_publish_retry=False,
    result_backend_always_retry=True,
    result_backend_max_retries=3,
    redis_backend_health_check_interval=30,
    redis_retry_on_timeout=True,
    redis_socket_connect_timeout=2,
    redis_socket_timeout=5,
    # Keep worker reconnecting cleanly across temporary Redis outages.
    broker_connection_retry=True,
    broker_connection_retry_on_startup=True,
    broker_connection_max_retries=None,
    broker_transport_options={
        "socket_connect_timeout": 2,
        "socket_timeout": 5,
        "retry_on_timeout": True,
        "health_check_interval": 30,
        "visibility_timeout": 3600,
    },
)

# Register tasks immediately when celery_app is imported
import app.workers.tasks  # noqa: E402, F401
