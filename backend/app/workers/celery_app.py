from __future__ import annotations

import ssl

from celery import Celery
from celery.signals import worker_process_init, worker_process_shutdown

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.session import dispose_engine

logger = get_logger(__name__)
settings = get_settings()

if settings.app_env == "production" and not settings.celery_task_always_eager:
    if not settings.celery_broker_url.strip():
        logger.error("Production Celery configured without a broker URL (localhost fallback disabled).")
    elif settings.uses_local_redis:
        logger.error("Production Celery is configured with a localhost Redis URL; worker queue will be unreachable.")

celery_app = Celery(
    "ve_lead_research",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["app.workers.tasks"],
)

_extra_tls_opts: dict[str, object] = {}
if settings.celery_broker_url.startswith("rediss://"):
    _extra_tls_opts["broker_use_ssl"] = {"ssl_cert_reqs": ssl.CERT_REQUIRED}
if settings.celery_result_backend.startswith("rediss://"):
    _extra_tls_opts["redis_backend_use_ssl"] = {"ssl_cert_reqs": ssl.CERT_REQUIRED}

celery_app.conf.update(
    **_extra_tls_opts,
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_always_eager=settings.celery_task_always_eager,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    # Neon PostgreSQL stores all job state; research tasks set ignore_result=True individually
    # so result-backend issues never block dispatch while diagnostic tasks (e.g. ve.ping) can verify results.
    task_publish_retry=False,
    result_expires=3600,
    worker_hijack_root_logger=False,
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


@worker_process_init.connect
def _dispose_inherited_db_pool(**_kwargs) -> None:
    """Prevent forked Celery child processes from sharing inherited parent Neon sockets."""
    dispose_engine(close=False)


@worker_process_shutdown.connect
def _close_worker_db_pool(**_kwargs) -> None:
    """Cleanly dispose worker Neon DB connections on process shutdown."""
    dispose_engine(close=True)
