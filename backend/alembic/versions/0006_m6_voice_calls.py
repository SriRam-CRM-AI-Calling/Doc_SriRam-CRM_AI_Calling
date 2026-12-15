"""Add M6 phone_numbers and calls tables.

Revision ID: 0006_m6_voice_calls
Revises: 0005_m4_appointments
"""

import sqlalchemy as sa
from alembic import op

revision = "0006_m6_voice_calls"
down_revision = "0005_m4_appointments"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "phone_numbers",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("clinic_id", sa.String(length=36), nullable=True),
        sa.Column("did", sa.String(length=32), nullable=False),
        sa.Column("channels", sa.Integer(), nullable=False),
        sa.Column("inbound_enabled", sa.Boolean(), nullable=False),
        sa.Column("outbound_enabled", sa.Boolean(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("channels >= 1", name="ck_phone_numbers_channels"),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("did"),
    )
    op.create_index(op.f("ix_phone_numbers_clinic_id"), "phone_numbers", ["clinic_id"])

    op.create_table(
        "calls",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("clinic_id", sa.String(length=36), nullable=False),
        sa.Column("lead_id", sa.String(length=36), nullable=True),
        sa.Column("patient_id", sa.String(length=36), nullable=True),
        sa.Column("phone_number_id", sa.String(length=36), nullable=True),
        sa.Column("direction", sa.String(length=16), nullable=False),
        sa.Column("call_type", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("voicelink_call_sid", sa.String(length=128), nullable=True),
        sa.Column("voicelink_stream_sid", sa.String(length=128), nullable=True),
        sa.Column("duration_sec", sa.Integer(), nullable=False),
        sa.Column("recording_key", sa.String(length=300), nullable=True),
        sa.Column("transcript_enc", sa.Text(), nullable=True),
        sa.Column("tool_logs", sa.JSON(), nullable=False),
        sa.Column("outcome", sa.String(length=64), nullable=True),
        sa.Column("emergency_flagged", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("direction IN ('inbound','outbound')", name="ck_calls_direction"),
        sa.CheckConstraint(
            "status IN ('queued','ringing','in_progress','completed','failed',"
            "'no_answer','busy','cancelled')",
            name="ck_calls_status",
        ),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.ForeignKeyConstraint(["lead_id"], ["leads.id"]),
        sa.ForeignKeyConstraint(["patient_id"], ["patients.id"]),
        sa.ForeignKeyConstraint(["phone_number_id"], ["phone_numbers.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_calls_clinic_id"), "calls", ["clinic_id"])
    op.create_index(op.f("ix_calls_lead_id"), "calls", ["lead_id"])
    op.create_index(op.f("ix_calls_patient_id"), "calls", ["patient_id"])
    op.create_index(op.f("ix_calls_phone_number_id"), "calls", ["phone_number_id"])
    op.create_index(op.f("ix_calls_voicelink_call_sid"), "calls", ["voicelink_call_sid"])


def downgrade() -> None:
    op.drop_index(op.f("ix_calls_voicelink_call_sid"), table_name="calls")
    op.drop_index(op.f("ix_calls_phone_number_id"), table_name="calls")
    op.drop_index(op.f("ix_calls_patient_id"), table_name="calls")
    op.drop_index(op.f("ix_calls_lead_id"), table_name="calls")
    op.drop_index(op.f("ix_calls_clinic_id"), table_name="calls")
    op.drop_table("calls")
    op.drop_index(op.f("ix_phone_numbers_clinic_id"), table_name="phone_numbers")
    op.drop_table("phone_numbers")
