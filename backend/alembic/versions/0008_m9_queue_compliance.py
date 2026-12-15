"""Add M9 dnd_numbers, campaigns, and call_jobs tables.

Revision ID: 0008_m9_queue_compliance
Revises: 0007_m8_post_call
"""

import sqlalchemy as sa
from alembic import op

revision = "0008_m9_queue_compliance"
down_revision = "0007_m8_post_call"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "dnd_numbers",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("clinic_id", sa.String(length=36), nullable=False),
        sa.Column("phone_hash", sa.String(length=64), nullable=False),
        sa.Column("phone_enc", sa.Text(), nullable=False),
        sa.Column("reason", sa.String(length=250), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("clinic_id", "phone_hash", name="uq_dnd_clinic_phone_hash"),
    )
    op.create_index(op.f("ix_dnd_numbers_clinic_id"), "dnd_numbers", ["clinic_id"])
    op.create_index(op.f("ix_dnd_numbers_phone_hash"), "dnd_numbers", ["phone_hash"])

    op.create_table(
        "campaigns",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("clinic_id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("filter_json", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("total_count", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('draft','running','paused','stopped','completed')",
            name="ck_campaigns_status",
        ),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_campaigns_clinic_id"), "campaigns", ["clinic_id"])

    op.create_table(
        "call_jobs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("clinic_id", sa.String(length=36), nullable=False),
        sa.Column("campaign_id", sa.String(length=36), nullable=True),
        sa.Column("lead_id", sa.String(length=36), nullable=False),
        sa.Column("patient_id", sa.String(length=36), nullable=False),
        sa.Column("job_type", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("run_after", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.String(length=250), nullable=True),
        sa.Column("call_id", sa.String(length=36), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("job_type IN ('new_lead','callback','campaign')", name="ck_call_jobs_type"),
        sa.CheckConstraint(
            "status IN ('pending','processing','completed','failed','cancelled','paused')",
            name="ck_call_jobs_status",
        ),
        sa.ForeignKeyConstraint(["call_id"], ["calls.id"]),
        sa.ForeignKeyConstraint(["campaign_id"], ["campaigns.id"]),
        sa.ForeignKeyConstraint(["clinic_id"], ["clinics.id"]),
        sa.ForeignKeyConstraint(["lead_id"], ["leads.id"]),
        sa.ForeignKeyConstraint(["patient_id"], ["patients.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_call_jobs_campaign_id"), "call_jobs", ["campaign_id"])
    op.create_index(op.f("ix_call_jobs_clinic_id"), "call_jobs", ["clinic_id"])
    op.create_index(op.f("ix_call_jobs_lead_id"), "call_jobs", ["lead_id"])
    op.create_index(op.f("ix_call_jobs_patient_id"), "call_jobs", ["patient_id"])
    op.create_index(op.f("ix_call_jobs_run_after"), "call_jobs", ["run_after"])


def downgrade() -> None:
    op.drop_index(op.f("ix_call_jobs_run_after"), table_name="call_jobs")
    op.drop_index(op.f("ix_call_jobs_patient_id"), table_name="call_jobs")
    op.drop_index(op.f("ix_call_jobs_lead_id"), table_name="call_jobs")
    op.drop_index(op.f("ix_call_jobs_clinic_id"), table_name="call_jobs")
    op.drop_index(op.f("ix_call_jobs_campaign_id"), table_name="call_jobs")
    op.drop_table("call_jobs")
    op.drop_index(op.f("ix_campaigns_clinic_id"), table_name="campaigns")
    op.drop_table("campaigns")
    op.drop_index(op.f("ix_dnd_numbers_phone_hash"), table_name="dnd_numbers")
    op.drop_index(op.f("ix_dnd_numbers_clinic_id"), table_name="dnd_numbers")
    op.drop_table("dnd_numbers")
