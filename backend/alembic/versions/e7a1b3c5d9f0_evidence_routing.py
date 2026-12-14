"""Version source routing and preserve historical evidence for audit."""
from alembic import op
import sqlalchemy as sa

revision = "e7a1b3c5d9f0"
down_revision = "d6f9a2b30e11"
branch_labels = None
depends_on = None


def upgrade():
    for name, length, default in [("source_role", 32, "SUPPORTING_REFERENCE"), ("target_entity", 255, ""),
                                  ("source_entity", 255, "UNKNOWN"), ("provider", 64, "unknown")]:
        op.add_column("evidence", sa.Column(name, sa.String(length), nullable=False, server_default=default))
    op.add_column("evidence", sa.Column("routing_version", sa.Integer(), nullable=False, server_default="1"))
    op.add_column("evidence", sa.Column("eligible_for_research", sa.Boolean(), nullable=False, server_default=sa.true()))
    # Historical records remain readable, but never reused as new corroboration without revalidation.
    op.execute("UPDATE evidence SET eligible_for_research = false WHERE routing_version = 1")
    op.alter_column("evidence", "routing_version", server_default="2")


def downgrade():
    for name in ("eligible_for_research", "routing_version", "provider", "source_entity", "target_entity", "source_role"):
        op.drop_column("evidence", name)
