from __future__ import annotations

import asyncio
import contextlib
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse

from app.api.v1.router import api_v1_router
from app.core.bootstrap import ensure_bootstrap_admin
from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger, request_id_ctx
from app.db.session import run_with_db_retry, session_scope
from app.mcp_server.server import mcp_router
from app.schemas.common import error_response

logger = get_logger(__name__)


def _validate_production_startup(settings) -> None:
    if settings.app_env != "production":
        return
    if not settings.celery_task_always_eager and (not settings.celery_broker_url.strip() or settings.uses_local_redis):
        logger.error(
            "Production environment has no non-local Redis URL (REDIS_URL / CELERY_BROKER_URL); "
            "background queue dispatch will remain queued until configured."
        )
    if not settings.admin_password_hash.strip() and not settings.bootstrap_admin_token.strip():
        logger.warning(
            "Neither ADMIN_PASSWORD_HASH nor BOOTSTRAP_ADMIN_TOKEN is set; relying on previously provisioned database credentials."
        )
    if len(settings.jwt_secret_key.strip()) < 32:
        logger.warning(
            "JWT_SECRET_KEY is missing or shorter than 32 characters; set a strong random JWT_SECRET_KEY for multi-worker production stability."
        )
    if not settings.cors_origins_list and not settings.cors_origin_regex.strip():
        logger.warning("CORS_ALLOWED_ORIGINS is empty in production; cross-origin frontend requests will be blocked.")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    configure_logging()
    settings = get_settings()
    _validate_production_startup(settings)

    def _init_db() -> None:
        with session_scope() as db:
            ensure_bootstrap_admin(db)

    if settings.app_env != "test" or settings.test_database_url or settings.database_url:
        run_with_db_retry(_init_db)
    logger.info("VE AI Lead Research API started.")

    sweeper_task: asyncio.Task[None] | None = None
    if settings.app_env != "test" and not settings.celery_task_always_eager:

        def _sweep_once() -> int:
            from app.services.orchestrator.outbox import recover_outbox_events

            with session_scope() as db:
                return recover_outbox_events(db, respect_backoff=True)

        async def _outbox_sweeper() -> None:
            while True:
                try:
                    recovered = await asyncio.to_thread(_sweep_once)
                    if recovered:
                        logger.info("Outbox sweeper recovered/dispatched %d event(s).", recovered)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning("Outbox sweeper iteration failed: %s", exc)
                await asyncio.sleep(15)

        sweeper_task = asyncio.create_task(_outbox_sweeper())

    try:
        yield
    finally:
        if sweeper_task is not None:
            sweeper_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await sweeper_task


def create_app() -> FastAPI:
    settings = get_settings()
    is_prod = settings.app_env == "production" and not settings.debug
    app = FastAPI(
        title=settings.app_name,
        version="1.0.0",
        lifespan=lifespan,
        docs_url=None if is_prod else "/docs",
        redoc_url=None if is_prod else "/redoc",
        openapi_url=None if is_prod else "/openapi.json",
    )

    if settings.trusted_hosts_list:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.trusted_hosts_list)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_origin_regex=settings.cors_origin_regex.strip() or None,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "X-API-Key",
            "X-CSRF-Token",
            "X-Request-ID",
            "X-Requested-With",
            "X-VE-Signature",
            "X-VE-Timestamp",
        ],
    )

    @app.middleware("http")
    async def request_context_and_security_headers(request: Request, call_next):
        req_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
        request.state.request_id = req_id
        tok = request_id_ctx.set(req_id)
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = req_id
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
            response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=()"
            if request.url.path.startswith(f"{settings.api_v1_prefix}/auth"):
                response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
                response.headers["Pragma"] = "no-cache"
            if request.url.path not in ("/docs", "/redoc"):
                response.headers["Content-Security-Policy"] = (
                    "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
                )
            forwarded_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
            if settings.app_env == "production" and (request.url.scheme == "https" or forwarded_proto == "https"):
                response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
            return response
        finally:
            request_id_ctx.reset(tok)

    @app.exception_handler(HTTPException)
    async def http_exc_handler(request: Request, exc: HTTPException):
        req_id = getattr(request.state, "request_id", "-")
        detail = exc.detail
        message = detail.get("message") if isinstance(detail, dict) else str(detail)
        details = detail if isinstance(detail, dict) else None
        return JSONResponse(
            status_code=exc.status_code,
            headers=exc.headers,
            content=error_response(f"HTTP_{exc.status_code}", message or "Request error", request_id=req_id, details=details),
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exc_handler(request: Request, exc: RequestValidationError):
        req_id = getattr(request.state, "request_id", "-")
        safe_errors = jsonable_encoder(exc.errors())
        first_msg = safe_errors[0].get("msg") if safe_errors else None
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content=error_response("VALIDATION_ERROR", first_msg or "Invalid request payload", request_id=req_id, details=safe_errors),
        )

    app.include_router(api_v1_router, prefix=settings.api_v1_prefix)
    app.include_router(mcp_router)
    return app


app = create_app()
