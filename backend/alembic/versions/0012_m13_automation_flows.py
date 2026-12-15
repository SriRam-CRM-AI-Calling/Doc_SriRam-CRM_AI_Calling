"""m13 automation flows

Revision ID: 0012_m13_automation_flows
Revises: 0011_m11_template_name
Create Date: 2026-12-15
"""

import sqlalchemy as sa
from alembic import op

revision = "0012_m13_automation_flows"
down_revision = "0011_m11_template_name"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("services", sa.Column("post_care_after_hours", sa.Integer(), nullable=True))

    op.add_column(
        "appointments",
        sa.Column("service_id", sa.String(length=36), sa.ForeignKey("services.id"), nullable=True),
    )
    op.add_column(
        "appointments",
        sa.Column("visited_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_appointments_service_id", "appointments", ["service_id"])

    op.add_column(
        "call_jobs",
        sa.Column(
            "appointment_id",
            sa.String(length=36),
            sa.ForeignKey("appointments.id"),
            nullable=True,
        ),
    )
    op.add_column(
        "call_jobs",
        sa.Column("payload_json", sa.JSON(), nullable=False, server_default="{}"),
    )
    op.create_index("ix_call_jobs_appointment_id", "call_jobs", ["appointment_id"])
    op.drop_constraint("ck_call_jobs_type", "call_jobs", type_="check")
    op.create_check_constraint(
        "ck_call_jobs_type",
        "call_jobs",
        "job_type IN ('new_lead','callback','campaign','reminder','delay','post_care','review','recall')",
    )

    op.create_table(
        "clinic_tasks",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("clinic_id", sa.String(length=36), sa.ForeignKey("clinics.id"), nullable=False),
        sa.Column("patient_id", sa.String(length=36), sa.ForeignKey("patients.id"), nullable=True),
        sa.Column(
            "appointment_id",
            sa.String(length=36),
            sa.ForeignKey("appointments.id"),
            nullable=True,
        ),
        sa.Column("call_id", sa.String(length=36), sa.ForeignKey("calls.id"), nullable=True),
        sa.Column("task_type", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("details", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="open"),
        sa.Column("assigned_role", sa.String(length=32), nullable=False, server_default="clinic_admin"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "task_type IN ('post_care_urgent','review_complaint','follow_up')",
            name="ck_clinic_tasks_type",
        ),
        sa.CheckConstraint("status IN ('open','resolved')", name="ck_clinic_tasks_status"),
    )
    op.create_index("ix_clinic_tasks_clinic_id", "clinic_tasks", ["clinic_id"])

    op.create_table(
        "doctor_alerts",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("clinic_id", sa.String(length=36), sa.ForeignKey("clinics.id"), nullable=False),
        sa.Column("patient_id", sa.String(length=36), sa.ForeignKey("patients.id"), nullable=True),
        sa.Column(
            "appointment_id",
            sa.String(length=36),
            sa.ForeignKey("appointments.id"),
            nullable=True,
        ),
        sa.Column("call_id", sa.String(length=36), sa.ForeignKey("calls.id"), nullable=True),
        sa.Column("duty_doctor_number", sa.String(length=32), nullable=True),
        sa.Column(
            "channel",
            sa.String(length=32),
            nullable=False,
            server_default="whatsapp_and_sms_alert",
        ),
        sa.Column("severity", sa.String(length=24), nullable=False, server_default="urgent"),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="queued"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_doctor_alerts_clinic_id", "doctor_alerts", ["clinic_id"])


def downgrade() -> None:
    op.drop_index("ix_doctor_alerts_clinic_id", table_name="doctor_alerts")
    op.drop_table("doctor_alerts")
    op.drop_index("ix_clinic_tasks_clinic_id", table_name="clinic_tasks")
    op.drop_table("clinic_tasks")

    op.drop_constraint("ck_call_jobs_type", "call_jobs", type_="check")
    op.create_check_constraint(
        "ck_call_jobs_type",
        "call_jobs",
        "job_type IN ('new_lead','callback','campaign')",
    )
    op.drop_index("ix_call_jobs_appointment_id", table_name="call_jobs")
    op.drop_column("call_jobs", "payload_json")
    op.drop_column("call_jobs", "appointment_id")

    op.drop_index("ix_appointments_service_id", table_name="appointments")
    op.drop_column("appointments", "visited_at")
    op.drop_column("appointments", "service_id")

    op.drop_column("services", "post_care_after_hours")
