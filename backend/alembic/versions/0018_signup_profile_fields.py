"""encrypted signup profile fields

Revision ID: 0018_signup_profile_fields
Revises: 0017_consent_proof_test_calls
Create Date: 2026-12-20
"""

import sqlalchemy as sa
from alembic import op

revision = "0018_signup_profile_fields"
down_revision = "0017_consent_proof_test_calls"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("full_name_enc", sa.String(length=512), nullable=True))
    op.add_column("users", sa.Column("phone_enc", sa.String(length=512), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "phone_enc")
    op.drop_column("users", "full_name_enc")
