from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import admin, auth, companies, health, leads, providers, reports, research, review_queue, webhooks

api_v1_router = APIRouter()
api_v1_router.include_router(health.router)
api_v1_router.include_router(auth.router)
api_v1_router.include_router(admin.router)
api_v1_router.include_router(leads.router)
api_v1_router.include_router(webhooks.router)
api_v1_router.include_router(companies.router)
api_v1_router.include_router(research.router)
api_v1_router.include_router(review_queue.router)
api_v1_router.include_router(reports.router)
api_v1_router.include_router(providers.router)
