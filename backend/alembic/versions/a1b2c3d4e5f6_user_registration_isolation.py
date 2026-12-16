"""Add user verification/recovery tokens, profile timestamps, and job ownership isolation.

Revision ID: a1b2c3d4e5f6
Revises: f9c2d4e6a1b2
Create Date: 2026-12-16 18:30:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "a1b2c3d4e5f6"
down_revision = "f9c2d4e6a1b2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("pending_email", sa.String(length=255), nullable=True))
    op.add_column(
        "users",
        sa.Column("is_email_verified", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("users", sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True))

    op.create_table(
        "account_tokens",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("purpose", sa.String(length=32), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("target_email", sa.String(length=255), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_account_tokens_user_id", "account_tokens", ["user_id"], unique=False)
    op.create_index("ix_account_tokens_purpose", "account_tokens", ["purpose"], unique=False)
    op.create_index("ix_account_tokens_token_hash", "account_tokens", ["token_hash"], unique=True)
    op.create_index("ix_account_tokens_user_purpose", "account_tokens", ["user_id", "purpose"], unique=False)
    op.create_index("ix_account_tokens_expires_used", "account_tokens", ["expires_at", "used_at"], unique=False)

    op.add_column("research_jobs", sa.Column("created_by_user_id", sa.Uuid(as_uuid=True), nullable=True))
    op.create_foreign_key(
        "fk_research_jobs_created_by_user_id",
        "research_jobs",
        "users",
        ["created_by_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_research_jobs_created_by_user_id", "research_jobs", ["created_by_user_id"], unique=False)

    # Preserve existing administrator verification and associate legacy unowned leads/jobs with the primary admin.
    op.execute("UPDATE users SET is_email_verified = true, email_verified_at = COALESCE(email_verified_at, created_at) WHERE role = 'admin'")
    op.execute(
        """
        UPDATE leads
        SET created_by_user_id = (
            SELECT id FROM users WHERE role = 'admin' ORDER BY created_at ASC LIMIT 1
        )
        WHERE created_by_user_id IS NULL
        """
    )
    op.execute(
        """
        UPDATE research_jobs
        SET created_by_user_id = COALESCE(
            (SELECT leads.created_by_user_id FROM leads WHERE leads.id = research_jobs.lead_id),
            (SELECT id FROM users WHERE role = 'admin' ORDER BY created_at ASC LIMIT 1)
        )
        WHERE created_by_user_id IS NULL
        """
    )


def downgrade() -> None:
    op.drop_index("ix_research_jobs_created_by_user_id", table_name="research_jobs")
    op.drop_constraint("fk_research_jobs_created_by_user_id", "research_jobs", type_="foreignkey")
    op.drop_column("research_jobs", "created_by_user_id")

    op.drop_index("ix_account_tokens_expires_used", table_name="account_tokens")
    op.drop_index("ix_account_tokens_user_purpose", table_name="account_tokens")
    op.drop_index("ix_account_tokens_token_hash", table_name="account_tokens")
    op.drop_index("ix_account_tokens_purpose", table_name="account_tokens")
    op.drop_index("ix_account_tokens_user_id", table_name="account_tokens")
    op.drop_table("account_tokens")

    op.drop_column("users", "last_login_at")
    op.drop_column("users", "email_verified_at")
    op.drop_column("users", "is_email_verified")
    op.drop_column("users", "pending_email")
