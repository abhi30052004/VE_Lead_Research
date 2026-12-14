"""claims and claim evidence relationships

Revision ID: c5e8f1a29d10
Revises: b4d7e2a18c09
Create Date: 2026-12-14 12:25:00.000000
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "c5e8f1a29d10"
down_revision = "b4d7e2a18c09"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("evidence", sa.Column("normalized_url", sa.String(length=1024), nullable=False, server_default=""))
    op.add_column("evidence", sa.Column("dedup_group_id", sa.String(length=64), nullable=True))
    op.add_column("evidence", sa.Column("is_syndicated_duplicate", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("evidence", sa.Column("entity_relevance_score", sa.Float(), nullable=False, server_default="1.0"))
    op.add_column("evidence", sa.Column("authority_rank", sa.Float(), nullable=False, server_default="0.5"))
    op.add_column("evidence", sa.Column("is_stale", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_index("ix_evidence_normalized_url", "evidence", ["normalized_url"], unique=False)
    op.create_index("ix_evidence_dedup_group_id", "evidence", ["dedup_group_id"], unique=False)

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_evidence_fts ON evidence "
            "USING gin (to_tsvector('english', coalesce(title, '') || ' ' || coalesce(summary, '') || ' ' || coalesce(excerpt, '')))"
        )

    op.create_table(
        "claims",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("claim_type", sa.String(length=64), nullable=False),
        sa.Column("subject", sa.String(length=255), nullable=False),
        sa.Column("claim_text", sa.Text(), nullable=False),
        sa.Column("normalized_value", sa.String(length=512), nullable=True),
        sa.Column("verification_status", sa.String(length=32), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("source_agent", sa.String(length=48), nullable=False),
        sa.Column("independent_source_count", sa.Integer(), nullable=False),
        sa.Column("validation_notes", sa.Text(), nullable=False),
        sa.Column("metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["job_id"], ["research_jobs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_claims_company_id", "claims", ["company_id"], unique=False)
    op.create_index("ix_claims_job_id", "claims", ["job_id"], unique=False)
    op.create_index("ix_claims_claim_type", "claims", ["claim_type"], unique=False)
    op.create_index("ix_claims_verification_status", "claims", ["verification_status"], unique=False)

    op.create_table(
        "claim_evidence",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("claim_id", sa.Uuid(), nullable=False),
        sa.Column("evidence_id", sa.Uuid(), nullable=False),
        sa.Column("relationship_type", sa.String(length=32), nullable=False),
        sa.Column("authority_score", sa.Float(), nullable=False),
        sa.Column("support_score", sa.Float(), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["claim_id"], ["claims.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["evidence_id"], ["evidence.id", ], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("claim_id", "evidence_id", name="uq_claim_evidence_pair"),
    )
    op.create_index("ix_claim_evidence_claim_id", "claim_evidence", ["claim_id"], unique=False)
    op.create_index("ix_claim_evidence_evidence_id", "claim_evidence", ["evidence_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_claim_evidence_evidence_id", table_name="claim_evidence")
    op.drop_index("ix_claim_evidence_claim_id", table_name="claim_evidence")
    op.drop_table("claim_evidence")

    op.drop_index("ix_claims_verification_status", table_name="claims")
    op.drop_index("ix_claims_claim_type", table_name="claims")
    op.drop_index("ix_claims_job_id", table_name="claims")
    op.drop_index("ix_claims_company_id", table_name="claims")
    op.drop_table("claims")

    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP INDEX IF EXISTS ix_evidence_fts")

    op.drop_index("ix_evidence_dedup_group_id", table_name="evidence")
    op.drop_index("ix_evidence_normalized_url", table_name="evidence")
    op.drop_column("evidence", "is_stale")
    op.drop_column("evidence", "authority_rank")
    op.drop_column("evidence", "entity_relevance_score")
    op.drop_column("evidence", "is_syndicated_duplicate")
    op.drop_column("evidence", "dedup_group_id")
    op.drop_column("evidence", "normalized_url")
