"""Add M10 integrations and webhook_endpoints tables.

Revision ID: 0009_m10_lead_ingestion
Revises: 0008_m9_queue_compliance
"""

import sqlalchemy as sa
from alembic import op

revision = "0009_m10_lead_ingestion"
down_revision = "0008_m9_queue_compliance"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "integrations",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("clinic_id", sa.String(length=36), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("external_id", sa.String(length=128), nullable=True),
        sa.Column("display_name", sa.String(length=160), nullable=True),
        sa.Column("token_enc", sa.Text(), nullable=True),
        sa.Column("verify_token_hash", sa.String(length=64), nullable=True),
        sa.Column("form_mappings", sa.JSON(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("provider IN ('meta','google')", name="ck_integrations_provider"),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_integrations_clinic_id"), "integrations", ["clinic_id"])
    op.create_index(op.f("ix_integrations_external_id"), "integrations", ["external_id"])

    op.create_table(
        "webhook_endpoints",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("clinic_id", sa.String(length=36), nullable=False),
        sa.Column("clinic_key", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("secret_hash", sa.String(length=64), nullable=False),
        sa.Column("field_mapping", sa.JSON(), nullable=False),
        sa.Column("default_specialty", sa.String(length=120), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("clinic_key"),
    )
    op.create_index(op.f("ix_webhook_endpoints_clinic_id"), "webhook_endpoints", ["clinic_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_webhook_endpoints_clinic_id"), table_name="webhook_endpoints")
    op.drop_table("webhook_endpoints")
    op.drop_index(op.f("ix_integrations_external_id"), table_name="integrations")
    op.drop_index(op.f("ix_integrations_clinic_id"), table_name="integrations")
    op.drop_table("integrations")
