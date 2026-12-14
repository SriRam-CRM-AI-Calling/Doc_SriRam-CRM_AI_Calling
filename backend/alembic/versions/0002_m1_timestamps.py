"""Require timestamps on M1 identity records.

Revision ID: 0002_m1_timestamps
Revises: 0001_m1_identity
"""

from alembic import op

revision = "0002_m1_timestamps"
down_revision = "0001_m1_identity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("clinics", "users", "memberships", "audit_log"):
        op.alter_column(table, "created_at", nullable=False)


def downgrade() -> None:
    for table in ("clinics", "users", "memberships", "audit_log"):
        op.alter_column(table, "created_at", nullable=True)
