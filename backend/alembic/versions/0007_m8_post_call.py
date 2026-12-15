"""Add M8 post-call analysis fields and callbacks table.

Revision ID: 0007_m8_post_call
Revises: 0006_m6_voice_calls
"""

import sqlalchemy as sa
from alembic import op

revision = "0007_m8_post_call"
down_revision = "0006_m6_voice_calls"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("calls", sa.Column("summary_enc", sa.Text(), nullable=True))
    op.add_column(
        "calls",
        sa.Column("extracted", sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
    )
    op.add_column("calls", sa.Column("score_reason", sa.String(length=250), nullable=True))
    op.add_column("calls", sa.Column("post_processed_at", sa.DateTime(timezone=True), nullable=True))

    op.create_table(
        "callbacks",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("clinic_id", sa.String(length=36), nullable=False),
        sa.Column("call_id", sa.String(length=36), nullable=True),
        sa.Column("lead_id", sa.String(length=36), nullable=False),
        sa.Column("patient_id", sa.String(length=36), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.String(length=250), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("status IN ('pending','completed','cancelled')", name="ck_callbacks_status"),
        sa.ForeignKeyConstraint(["call_id"], ["calls.id"]),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.ForeignKeyConstraint(["lead_id"], ["leads.id"]),
        sa.ForeignKeyConstraint(["patient_id"], ["patients.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_callbacks_call_id"), "callbacks", ["call_id"])
    op.create_index(op.f("ix_callbacks_clinic_id"), "callbacks", ["clinic_id"])
    op.create_index(op.f("ix_callbacks_lead_id"), "callbacks", ["lead_id"])
    op.create_index(op.f("ix_callbacks_patient_id"), "callbacks", ["patient_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_callbacks_patient_id"), table_name="callbacks")
    op.drop_index(op.f("ix_callbacks_lead_id"), table_name="callbacks")
    op.drop_index(op.f("ix_callbacks_clinic_id"), table_name="callbacks")
    op.drop_index(op.f("ix_callbacks_call_id"), table_name="callbacks")
    op.drop_table("callbacks")
    op.drop_column("calls", "post_processed_at")
    op.drop_column("calls", "score_reason")
    op.drop_column("calls", "extracted")
    op.drop_column("calls", "summary_enc")
