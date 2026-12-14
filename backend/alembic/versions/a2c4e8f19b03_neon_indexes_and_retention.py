"""neon indexes and retention

Revision ID: a2c4e8f19b03
Revises: f7f911314296
Create Date: 2026-12-14 11:10:00.000000
"""
from __future__ import annotations

from alembic import op


revision = "a2c4e8f19b03"
down_revision = "f7f911314296"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_access_tokens_expires_revoked", "access_tokens", ["expires_at", "revoked_at"], unique=False)
    op.create_index("ix_companies_updated_at", "companies", ["updated_at"], unique=False)
    op.create_index("ix_leads_created_at", "leads", ["created_at"], unique=False)
    op.create_index("ix_leads_company_created", "leads", ["company_id", "created_at"], unique=False)
    op.create_index("ix_research_jobs_company_created", "research_jobs", ["company_id", "created_at"], unique=False)
    op.create_index("ix_research_jobs_status_updated", "research_jobs", ["status", "updated_at"], unique=False)
    op.create_index("ix_evidence_job_retrieved", "evidence", ["job_id", "retrieved_at"], unique=False)
    op.create_index("ix_evidence_created_at", "evidence", ["created_at"], unique=False)
    op.create_index("ix_triage_decisions_updated_at", "triage_decisions", ["updated_at"], unique=False)
    op.create_index("ix_outbox_events_status_created", "outbox_events", ["delivery_status", "created_at"], unique=False)
    op.create_index(
        "ix_provider_usage_provider_month_cached_success",
        "provider_usage_logs",
        ["provider", "month_key", "cached", "success"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_provider_usage_provider_month_cached_success", table_name="provider_usage_logs")
    op.drop_index("ix_outbox_events_status_created", table_name="outbox_events")
    op.drop_index("ix_triage_decisions_updated_at", table_name="triage_decisions")
    op.drop_index("ix_evidence_created_at", table_name="evidence")
    op.drop_index("ix_evidence_job_retrieved", table_name="evidence")
    op.drop_index("ix_research_jobs_status_updated", table_name="research_jobs")
    op.drop_index("ix_research_jobs_company_created", table_name="research_jobs")
    op.drop_index("ix_leads_company_created", table_name="leads")
    op.drop_index("ix_leads_created_at", table_name="leads")
    op.drop_index("ix_companies_updated_at", table_name="companies")
    op.drop_index("ix_access_tokens_expires_revoked", table_name="access_tokens")
