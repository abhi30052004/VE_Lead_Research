"""entity resolution and research plans

Revision ID: b4d7e2a18c09
Revises: a2c4e8f19b03
Create Date: 2026-12-14 11:20:00.000000
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "b4d7e2a18c09"
down_revision = "a2c4e8f19b03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "entity_candidates",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("candidate_name", sa.String(length=255), nullable=False),
        sa.Column("normalized_name", sa.String(length=255), nullable=False),
        sa.Column("domain", sa.String(length=255), nullable=True),
        sa.Column("registered_domain", sa.String(length=255), nullable=True),
        sa.Column("country", sa.String(length=64), nullable=True),
        sa.Column("registration_number", sa.String(length=128), nullable=True),
        sa.Column("relationship_type", sa.String(length=32), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("fuzzy_similarity", sa.Float(), nullable=False),
        sa.Column("evidence_score", sa.Float(), nullable=False),
        sa.Column("is_selected", sa.Boolean(), nullable=False),
        sa.Column("resolution_status", sa.String(length=24), nullable=False),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["job_id"], ["research_jobs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_entity_candidates_company_id", "entity_candidates", ["company_id"], unique=False)
    op.create_index("ix_entity_candidates_job_id", "entity_candidates", ["job_id"], unique=False)
    op.create_index("ix_entity_candidates_normalized_name", "entity_candidates", ["normalized_name"], unique=False)
    op.create_index("ix_entity_candidates_domain", "entity_candidates", ["domain"], unique=False)
    op.create_index("ix_entity_candidates_registered_domain", "entity_candidates", ["registered_domain"], unique=False)
    op.create_index("ix_entity_candidates_job_score", "entity_candidates", ["job_id", "evidence_score"], unique=False)

    op.create_table(
        "research_plans",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("job_id", sa.Uuid(), nullable=False),
        sa.Column("depth", sa.String(length=32), nullable=False),
        sa.Column("resolution_status", sa.String(length=24), nullable=False),
        sa.Column("jurisdiction", sa.String(length=64), nullable=False),
        sa.Column("registry_coverage", sa.String(length=24), nullable=False),
        sa.Column("selected_registries", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("tasks", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("budget_allocation", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("query_history", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["job_id"], ["research_jobs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_id"),
    )
    op.create_index("ix_research_plans_company_id", "research_plans", ["company_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_research_plans_company_id", table_name="research_plans")
    op.drop_table("research_plans")
    op.drop_index("ix_entity_candidates_job_score", table_name="entity_candidates")
    op.drop_index("ix_entity_candidates_registered_domain", table_name="entity_candidates")
    op.drop_index("ix_entity_candidates_domain", table_name="entity_candidates")
    op.drop_index("ix_entity_candidates_normalized_name", table_name="entity_candidates")
    op.drop_index("ix_entity_candidates_job_id", table_name="entity_candidates")
    op.drop_index("ix_entity_candidates_company_id", table_name="entity_candidates")
    op.drop_table("entity_candidates")
