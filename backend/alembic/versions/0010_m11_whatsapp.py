"""M11 WhatsApp clinic configuration, templates and message log.

Revision ID: 0010_m11_whatsapp
Revises: 0009_m10_lead_ingestion
"""

import sqlalchemy as sa
from alembic import op

revision = "0010_m11_whatsapp"
down_revision = "0009_m10_lead_ingestion"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("whatsapp_configs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("clinic_id", sa.String(36), sa.ForeignKey("clinics.id"), nullable=False, unique=True),
        sa.Column("phone_number_id", sa.String(30), nullable=False, unique=True),
        sa.Column("token_enc", sa.Text(), nullable=False),
        sa.Column("app_secret_enc", sa.Text(), nullable=False),
        sa.Column("verify_token_hash", sa.String(64), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
    )
    op.create_table("whatsapp_templates",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("clinic_id", sa.String(36), sa.ForeignKey("clinics.id"), nullable=False),
        sa.Column("message_type", sa.String(40), nullable=False),
        sa.Column("meta_name", sa.String(512), nullable=False),
        sa.Column("language", sa.String(10), nullable=False),
        sa.Column("variables", sa.JSON(), nullable=False),
        sa.UniqueConstraint("clinic_id", "message_type"),
    )
    op.create_index("ix_whatsapp_templates_clinic_id", "whatsapp_templates", ["clinic_id"])
    op.create_table("whatsapp_messages",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("clinic_id", sa.String(36), sa.ForeignKey("clinics.id"), nullable=False),
        sa.Column("patient_id", sa.String(36), sa.ForeignKey("patients.id"), nullable=False),
        sa.Column("lead_id", sa.String(36), sa.ForeignKey("leads.id")),
        sa.Column("appointment_id", sa.String(36), sa.ForeignKey("appointments.id")),
        sa.Column("idempotency_key", sa.String(120), nullable=False),
        sa.Column("message_type", sa.String(40), nullable=False),
        sa.Column("meta_message_id", sa.String(256)),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("error_code", sa.String(80)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("clinic_id", "idempotency_key"),
    )
    op.create_index("ix_whatsapp_messages_clinic_id", "whatsapp_messages", ["clinic_id"])
    op.create_index("ix_whatsapp_messages_lead_id", "whatsapp_messages", ["lead_id"])
    op.create_index("ix_whatsapp_messages_meta_id", "whatsapp_messages", ["meta_message_id"], unique=True)


def downgrade() -> None:
    op.drop_table("whatsapp_messages")
    op.drop_table("whatsapp_templates")
    op.drop_table("whatsapp_configs")
